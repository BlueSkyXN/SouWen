"""``souwen doctor --live``: per-egress-level source census in-process (SPEC 6.1).

Reuses the frozen census queries (scripts/census/queries.json) and the
PASS/WARN/FAIL verdict semantics, but executes through the module services
directly with the egress planner pinned to one level, so every source gets
a result at every level without going through HTTP.
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

from souwen.config import SouWenConfig, get_config
from souwen.platform.provider_spi import (
    ExecutionContext,
    ProviderError,
    ProviderErrorCode,  # noqa: F401 — tests/诊断脚本按 doctor.ProviderErrorCode 引用
    ProviderRef,
    RequestContext,
    SearchPageRequest,
    SearchRequest,
)
from souwen.server.v2_runtime import TargetRuntime, build_target_runtime

_QUERIES_CANDIDATES = (
    Path("scripts/census/queries.json"),
    Path("/app/scripts/census/queries.json"),
    Path(__file__).with_name("census_queries.json"),
)
_PROBES_PER_SOURCE = 3
_MIN_VALID_RESULTS = 3
# browser 级共享一个 Chromium 池（默认 2 页）；探测并发高于页数只会排队，
# 每个探测再乘 30s 超时会集体超时。browser 级按池容量节流，其余级别放开。
_BROWSER_PROBE_CONCURRENCY = 2
_FETCH_PROBES_PER_LEVEL = 3


@dataclass(slots=True)
class LevelVerdict:
    source: str
    level: str
    outcome: str
    valid_count: int
    total: int
    detail: str = ""
    # 实际作用到传输的级别；None = 该源的客户端不经出口阶梯（如纯 API 客户端）
    used_level: str | None = None
    # 程序错误（planner/接口断裂等）与上游失败分开：前者不算体检判定
    program_error: str | None = None


@dataclass(slots=True)
class LiveReport:
    level: str
    started_at: str
    duration_seconds: float
    verdicts: list[LevelVerdict] = field(default_factory=list)

    @property
    def counts(self) -> dict[str, int]:
        counts = {"PASS": 0, "WARN": 0, "FAIL": 0, "ERROR": 0, "SKIP": 0}
        for verdict in self.verdicts:
            counts[verdict.outcome] = counts.get(verdict.outcome, 0) + 1
        return counts


class _PinnedPlanner:
    """Planner that always answers with one fixed level (doctor --live).

    记录每个主机实际拿到的级别（requested → actual）：请求 browser 但源
    max=proxy 时实际执行 proxy，报告必须记实际值而非请求值。源声明的
    传输主机若从未 plan，说明其客户端不走出口阶梯，verdict 如实标注
    used_level=None。实现 BaseScraper 依赖的完整 planner 接口
    （effective_bounds/plan/report_*）。
    """

    def __init__(self, level_name: str, proxy_provider) -> None:
        self.level_name = level_name
        self._proxy_provider = proxy_provider
        self.planned_hosts: set[str] = set()
        # host → 实际执行的 EgressLevel；报告的 used_level 以此为准
        self.actual_levels: dict[str, object] = {}
        self.program_errors: list[str] = []

    def effective_bounds(self, bounds):
        from souwen.common_runtime.egress.levels import EgressBounds, EgressLevel

        # 钳到源声明的范围内：请求比源 min 低的级别没有意义，
        # 高于源 max 的级别说明该源本来就不允许（降级如实记录）。
        pinned = parse_level(self.level_name)
        low = max(int(bounds.min_level), min(int(bounds.max_level), int(pinned)))
        high = min(int(bounds.max_level), max(int(bounds.min_level), int(pinned)))
        return EgressBounds(min_level=EgressLevel(low), max_level=EgressLevel(max(low, high)))

    def plan(self, host: str, bounds):
        key = (host or "").lower().lstrip(".")
        self.planned_hosts.add(key)
        pinned = parse_level(self.level_name)
        clamped = self.effective_bounds(bounds).clamp(pinned)
        # 代理按实际执行级别解析：clamp 之后仍是 proxy 才提供代理
        proxy = self._proxy_provider() if clamped.label == "proxy" else None
        self.actual_levels[key] = clamped
        return _Decision(clamped, proxy, "doctor-pinned")

    def report_success(self, host, level) -> None:
        return None

    def report_failure(self, host, level) -> None:
        return None


def parse_level(name: str):
    from souwen.common_runtime.egress.levels import parse_egress_level

    return parse_egress_level(name)


@dataclass(frozen=True, slots=True)
class _Decision:
    level: object
    proxy: str | None
    reason: str


def _load_queries() -> dict:
    import os

    override = Path(os.environ.get("SOUWEN_CENSUS_QUERIES", ""))
    for candidate in (override, *_QUERIES_CANDIDATES):
        if candidate and candidate.is_file():
            return json.loads(candidate.read_text(encoding="utf-8"))
    raise FileNotFoundError(
        "frozen census queries not found; run from the repo or set SOUWEN_CENSUS_QUERIES"
    )


def _verdict(valid: int, total: int) -> str:
    if total <= 0:
        return "SKIP"
    if valid >= 2:
        return "PASS"
    if valid == 1:
        return "WARN"
    return "FAIL"


def _item_valid(item) -> bool:
    url = str(item.url) if getattr(item, "url", None) is not None else ""
    title = (getattr(item, "title", "") or "").strip()
    return bool(title) and url.startswith(("http://", "https://"))


async def _probe_source(runtime: TargetRuntime, source: str, queries: list[str]) -> LevelVerdict:
    valid = 0
    detail = ""
    program_error: str | None = None
    for query in queries[:_PROBES_PER_SOURCE]:
        request = SearchRequest(
            query=query,
            domains=(_domain_for(runtime, source),),
            providers=(ProviderRef(id=source, kind="search"),),
            page=SearchPageRequest(limit=5),
        )
        try:
            page = await runtime.services.search.search(
                request,
                RequestContext(request_id=f"doctor-{source}"),
                ExecutionContext.with_timeout(30),
            )
        except Exception as exc:
            if isinstance(exc, ProviderError):
                code = getattr(exc, "code", None)
                detail = str(getattr(code, "value", type(exc).__name__))
                continue
            # 程序错误（AttributeError/TypeError/接口断裂）不算体检数据，
            # 显式记录避免把实现缺陷吞成"源失效"。
            program_error = type(exc).__name__
            break
        if sum(1 for item in page.items if _item_valid(item)) >= _MIN_VALID_RESULTS:
            valid += 1
        elif not detail:
            detail = f"only {len(page.items)} items"
    return LevelVerdict(
        source=source,
        level="",
        outcome=("ERROR" if program_error else _verdict(valid, _PROBES_PER_SOURCE)),
        valid_count=valid,
        total=_PROBES_PER_SOURCE,
        detail=detail,
        program_error=program_error,
    )


async def _probe_fetch_targets(
    runtime: TargetRuntime, queries: dict, provider: str | None = None
) -> list[LevelVerdict]:
    """每级别抽样固定抓取 URL（fetch 模式）：覆盖抓取链而不仅是搜索源。

    queries.json 的 fetch_urls 按 static/js/anticrawl 三类组织；每类取
    首个，保证三类链路（静态、JS 渲染、反爬）都有覆盖。
    """

    groups = queries.get("fetch_urls") or {}
    if isinstance(groups, dict):
        targets: list[str] = []
        for entries in groups.values():
            if isinstance(entries, list) and entries:
                targets.append(str(entries[0]))
    elif isinstance(groups, list):
        targets = [str(item) for item in groups[:_FETCH_PROBES_PER_LEVEL]]
    else:
        targets = []
    if provider is not None:
        targets = queries.get("fetch_source_probes", {}).get(provider, [])
    targets = targets[:_FETCH_PROBES_PER_LEVEL]
    if not targets:
        return []
    from souwen.platform.provider_spi import (
        FetchRequest,
    )

    verdicts: list[LevelVerdict] = []
    for target_url in targets:
        label = f"fetch:{provider}:{target_url[:48]}" if provider else f"fetch:{target_url[:48]}"
        valid = False
        used = None
        try:
            batch = await runtime.services.fetch.fetch(
                FetchRequest(
                    targets=(target_url,),
                    providers=(ProviderRef(id=provider, kind="fetch"),) if provider else None,
                ),
                RequestContext(request_id=f"doctor-fetch-{target_url[:40]}"),
                ExecutionContext.with_timeout(30),
            )
            item = batch.items[0]
            content = (item.content or "").strip()
            # 与 census 冻结口径一致：≥500 字符且非验证/错误页（非仅非空）
            from souwen.common_runtime.content import is_interstitial

            valid = bool(
                item.status == "success"
                and len(content) >= 500
                and not is_interstitial(content, getattr(item, "title", None))
            )
            if item.status == "success" and not valid:
                detail = f"content too short or blocked ({len(content)} chars)"
            else:
                detail = (
                    ""
                    if valid
                    else str(getattr(getattr(item, "error", None), "code", "empty content"))
                )
            outcome = "PASS" if valid else "FAIL"
            used = getattr(item.content_metadata, "egress", None) if item.content_metadata else None
        except Exception as exc:
            if isinstance(exc, ProviderError):
                outcome = "FAIL"
                code = getattr(exc, "code", None)
                detail = str(getattr(code, "value", type(exc).__name__))
            else:
                verdicts.append(
                    LevelVerdict(
                        source=label,
                        level="",
                        outcome="ERROR",
                        valid_count=0,
                        total=1,
                        detail="",
                        used_level=None,
                        program_error=type(exc).__name__,
                    )
                )
                continue
        verdicts.append(
            LevelVerdict(
                source=label,
                level="",
                outcome=outcome,
                valid_count=1 if valid else 0,
                total=1,
                detail=detail,
                used_level=used,
            )
        )
    return verdicts


def _domain_for(runtime: TargetRuntime, source: str) -> str:
    for item in runtime.services.provider_items:
        if item.provider == source:
            domain = getattr(item, "domain", None)
            if domain:
                return domain
    from souwen.server.v2_runtime import search_domains_by_provider

    return search_domains_by_provider().get(source, "web")


def run_live_census(levels: list[str], *, only: set[str] | None = None) -> list[LiveReport]:
    """Run the frozen per-source probes at each pinned egress level."""

    from souwen.common_runtime.egress import planner as planner_module

    previous = planner_module._planner
    try:
        return _run_levels(levels, only=only)
    finally:
        planner_module._planner = previous


def _run_levels(levels: list[str], *, only: set[str] | None) -> list[LiveReport]:
    queries = _load_queries()
    config: SouWenConfig = get_config()
    proxy_provider = lambda: config.get_proxy() or None  # noqa: E731

    reports: list[LiveReport] = []
    for level in levels:
        from souwen.common_runtime.egress import planner as planner_module

        planner_module._planner = _PinnedPlanner(level, proxy_provider)
        runtime = build_target_runtime(config)
        started = time.time()
        report = LiveReport(
            level=level,
            started_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            duration_seconds=0.0,
        )
        from souwen.server.v2_runtime import search_source_hosts

        source_hosts = search_source_hosts()
        catalog = {item.provider: item for item in runtime.services.provider_items}
        sources = [
            item.provider
            for item in runtime.services.provider_items
            if item.capabilities[0] == "search" and item.availability == "available"
        ]
        if only is not None:
            if not only or only - catalog.keys():
                asyncio.run(runtime.close())
                raise ValueError("Unknown source id. Check the names in /sources.")
            sources = [source for source in sources if source in only]
        unavailable = [
            item.provider
            for item in runtime.services.provider_items
            if item.capabilities[0] == "search" and item.availability != "available"
        ]
        if only is not None:
            unavailable = [
                name for name in sorted(only) if catalog[name].availability != "available"
            ]

        def source_queries(source: str) -> list[str]:
            return (
                queries.get("sources", {})
                .get(source, {})
                .get("probes", queries["domains"][_domain_for(runtime, source)])
            )

        async def run_all():
            # 探测与 close 必须在同一个事件循环里（httpx 客户端不能跨 loop 关闭）
            if level == "browser":
                # 共享 Chromium 池页数有限：并发超过池容量只会排队并把超时叠加
                semaphore = asyncio.Semaphore(_BROWSER_PROBE_CONCURRENCY)

                async def bounded(source: str):
                    async with semaphore:
                        return await _probe_source(runtime, source, source_queries(source))

                probes = [bounded(source) for source in sources]
            else:
                probes = [
                    _probe_source(
                        runtime,
                        source,
                        source_queries(source),
                    )
                    for source in sources
                ]
            try:
                verdicts = list(await asyncio.gather(*probes))
                if only is None:
                    verdicts += await _probe_fetch_targets(runtime, queries)
                else:
                    for name in sorted(only):
                        item = catalog[name]
                        if item.capabilities[0] == "fetch" and item.availability == "available":
                            verdicts += await _probe_fetch_targets(runtime, queries, name)
                return verdicts
            finally:
                from souwen.common_runtime.provider_support.browser_fetch import close_shared_pools

                try:
                    await runtime.close()
                finally:
                    await close_shared_pools()

        verdicts = asyncio.run(run_all())
        planner = planner_module._planner
        planned = planner.planned_hosts
        actual_levels = planner.actual_levels
        for verdict in verdicts:
            verdict.level = level
            if verdict.source.startswith("fetch:"):
                # fetch 探测的 used_level 来自 ContentMetadata.egress（实际执行值）
                continue
            host = (source_hosts.get(verdict.source) or "").lower().lstrip(".")
            actual = actual_levels.get(host)
            if host and host in planned and actual is not None:
                actual_label = getattr(actual, "label", str(actual))
                verdict.used_level = actual_label
                if actual_label != level:
                    # 请求级别超出源声明范围被钳制——如实标注，不冒充通过
                    verdict.detail = (verdict.detail + "; " if verdict.detail else "") + (
                        f"requested {level} clamped to source ceiling {actual_label}"
                    )
            else:
                verdict.detail = (verdict.detail + "; " if verdict.detail else "") + (
                    "client bypasses egress ladder (pin not applied)"
                )
        for source in unavailable:
            reason = getattr(catalog.get(source), "reason", None)
            verdicts.append(
                LevelVerdict(
                    source=source,
                    level=level,
                    outcome="SKIP",
                    valid_count=0,
                    total=0,
                    detail=f"unavailable ({reason or 'unknown'})",
                    used_level=None,
                )
            )
        report.verdicts = list(verdicts)
        report.duration_seconds = round(time.time() - started, 1)
        reports.append(report)
    return reports


def print_live_reports(
    reports: list[LiveReport], *, json_file: str | None = None, json_stdout: bool = False
) -> None:
    if json_file or json_stdout:
        payload = [dataclasses.asdict(report) for report in reports]
        if json_file:
            Path(json_file).parent.mkdir(parents=True, exist_ok=True)
            Path(json_file).write_text(
                json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            print(f"\nreport written to {json_file}", file=sys.stderr)
        if json_stdout:
            print(json.dumps(payload, ensure_ascii=False))
            return
    for report in reports:
        counts = report.counts
        print(
            f"\n== egress level {report.level} ({report.duration_seconds}s) "
            f"PASS={counts.get('PASS', 0)} WARN={counts.get('WARN', 0)} "
            f"FAIL={counts.get('FAIL', 0)} ERROR={counts.get('ERROR', 0)} "
            f"SKIP={counts.get('SKIP', 0)} =="
        )
        for verdict in sorted(report.verdicts, key=lambda v: (v.outcome != "PASS", v.source)):
            marker = {"PASS": "+", "WARN": "~", "FAIL": "x", "SKIP": "-", "ERROR": "!"}.get(
                verdict.outcome, "?"
            )
            used = verdict.used_level or "no-ladder"
            detail = verdict.detail
            if verdict.program_error:
                detail = (
                    detail + "; " if detail else ""
                ) + f"PROGRAM-ERROR {verdict.program_error}"
            print(
                f"  [{marker}] {verdict.source:22} {verdict.valid_count}/{verdict.total} "
                f"used={used:11} {detail}"
            )


__all__ = ["LiveReport", "LevelVerdict", "print_live_reports", "run_live_census"]
