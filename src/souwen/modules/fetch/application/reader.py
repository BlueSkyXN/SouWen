"""URL reader with in-process caching and ``max_chars``/``start`` pagination.

SPEC 2.3/4.5: one ``fetch(url, max_chars, start)`` call returns a metadata
line plus the requested slice of the page body; the full body of a URL is
cached in-process for ten minutes so continuation reads do not refetch.
"""

from __future__ import annotations

import asyncio
import time
from weakref import WeakValueDictionary
from collections import OrderedDict
from dataclasses import dataclass
from typing import Protocol

from pydantic import ValidationError

from souwen.common_runtime.content import is_interstitial
from souwen.platform.provider_spi import (
    ContentMetadata,
    FetchContentOptions,
    ExecutionContext,
    FetchBatch,
    FetchRequest,
    ProviderError,
    ProviderErrorCode,
    ProviderRef,
    RequestContext,
)

DEFAULT_MAX_CHARS = 20_000
DEFAULT_CACHE_TTL_SECONDS = 600.0
DEFAULT_CACHE_MAX_ENTRIES = 128


class FetchModuleLike(Protocol):
    async def fetch(
        self,
        request: FetchRequest,
        context: RequestContext,
        execution: ExecutionContext,
    ) -> FetchBatch: ...


@dataclass(frozen=True, slots=True)
class FetchPage:
    """One bounded slice of a fetched page, flat for every entry point."""

    title: str | None
    url: str
    content: str
    total_chars: int
    start: int
    next_start: int | None
    egress: str
    sources: tuple[str, ...]
    truncated: bool = False
    metadata: ContentMetadata | None = None
    partial: bool = False
    attempted: tuple[str, ...] = ()
    cached: bool = False


@dataclass(frozen=True, slots=True)
class _CacheEntry:
    page_source: FetchPageSource
    expires_at: float


@dataclass(frozen=True, slots=True)
class FetchPageSource:
    """Full-body fetch outcome kept in the cache between paginated reads."""

    title: str | None
    final_url: str
    content: str
    providers: tuple[str, ...]
    egress: str = "direct"
    truncated: bool = False
    metadata: ContentMetadata | None = None
    partial: bool = False
    attempted: tuple[str, ...] = ()


class FetchReaderService:
    """Cache full pages, hand out bounded slices, keep failures actionable."""

    def __init__(
        self,
        module: FetchModuleLike,
        *,
        cache_ttl_seconds: float = DEFAULT_CACHE_TTL_SECONDS,
        cache_max_entries: int = DEFAULT_CACHE_MAX_ENTRIES,
        clock=time.monotonic,
    ) -> None:
        self._module = module
        self._ttl = cache_ttl_seconds
        self._max_entries = max(1, cache_max_entries)
        self._cache: OrderedDict[str, _CacheEntry] = OrderedDict()
        self._clock = clock
        self._locks: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()
        self._cached_chars = 0

    async def read(
        self,
        url: str,
        *,
        max_chars: int = DEFAULT_MAX_CHARS,
        start: int = 0,
        provider: str | None = None,
        refresh: bool = False,
        context: RequestContext,
        execution: ExecutionContext,
    ) -> FetchPage:
        if max_chars < 1:
            raise ProviderError(ProviderErrorCode.INVALID_REQUEST)
        if start < 0:
            raise ProviderError(ProviderErrorCode.INVALID_REQUEST)

        # 点名源的内容与默认抓取可能不同，缓存键带上源名。
        cache_key = url if provider is None else f"{provider}:{url}"
        # 并发首次读取同一页只抓一次，等候者在锁内重新检查缓存。
        lock = self._locks.setdefault(cache_key, asyncio.Lock())
        try:
            await asyncio.wait_for(lock.acquire(), timeout=execution.remaining_seconds)
        except asyncio.TimeoutError:
            raise ProviderError(ProviderErrorCode.DEADLINE_EXCEEDED) from None
        try:
            execution.raise_if_cancelled_or_expired()
            cached = self._cache.get(cache_key)
            if not refresh and cached is not None and cached.expires_at > self._clock():
                cache_hit = True
                self._cache.move_to_end(cache_key)
                source = cached.page_source
            else:
                cache_hit = False
                if cached is not None:
                    self._cached_chars -= len(self._cache.pop(cache_key).page_source.content)
                source = await self._fetch_full(url, provider, context, execution)
                self._cache[cache_key] = _CacheEntry(source, expires_at=self._clock() + self._ttl)
                self._cached_chars += len(source.content)
                # 加大单页上限后，仍按原有最多 128 × 20 万字符控制总驻留量。
                while len(self._cache) > self._max_entries or self._cached_chars > 25_600_000:
                    _, old = self._cache.popitem(last=False)
                    self._cached_chars -= len(old.page_source.content)
        finally:
            lock.release()

        total = len(source.content)
        if start > total:
            start = total
        chunk = source.content[start : start + max_chars]
        next_start = start + max_chars if start + max_chars < total else None
        return FetchPage(
            title=source.title,
            url=source.final_url,
            content=chunk,
            total_chars=total,
            start=start,
            next_start=next_start,
            egress=source.egress,
            sources=source.providers,
            truncated=source.truncated,
            metadata=source.metadata,
            partial=source.partial,
            attempted=source.attempted,
            cached=cache_hit,
        )

    async def _fetch_full(
        self,
        url: str,
        provider: str | None,
        context: RequestContext,
        execution: ExecutionContext,
    ) -> FetchPageSource:
        try:
            request = FetchRequest(
                targets=(url,),
                content=FetchContentOptions(max_code_points=1_000_000),
                providers=(
                    (ProviderRef(id=provider, kind="fetch"),) if provider is not None else None
                ),
            )
        except ValidationError:
            raise ProviderError(ProviderErrorCode.INVALID_REQUEST) from None
        batch = await self._module.fetch(request, context, execution)
        result = batch.items[0]
        if result.status != "success" or result.content is None:
            raise _reader_error(result.error)
        if is_interstitial(result.content, result.title):
            raise ProviderError(
                ProviderErrorCode.INVALID_UPSTREAM_RESPONSE,
                provider_id=result.provenance[-1].provider,
            )
        providers = tuple(
            dict.fromkeys(
                provenance.provider
                for provenance in result.provenance
                if provenance.outcome == "success"
            )
        ) or ((result.provenance[0].provider,) if result.provenance else ("builtin-fetch",))
        return FetchPageSource(
            title=result.title,
            final_url=str(result.final_url) if result.final_url is not None else url,
            content=result.content,
            providers=providers,
            metadata=result.content_metadata,
            partial=batch.meta.partial,
            attempted=tuple(dict.fromkeys(p.provider for p in result.provenance)),
            truncated=bool(result.content_metadata and result.content_metadata.truncated),
            egress=(
                result.content_metadata.egress
                if result.content_metadata is not None and result.content_metadata.egress
                else "direct"
            ),
        )


def _reader_error(error) -> ProviderError:
    provider_id = error.provider if error is not None else None
    code = error.code if error is not None else "provider_unavailable"
    if code == "rate_limited":
        resolved = ProviderErrorCode.RATE_LIMITED
    elif code == "provider_timeout":
        resolved = ProviderErrorCode.DEADLINE_EXCEEDED
    elif code == "policy_blocked":
        resolved = ProviderErrorCode.POLICY_BLOCKED
    elif code == "invalid_request":
        resolved = ProviderErrorCode.INVALID_REQUEST
    else:
        resolved = ProviderErrorCode.PROVIDER_UNAVAILABLE
    return ProviderError(resolved, provider_id=provider_id)


def format_fetch_page(page: FetchPage) -> str:
    """Metadata head line, body slice, and the continuation tail when cut."""

    interval = f"{page.start + 1}-{page.start + len(page.content)}" if page.content else "end"
    header = (
        f"title: {page.title or '(untitled)'} | url: {page.url} | "
        f"chars: {interval} of {page.total_chars} "
        f"| egress: {page.egress}"
    )
    if page.sources and page.sources != ("builtin-fetch",):
        header += f" | sources: {', '.join(page.sources)}"
    lines = [header, page.content]
    if page.truncated:
        lines.append("[source truncated — only the retrieved portion is available]")
    if page.next_start is not None:
        lines.append(f"[truncated — call fetch again with start={page.next_start} to continue]")
    return "\n".join(lines)


def format_fetch_error(error: ProviderError) -> str:
    """One actionable sentence for a failed fetch, naming what was tried."""

    tried = error.provider_id or "builtin-fetch"
    hint = {
        ProviderErrorCode.INVALID_REQUEST: "check the URL, start and max_chars",
        ProviderErrorCode.POLICY_BLOCKED: "choose a permitted public URL",
        ProviderErrorCode.INVALID_UPSTREAM_RESPONSE: "choose another public page with readable content",
        ProviderErrorCode.UNSUPPORTED_MEDIA_TYPE: "choose a text or HTML page",
        ProviderErrorCode.PAYLOAD_TOO_LARGE: "choose a smaller document",
    }.get(error.code, "retry later or choose another URL")
    return f"Fetch failed via {tried} ({error.code.value}). To proceed: {hint}."


__all__ = [
    "DEFAULT_CACHE_TTL_SECONDS",
    "DEFAULT_MAX_CHARS",
    "FetchPage",
    "FetchReaderService",
    "format_fetch_error",
    "format_fetch_page",
]
