"""Agent-facing facade: two actions (``search`` / ``fetch``) over the runtime.

Every entry point — MCP tools, the flat HTTP API, the CLI, and the package
root — goes through :class:`AgentRuntime`, so the same request yields the
same result regardless of entry. Built lazily on first use for library
callers; the server build wires its own instance explicitly.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass

from pydantic import ValidationError

from souwen.config import SouWenConfig, get_config
from souwen.inputs import (
    InputError,
    SearchInput,
    SearchPlan,
    check_filters,
    supported_filters,
    supported_matches,
)
from souwen.platform.provider_spi.dto import SearchMatch
from souwen.modules.fetch.application.reader import (
    DEFAULT_MAX_CHARS,
    FetchReaderService,
    FetchPage,
    format_fetch_error,
    format_fetch_page,
)
from souwen.modules.search.application.orchestration import SearchRun
from souwen.modules.search.application.projection import (
    CompactSearchSummary,
    format_search_error,
    format_search_summary,
    project_search_page,
)
from souwen.platform.provider_spi import (
    ExecutionContext,
    ProviderError,
    ProviderErrorCode,
    ProviderRef,
    RequestContext,
    SearchFilters,
    SearchPageRequest,
    SearchRequest,
)
from souwen.runtime import TargetRuntime, build_target_runtime
from souwen.stats import SourceStat, collect_stats

_AGENT_EXECUTION_TIMEOUT_SECONDS = 30.0


@dataclass(frozen=True, slots=True)
class AgentSourceStatus:
    """One provider in the ``/sources`` listing."""

    id: str
    kind: str
    domain: str | None
    availability: str
    reason: str
    missing_fields: tuple[str, ...] = ()
    supports_stats: bool = False
    stats_modes: tuple[str, ...] = ()
    search_filters: tuple[str, ...] = ()
    search_matches: tuple[str, ...] = ()


class AgentRuntime:
    """Own the target runtime plus the fetch reader cache for agent calls."""

    def __init__(self, runtime: TargetRuntime, config: SouWenConfig | None = None) -> None:
        from souwen.runtime import search_domains_by_provider

        self._runtime = runtime
        self._config = config or get_config()
        self._domains_by_provider = search_domains_by_provider()
        self._metrics = getattr(runtime.services, "metrics", {})
        self._reader = FetchReaderService(runtime.services.fetch)
        self._closed = False

    def _context(self) -> RequestContext:
        from souwen.common_runtime.observability import get_request_id

        return RequestContext(request_id=get_request_id())

    async def search(
        self,
        query: str,
        *,
        domain: str = "web",
        limit: int = 8,
        providers: tuple[str, ...] | None = None,
    ) -> CompactSearchSummary:
        page = await self._runtime.services.search.search(
            self._search_request(query, domain, limit, providers),
            self._context(),
            ExecutionContext.with_timeout(_AGENT_EXECUTION_TIMEOUT_SECONDS),
        )
        return project_search_page(page)

    async def search_detailed(
        self,
        query: str,
        *,
        domain: str = "web",
        limit: int = 8,
        providers: tuple[str, ...] | None = None,
        filters: SearchFilters | None = None,
        match: SearchMatch = "text",
    ) -> SearchRun:
        """一次搜索保留每条结果的来源、标识符和各源计数。"""
        return await self._runtime.services.search.search_with_counts(
            self._search_request(query, domain, limit, providers, filters, match),
            self._context(),
            ExecutionContext.with_timeout(_AGENT_EXECUTION_TIMEOUT_SECONDS),
        )

    @staticmethod
    def _search_request(
        query: str,
        domain: str,
        limit: int,
        providers: tuple[str, ...] | None,
        filters: SearchFilters | None = None,
        match: SearchMatch = "text",
    ) -> SearchRequest:
        try:
            if filters is not None:
                filters = SearchFilters.model_validate(filters)
                check_filters(providers, filters)
            return SearchRequest(
                query=query,
                match=match,
                domains=(domain,),
                filters=filters,
                page=SearchPageRequest(limit=limit),
                providers=(
                    tuple(ProviderRef(id=provider_id, kind="search") for provider_id in providers)
                    if providers is not None
                    else None
                ),
            )
        except (ValidationError, InputError):
            raise ProviderError(ProviderErrorCode.INVALID_REQUEST) from None

    async def fetch(
        self,
        url: str,
        *,
        max_chars: int = DEFAULT_MAX_CHARS,
        start: int = 0,
        provider: str | None = None,
        refresh: bool = False,
    ) -> FetchPage:
        return await self._reader.read(
            url,
            max_chars=max_chars,
            start=start,
            provider=provider,
            refresh=refresh,
            context=self._context(),
            execution=ExecutionContext.with_timeout(_AGENT_EXECUTION_TIMEOUT_SECONDS),
        )

    def sources(self) -> tuple[AgentSourceStatus, ...]:
        items = []
        for item in self._runtime.services.provider_items:
            metrics = self._metrics.get(item.provider)
            items.append(
                AgentSourceStatus(
                    id=item.provider,
                    kind=item.capabilities[0],
                    domain=self._domains_by_provider.get(item.provider),
                    availability=item.availability,
                    reason=item.reason,
                    missing_fields=item.missing_fields,
                    supports_stats=bool(metrics and metrics.modes),
                    stats_modes=metrics.modes if metrics else (),
                    search_filters=supported_filters(item.provider),
                    search_matches=supported_matches(item.provider),
                )
            )
        return tuple(items)

    def explain(self, request: SearchInput) -> SearchPlan:
        available = {s.id: s for s in self.sources() if s.domain == request.domain}
        defaults = self._config.search_defaults.get(request.domain, ())
        filters = request.filters
        fields = filters.model_dump(exclude_none=True) if filters else {}
        eligible, excluded = [], {}
        for key in request.providers or dict.fromkeys((*defaults, *available)):
            source = available[key]
            if request.match != "text" and request.match not in source.search_matches:
                excluded[key] = "unsupported_match"
            elif not fields.keys() <= set(source.search_filters):
                excluded[key] = "unsupported_filter"
            elif source.reason != "available":
                excluded[key] = source.reason
            # RFC 明确指定标准类型，允许选择仅点名时使用的来源。其余查询遵守用户的候选表。
            elif not request.providers and key not in defaults and request.match != "rfc":
                excluded[key] = "not_default"
            else:
                eligible.append(key)
        return SearchPlan(
            domain=request.domain,
            match=request.match,
            limit=request.limit,
            filters=fields,
            eligible=tuple(eligible),
            excluded=excluded,
        )

    async def stats(
        self,
        provider: str | None = None,
        *,
        domain: str | None = None,
        query: str | None = None,
        refresh: bool = False,
    ) -> tuple[SourceStat, ...]:
        """读取支持计数的源，点名不支持的源时返回明确的 unsupported。"""
        if (
            (domain is not None and domain not in self._domains_by_provider.values())
            or (query is not None and not isinstance(query, str))
            or not isinstance(refresh, bool)
        ):
            raise ProviderError(ProviderErrorCode.INVALID_REQUEST)
        sources = tuple(
            item
            for item in self.sources()
            if (
                item.id == provider
                if provider is not None
                else ("query" if query is not None else "corpus") in item.stats_modes
            )
            and (domain is None or item.domain == domain)
        )
        if provider is not None and not sources:
            raise ProviderError(ProviderErrorCode.INVALID_REQUEST)
        return await collect_stats(
            self,
            sources,
            self._metrics,
            query=query,
            refresh=refresh,
            cache_dir=self._config.data_path / "stats",
        )

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        await self._runtime.close()


_instance: AgentRuntime | None = None
_instance_lock = threading.Lock()


def get_agent_runtime() -> AgentRuntime:
    """Lazily build the process-wide agent runtime for library callers."""

    global _instance
    with _instance_lock:
        if _instance is None:
            _instance = AgentRuntime(build_target_runtime(get_config()))
        return _instance


async def search(
    query: str,
    domain: str = "web",
    limit: int = 8,
) -> str:
    """Search free sources in one domain and return the compact text form."""

    runtime = get_agent_runtime()
    try:
        summary = await runtime.search(query, domain=domain, limit=limit)
    except Exception as exc:
        return _safe_failure(exc, format_search_error)
    return format_search_summary(summary)


async def fetch(
    url: str,
    max_chars: int = DEFAULT_MAX_CHARS,
    start: int = 0,
) -> str:
    """Fetch one URL and return one bounded page of its text content."""

    runtime = get_agent_runtime()
    try:
        page = await runtime.fetch(url, max_chars=max_chars, start=start)
    except Exception as exc:
        return _safe_failure(exc, format_fetch_error)
    return format_fetch_page(page)


def _safe_failure(exc: Exception, formatter) -> str:
    if isinstance(exc, ProviderError):
        return formatter(exc)
    return f"Request failed ({type(exc).__name__}). To proceed: retry, or narrow the request."


__all__ = ["AgentRuntime", "AgentSourceStatus", "fetch", "get_agent_runtime", "search"]
