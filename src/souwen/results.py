"""原生 SDK、CLI 详细 JSON 与 HTTP 详细响应共用的公开结果。"""

from __future__ import annotations

import math
from datetime import datetime
from time import monotonic
from typing import Literal

from souwen.agent import AgentRuntime
from souwen.inputs import FetchInput, SearchInput
from souwen.modules.fetch.application.reader import FetchPage
from souwen.modules.search.application.orchestration import ProviderCount, SearchRun
from souwen.platform.provider_spi import (
    CanonicalModel,
    ProviderError,
    ProviderErrorCode,
    ProviderFailure,
    SearchAttributes,
    SearchDomain,
    SearchIdentifier,
    SearchItem,
    SearchMetadata,
    SourceFailure,
)


MessageCode = Literal[
    "partial_results",
    "incomplete_results",
    "records_dropped",
    "filter_mismatch",
    "filter_unverified",
    "early_stop",
    "more_matches",
    "result_limit",
    "no_results",
    "low_quality",
    "archive_snapshot",
    "source_truncated",
    "more_content",
]


class Message(CanonicalModel):
    """调用方按 code 判断下一步，message 可直接展示。"""

    code: MessageCode
    level: Literal["info", "warning"]
    message: str


class FilterNotice(Message):
    provider: str
    count: int


def _info(code: MessageCode, text: str) -> Message:
    return Message(code=code, level="info", message=text)


def _warning(code: MessageCode, text: str) -> Message:
    return Message(code=code, level="warning", message=text)


class ErrorInfo(CanonicalModel):
    code: ProviderErrorCode
    provider: str | None
    retryable: bool
    retry_after_seconds: float | None
    failed: tuple[SourceFailure | ProviderFailure, ...]

    @classmethod
    def from_error(cls, exc: ProviderError) -> ErrorInfo:
        delay = exc.retry_after_seconds
        return cls(
            code=exc.code,
            provider=exc.provider_id,
            retryable=exc.retryable,
            retry_after_seconds=delay if delay is not None and math.isfinite(delay) else None,
            failed=exc.failures,
        )


class SearchHit(CanonicalModel):
    id: str
    title: str
    url: str | None
    snippet: str | None
    rank: int
    sources: tuple[str, ...]
    identifiers: tuple[SearchIdentifier, ...]
    authors: tuple[str, ...]
    year: int | None
    metadata: SearchMetadata
    field_sources: dict[str, str]
    citation_counts: dict[str, int]

    @classmethod
    def from_item(cls, item: SearchItem, rank: int) -> SearchHit:
        attrs = item.attributes or SearchAttributes()
        return cls(
            id=item.id,
            title=item.title,
            url=str(item.url) if item.url is not None else None,
            snippet=(item.snippet or "").strip() or None,
            rank=rank,
            sources=tuple(
                dict.fromkeys(p.provider for p in item.provenance if p.outcome == "success")
            ),
            identifiers=attrs.identifiers,
            authors=attrs.authors,
            year=attrs.year,
            metadata=SearchMetadata(**attrs.model_dump(include=set(SearchMetadata.model_fields))),
            field_sources=item.field_sources,
            citation_counts=item.citation_counts,
        )


class SearchInfo(CanonicalModel):
    domain: SearchDomain
    limit: int
    requested: tuple[str, ...]
    attempted: tuple[str, ...]
    succeeded: tuple[str, ...]
    failed: tuple[SourceFailure, ...]
    skipped: tuple[str, ...]
    cancelled: tuple[str, ...]
    partial: bool


class SearchStats(CanonicalModel):
    """仅统计本次实际收到的记录。各源的 matched 不参与加总。"""

    received: int
    unique: int
    duplicates: int
    returned: int
    omitted: int
    duration_ms: int


class SearchResult(CanonicalModel):
    items: tuple[SearchHit, ...]
    meta: SearchInfo
    counts: tuple[ProviderCount, ...]
    stats: SearchStats
    messages: tuple[FilterNotice | Message, ...]


class FetchInfo(CanonicalModel):
    requested_url: str
    attempted: tuple[str, ...]
    cached: bool
    partial: bool
    quality: Literal["high", "low"] | None
    format: Literal["markdown", "text", "html"] | None
    media_type: str | None
    charset: str | None
    retrieved_at: datetime | None
    author: str | None
    published_date: str | None
    language: str | None
    site_name: str | None
    archived: bool
    archived_at: datetime | None
    archive_url: str | None


class FetchStats(CanonicalModel):
    returned_chars: int
    duration_ms: int


class PageContent(CanonicalModel):
    """所有入口的正文切片，截断与分页相互独立。"""

    title: str | None
    url: str
    content: str
    total_chars: int
    start: int
    next_start: int | None
    egress: str
    sources: tuple[str, ...]
    truncated: bool

    @classmethod
    def from_page(cls, page: FetchPage) -> PageContent:
        return cls.model_validate(page, from_attributes=True)


class FetchResult(PageContent):
    meta: FetchInfo
    stats: FetchStats
    messages: tuple[Message, ...]


async def search_run(agent: AgentRuntime, request: SearchInput) -> SearchRun:
    providers = request.providers
    if not providers and (request.match != "text" or request.filters):
        providers = agent.explain(request).eligible
        if not providers:
            raise ProviderError(ProviderErrorCode.PROVIDER_UNAVAILABLE)
    return await agent.search_detailed(
        request.query,
        domain=request.domain,
        limit=request.limit,
        providers=providers,
        filters=request.filters,
        **({"match": request.match} if request.match != "text" else {}),
    )


async def search_result(agent: AgentRuntime, request: SearchInput) -> SearchResult:
    started = monotonic()
    run = await search_run(agent, request)
    page = run.page
    meta = page.meta
    reported = {*meta.succeeded, *(e.provider for e in meta.failed), *run.cancelled}
    skipped = tuple(p for p in meta.requested if p not in reported)
    received = sum(row.returned for row in run.counts)
    returned = len(page.items)
    unique = returned if run.unique_count is None else run.unique_count
    messages = []
    if meta.partial:
        messages.append(_warning("partial_results", "部分来源失败，请查看 meta.failed。"))
    if skipped or run.cancelled:
        messages.append(_info("early_stop", "结果已足够，部分候选来源未执行或已取消。"))
    for provider in run.incomplete_sources:
        messages.append(_warning("incomplete_results", f"{provider} 明确报告检索结果不完整。"))
    for provider, count in run.dropped_records.items():
        messages.append(_warning("records_dropped", f"{provider} 有 {count} 条记录未能解析。"))
    for provider, reasons in run.exclusions.items():
        for code, count in reasons.items():
            why = "不符合筛选条件" if code == "filter_mismatch" else "缺少核对筛选条件的字段"
            messages.append(
                FilterNotice(
                    code=code,
                    level="warning",
                    message=f"{provider} 有 {count} 条记录{why}，已排除。",
                    provider=provider,
                    count=count,
                )
            )
    if any(
        row.matched is not None
        and row.matched
        > row.returned
        + run.dropped_records.get(row.provider, 0)
        + sum(run.exclusions.get(row.provider, {}).values())
        for row in run.counts
    ):
        messages.append(
            _info("more_matches", "有来源报告的命中量高于本页取得的条数，请查看 counts。")
        )
    if unique > returned:
        messages.append(_info("result_limit", "部分去重后的记录超出本次返回上限。"))
    if not returned and not (run.incomplete_sources or run.dropped_records or run.exclusions):
        messages.append(_info("no_results", "成功响应的来源未返回记录。"))
    return SearchResult(
        items=tuple(SearchHit.from_item(item, rank) for rank, item in enumerate(page.items, 1)),
        meta=SearchInfo(
            domain=request.domain,
            limit=request.limit,
            requested=meta.requested,
            attempted=run.attempted,
            succeeded=meta.succeeded,
            partial=meta.partial,
            skipped=skipped,
            cancelled=run.cancelled,
            failed=tuple(
                SourceFailure(
                    provider=e.provider,
                    code=e.code,
                    retry_after_seconds=run.retry_after_seconds.get(e.provider),
                )
                for e in meta.failed
            ),
        ),
        counts=run.counts,
        stats=SearchStats(
            received=received,
            unique=unique,
            duplicates=received - unique,
            returned=returned,
            omitted=unique - returned,
            duration_ms=int((monotonic() - started) * 1000),
        ),
        messages=tuple(messages),
    )


async def fetch_page(agent: AgentRuntime, request: FetchInput) -> FetchPage:
    return await agent.fetch(
        request.url,
        max_chars=request.max_chars,
        start=request.start,
        provider=request.provider,
    )


async def fetch_result(agent: AgentRuntime, request: FetchInput) -> FetchResult:
    started = monotonic()
    page = await fetch_page(agent, request)
    metadata = page.metadata
    archived = bool(metadata and metadata.archived)
    quality = metadata.quality if metadata else None
    messages = []
    if archived:
        messages.append(_warning("archive_snapshot", "正文来自历史快照，请核对快照时间。"))
    if quality == "low":
        messages.append(_warning("low_quality", "提取的正文较短，请核对原网页。"))
    if page.truncated:
        messages.append(_warning("source_truncated", "上游正文已截断，续读仅覆盖已取得的部分。"))
    if page.next_start is not None:
        messages.append(_info("more_content", "正文还有下一页，请将续读位置作为下一次的 start。"))
    return FetchResult(
        **PageContent.from_page(page).model_dump(),
        meta=FetchInfo(
            requested_url=request.url,
            attempted=page.attempted or page.sources,
            cached=page.cached,
            partial=page.partial or page.truncated or quality == "low",
            quality=quality,
            format=metadata.format if metadata else None,
            media_type=metadata.media_type if metadata else None,
            charset=metadata.charset.lower() if metadata and metadata.charset else None,
            retrieved_at=metadata.retrieved_at if metadata else None,
            author=metadata.author if metadata else None,
            published_date=metadata.published_date if metadata else None,
            language=metadata.language if metadata else None,
            site_name=metadata.site_name if metadata else None,
            archived=archived,
            archived_at=metadata.archived_at if metadata else None,
            archive_url=metadata.archive_url if metadata else None,
        ),
        stats=FetchStats(
            returned_chars=len(page.content), duration_ms=int((monotonic() - started) * 1000)
        ),
        messages=tuple(messages),
    )
