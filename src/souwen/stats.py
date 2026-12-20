"""公开来源的收录量和关键词命中量。不同来源有重复记录，不合计。"""

from __future__ import annotations

import asyncio
import json
import os
import tempfile
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from souwen.platform.provider_spi import ProviderError, ProviderErrorCode
from souwen.providers.runtime_clients.metrics import CorpusMetric, SourceMetrics, reported_count

if TYPE_CHECKING:
    from souwen.agent import AgentRuntime, AgentSourceStatus

_CACHE_SECONDS = 24 * 60 * 60


@dataclass(frozen=True, slots=True)
class SourceStat:
    provider: str
    status: Literal["reported", "unsupported", "unavailable", "unknown", "failed", "stale"]
    unit: str | None = None
    source_url: str | None = None
    field: str | None = None
    corpus_count: int | None = None
    matched: int | None = None
    observed_at: str | None = None
    cached: bool = False
    age_seconds: int | None = None
    error: str | None = None
    relation: Literal["eq", "gte", "estimate"] | None = None
    breakdown: tuple[SourceStat, ...] = ()


def _read_cache(path: Path, base: SourceStat) -> SourceStat | None:
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
        if record["url"] != base.source_url or record["unit"] != base.unit:
            return None
        count = reported_count(record["count"])
        observed = datetime.fromisoformat(record["observed_at"])
        age = (datetime.now(timezone.utc) - observed).total_seconds()
        if count is None or age < 0:
            return None
        return replace(
            base,
            status="reported",
            corpus_count=count,
            relation="eq",
            observed_at=observed.isoformat(),
            cached=True,
            age_seconds=int(age),
        )
    except (OSError, KeyError, ValueError, TypeError, OverflowError):
        return None


def _write_cache(path: Path, result: SourceStat) -> None:
    # 每个源独立替换，多个 CLI 同时更新时也只会读到完整记录。
    record = {
        "url": result.source_url,
        "unit": result.unit,
        "count": result.corpus_count,
        "observed_at": result.observed_at,
    }
    temporary: Path | None = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, delete=False
        ) as stream:
            temporary = Path(stream.name)
            json.dump(record, stream)
        os.replace(temporary, path)
    except OSError:
        # 只读文件系统上仍可查询。
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass


async def _corpus(
    runtime: AgentRuntime, metric: CorpusMetric, base: SourceStat, path: Path, refresh: bool
) -> SourceStat:
    cached = _read_cache(path, base)
    if (
        cached
        and not refresh
        and cached.age_seconds is not None
        and cached.age_seconds < _CACHE_SECONDS
    ):
        return cached
    try:
        # 只允许固定地址和内置抓取器。存档或第三方镜像不能作为当前总数。
        page = await runtime.fetch(
            metric.url, provider="builtin-fetch", max_chars=100_000, refresh=True
        )
        count = metric.parse(page.content)
        if count is None:
            raise ValueError("invalid count")
    except ProviderError as exc:
        error = exc.code.value
    except (ValueError, TypeError, KeyError, IndexError):
        error = "invalid_upstream_response"
    else:
        result = replace(
            base,
            status="reported",
            corpus_count=count,
            relation="eq",
            observed_at=datetime.now(timezone.utc).isoformat(),
            age_seconds=0,
        )
        _write_cache(path, result)
        return result
    if cached:
        return replace(cached, status="stale", error=error)
    return replace(base, status="failed", error=error)


async def source_stat(
    runtime: AgentRuntime,
    item: AgentSourceStatus,
    metric: SourceMetrics | None,
    *,
    query: str | None,
    cache_dir: Path,
    refresh: bool,
) -> SourceStat:
    selected = (metric.corpus if query is None else metric.query) if metric else None
    if selected is None:
        return SourceStat(item.id, "unsupported")
    base = SourceStat(item.id, "unknown", selected.unit, selected.url, selected.field)
    if item.availability != "available":
        return replace(base, status="unavailable", error=item.reason)
    if query is None:
        assert metric and metric.corpus
        result = await _corpus(runtime, metric.corpus, base, cache_dir / f"{item.id}.json", refresh)
        # 各分项独立缓存和过期。顺序读取同站点的多个口径，避免瞬时并发。
        details = []
        for index, part in enumerate(metric.breakdown):
            info = SourceStat(item.id, "unknown", part.unit, part.url, part.field)
            path = cache_dir / f"{item.id}-{index}.json"
            details.append(await _corpus(runtime, part, info, path, refresh))
        return replace(result, breakdown=tuple(details))
    try:
        run = await runtime.search_detailed(
            query, domain=item.domain or "web", limit=1, providers=(item.id,)
        )
    except ProviderError as exc:
        return replace(base, status="failed", error=exc.code.value)
    matched = run.counts[0].matched
    return replace(
        base,
        status="reported" if matched is not None else "unknown",
        matched=matched,
        relation=run.counts[0].relation,
        observed_at=datetime.now(timezone.utc).isoformat(),
        age_seconds=0,
    )


async def collect_stats(
    runtime: AgentRuntime,
    sources: tuple[AgentSourceStatus, ...],
    metrics: dict[str, SourceMetrics],
    *,
    query: str | None,
    refresh: bool,
    cache_dir: Path,
) -> tuple[SourceStat, ...]:
    if query is not None and (not query.strip() or len(query) > 4096 or refresh):
        raise ProviderError(ProviderErrorCode.INVALID_REQUEST)
    gate = asyncio.Semaphore(4)

    async def collect(item: AgentSourceStatus) -> SourceStat:
        async with gate:
            return await source_stat(
                runtime,
                item,
                metrics.get(item.id),
                query=query,
                cache_dir=cache_dir,
                refresh=refresh,
            )

    return tuple(await asyncio.gather(*(collect(item) for item in sources)))
