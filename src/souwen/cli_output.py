"""一次性命令的文本与 JSON 输出。服务端继续使用原有的紧凑投影。"""

from __future__ import annotations

import json
import sys
from dataclasses import asdict
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from souwen.modules.search.application.orchestration import SearchRun
    from souwen.stats import SourceStat


def emit(payload, text: str, as_json: bool) -> None:
    print(json.dumps(payload, ensure_ascii=False) if as_json else text)


def error(message: str, status: int, as_json: bool, **details) -> int:
    if as_json:
        if "code" in details:
            details = {
                "provider": None,
                "failed": [],
                "retryable": False,
                "retry_after_seconds": None,
                **details,
            }
        print(json.dumps({"error": message, **details}, ensure_ascii=False), file=sys.stderr)
    else:
        print(f"souwen: {message}", file=sys.stderr)
    return status


def search_output(run: SearchRun, *, domain: str, stats: bool, as_json: bool) -> None:
    from souwen.modules.search.application.projection import (
        format_search_summary,
        project_search_page,
    )

    page = run.page
    summary = project_search_page(page)
    if as_json:
        results = []
        for item, compact in zip(page.items, summary.results, strict=True):
            attrs = item.attributes
            providers = tuple(
                dict.fromkeys(p.provider for p in item.provenance if p.outcome == "success")
            )
            results.append(
                {
                    **asdict(compact),
                    "id": item.id,
                    "provider": providers[0] if providers else None,
                    "sources": providers,
                    "identifiers": [entry.model_dump() for entry in attrs.identifiers]
                    if attrs
                    else [],
                    "citation_count": attrs.citation_count if attrs else None,
                    "open_access": attrs.open_access if attrs else None,
                    "resource_type": attrs.resource_type if attrs else None,
                }
            )
        payload = {
            "domain": domain,
            "results": results,
            "returned": len(results),
            "sources": summary.sources,
            "succeeded": page.meta.succeeded,
            "partial": page.meta.partial,
            "failed": [item.model_dump() for item in page.meta.failed],
        }
        if stats:
            payload["stats"] = [asdict(count) for count in run.counts]
        emit(payload, "", True)
        return
    print(format_search_summary(summary, exclusions=run.exclusions))
    if stats:
        print(f"合并后返回 {len(page.items)} 条")
        for count in run.counts:
            matched = "不支持" if count.status == "unsupported" else "未知"
            if count.matched is not None:
                matched = format_count(count.matched, count.relation)
            print(f"  {count.provider}  命中 {matched}  本页 {count.returned}")
    for failure in page.meta.failed:
        print(f"  {failure.provider}  {failure.code}", file=sys.stderr)


def format_count(value: int, relation: str | None) -> str:
    prefix = {"gte": "≥", "estimate": "约 "}.get(relation, "")
    return f"{prefix}{value:,}"


def stat_line(stat: SourceStat) -> str:
    count = stat.corpus_count if stat.corpus_count is not None else stat.matched
    number = f"{format_count(count, stat.relation)} {stat.unit}" if count is not None else "—"
    age = f"  缓存 {stat.age_seconds} 秒" if stat.cached else ""
    observed = f"  {stat.observed_at}" if stat.observed_at else ""
    problem = f"  {stat.error}" if stat.error else ""
    return f"{stat.provider:<18} {number}  {stat.status}{observed}{age}{problem}"
