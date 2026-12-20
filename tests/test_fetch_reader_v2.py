"""Deterministic tests for the cached, paginated URL reader (SPEC 2.3/4.5)."""

from __future__ import annotations

import pytest

from souwen.modules.fetch.application.reader import (
    FetchReaderService,
    format_fetch_error,
    format_fetch_page,
)
from souwen.platform.provider_spi import (
    ContentMetadata,
    ErrorDetail,
    ExecutionContext,
    FetchBatch,
    FetchMeta,
    FetchRequest,
    FetchResult,
    ProviderError,
    ProviderErrorCode,
    Provenance,
    RequestContext,
)
from souwen.providers.runtime_clients.web._extractor_chain import content_quality


def _result(
    url: str,
    content: str,
    *,
    title: str | None = "Page title",
    status: str = "success",
    error: ErrorDetail | None = None,
    provider: str = "builtin-fetch",
) -> FetchResult:
    return FetchResult(
        target=url,
        final_url=url if status == "success" else None,
        status=status,
        title=title if status == "success" else None,
        content=content if status == "success" else None,
        content_metadata=(
            ContentMetadata(
                media_type="text/markdown",
                truncated=False,
                quality=content_quality(content),
            )
            if status == "success"
            else None
        ),
        provenance=(
            Provenance(provider=provider, outcome="success" if status == "success" else "failed"),
        ),
        error=error,
    )


class _FakeModule:
    def __init__(self, result: FetchResult) -> None:
        self.result = result
        self.calls: list[str] = []

    async def fetch(self, request: FetchRequest, context, execution) -> FetchBatch:
        self.calls.append(str(request.targets[0]))
        return FetchBatch(
            items=(self.result,),
            meta=FetchMeta(partial=False),
            context=context,
        )


def _context() -> RequestContext:
    return RequestContext(request_id="reader-test")


def _execution() -> ExecutionContext:
    return ExecutionContext.with_timeout(10)


def _reader(module: _FakeModule, **kwargs) -> FetchReaderService:
    return FetchReaderService(module, **kwargs)


async def test_first_read_slices_from_zero_and_reports_continuation() -> None:
    body = "x" * 500
    module = _FakeModule(_result("https://example.com/a", body))
    reader = _reader(module)

    page = await reader.read(
        "https://example.com/a", max_chars=200, start=0, context=_context(), execution=_execution()
    )

    assert page.total_chars == 500
    assert page.content == "x" * 200
    assert page.start == 0
    assert page.next_start == 200
    assert page.title == "Page title"
    assert page.url == "https://example.com/a"
    assert page.egress == "direct"


async def test_continuation_uses_cache_without_refetch() -> None:
    module = _FakeModule(_result("https://example.com/a", "abcdefghij"))
    reader = _reader(module)

    first = await reader.read(
        "https://example.com/a", max_chars=4, start=0, context=_context(), execution=_execution()
    )
    second = await reader.read(
        "https://example.com/a", max_chars=4, start=4, context=_context(), execution=_execution()
    )
    tail = await reader.read(
        "https://example.com/a", max_chars=4, start=8, context=_context(), execution=_execution()
    )

    assert (first.content, first.next_start) == ("abcd", 4)
    assert (second.content, second.next_start) == ("efgh", 8)
    assert (tail.content, tail.next_start) == ("ij", None)
    assert module.calls == ["https://example.com/a"]


async def test_expired_entry_refetches() -> None:
    module = _FakeModule(_result("https://example.com/a", "content"))
    clock = {"now": 0.0}
    reader = FetchReaderService(module, cache_ttl_seconds=100.0, clock=lambda: clock["now"])

    await reader.read(
        "https://example.com/a", max_chars=5, start=0, context=_context(), execution=_execution()
    )
    clock["now"] = 100.0
    await reader.read(
        "https://example.com/a", max_chars=5, start=0, context=_context(), execution=_execution()
    )

    assert module.calls.count("https://example.com/a") == 2


async def test_start_beyond_end_returns_empty_tail() -> None:
    module = _FakeModule(_result("https://example.com/a", "short"))
    reader = _reader(module)

    page = await reader.read(
        "https://example.com/a", max_chars=10, start=999, context=_context(), execution=_execution()
    )

    assert page.content == ""
    assert page.start == 5  # clamped to total_chars
    assert page.next_start is None


async def test_failed_fetch_raises_typed_error_with_provider() -> None:
    failure = _result(
        "https://example.com/dead",
        "",
        status="failed",
        error=ErrorDetail(
            code="provider_timeout",
            message="Fetch provider timed out",
            retryable=True,
            request_id="reader-test",
            provider="builtin-fetch",
        ),
    )
    reader = _reader(_FakeModule(failure))

    with pytest.raises(ProviderError) as exc_info:
        await reader.read("https://example.com/dead", context=_context(), execution=_execution())

    assert exc_info.value.code is ProviderErrorCode.DEADLINE_EXCEEDED
    assert exc_info.value.provider_id == "builtin-fetch"
    assert "builtin-fetch" in format_fetch_error(exc_info.value)
    assert "To proceed:" in format_fetch_error(exc_info.value)


async def test_invalid_pagination_args_rejected_before_fetch() -> None:
    module = _FakeModule(_result("https://example.com/a", "content"))
    reader = _reader(module)

    with pytest.raises(ProviderError):
        await reader.read(
            "https://example.com/a", max_chars=0, context=_context(), execution=_execution()
        )
    with pytest.raises(ProviderError):
        await reader.read(
            "https://example.com/a", start=-1, context=_context(), execution=_execution()
        )
    assert module.calls == []


def test_format_page_header_and_tail() -> None:
    from souwen.modules.fetch.application.reader import FetchPage

    truncated = FetchPage(
        title="T",
        url="https://example.com/a",
        content="body",
        total_chars=100,
        start=0,
        next_start=4,
        egress="direct",
        sources=("builtin-fetch",),
    )
    complete = FetchPage(
        title=None,
        url="https://example.com/a",
        content="body",
        total_chars=4,
        start=0,
        next_start=None,
        egress="direct",
        sources=("builtin-fetch",),
    )

    truncated_text = format_fetch_page(truncated)
    complete_text = format_fetch_page(complete)

    assert truncated_text.splitlines()[0] == (
        "title: T | url: https://example.com/a | chars: 1-4 of 100 | egress: direct"
    )
    assert (
        truncated_text.splitlines()[-1] == "[truncated — call fetch again with start=4 to continue]"
    )
    assert "start=" not in complete_text
    assert "(untitled)" in complete_text
    from dataclasses import replace

    archived = format_fetch_page(replace(complete, sources=("wayback",)))
    assert "sources: wayback" in archived.splitlines()[0]


def test_cache_bounds_entries_fifo() -> None:
    class _MultiModule:
        def __init__(self) -> None:
            self.calls: list[str] = []

        async def fetch(self, request: FetchRequest, context, execution) -> FetchBatch:
            url = str(request.targets[0])
            self.calls.append(url)
            return FetchBatch(
                items=(_result(url, "c"),),
                meta=FetchMeta(partial=False),
                context=context,
            )

    module = _MultiModule()
    reader = FetchReaderService(module, cache_max_entries=2)
    urls = [f"https://example.com/{i}" for i in range(3)]

    async def scenario() -> None:
        for url in urls:
            await reader.read(url, context=_context(), execution=_execution())
        # 第一个 URL 已被逐出，重读会再次抓取并把 urls[1] 挤出去
        await reader.read(urls[0], context=_context(), execution=_execution())

    import asyncio

    asyncio.run(scenario())
    assert module.calls == urls + [urls[0]]
    assert set(reader._cache.keys()) == {urls[0], urls[2]}


async def test_same_url_concurrent_read_uses_one_snapshot_and_reports_upstream_limit():
    import asyncio

    url = "https://example.com/long"

    class Module:
        calls = 0

        async def fetch(self, request, context, execution):
            self.calls += 1
            assert request.content.max_code_points >= 250000
            await asyncio.sleep(0)
            item = _result(url, "a" * 250000)
            item = item.model_copy(
                update={
                    "content_metadata": item.content_metadata.model_copy(update={"truncated": True})
                }
            )
            return FetchBatch(items=(item,), meta=FetchMeta(), context=context)

    module = Module()
    reader = FetchReaderService(module)

    def read(start):
        return reader.read(url, start=start, context=_context(), execution=_execution())

    a, b = await asyncio.gather(read(0), read(100))
    assert module.calls == 1
    assert a.total_chars == b.total_chars == 250000
    assert a.next_start == 20000
    assert b.truncated
    tail = await read(240000)
    assert tail.content == "a" * 10000 and tail.next_start is None
    assert "source truncated" in format_fetch_page(tail)
    assert "250001-250000" not in format_fetch_page(await read(250000))


@pytest.mark.parametrize(
    ("title", "notice"),
    [
        ("Sign in to continue", "x" * 600),
        (None, "## 环境异常\n\n当前环境异常，完成验证后即可继续访问。\n\n去验证"),
        ("微信公众平台", "当前环境异常，完成验证后即可继续访问。 去验证"),
        ("Skip to", "#### To continue, please click the “Continue shopping” button below."),
        ("Profile", "Show more posts from example"),
        (
            "JavaScript is not available.",
            "# JavaScript is not available.\n\n"
            "We’ve detected that JavaScript is disabled in this browser. Please enable it.",
        ),
    ],
)
async def test_interstitial_is_not_cached_or_returned(title, notice):
    url = "https://example.com/article"
    module = _FakeModule(_result(url, notice, title=title))
    reader = _reader(module)
    with pytest.raises(ProviderError):
        await reader.read(url, context=_context(), execution=_execution())
    module.result = _result(url, "正文" * 300)
    page = await reader.read(url, context=_context(), execution=_execution())
    assert page.content == "正文" * 300
    assert len(module.calls) == 2


@pytest.mark.parametrize(
    "title",
    [
        "403 Forbidden - HTTP | MDN",
        "404 Not Found: meaning and examples",
        "CAPTCHA - Wikipedia",
        "Access denied when connecting to a database",
        "环境异常时，如何定位网络问题",
        "JavaScript is not available.",
        "Show more posts from example",
    ],
)
async def test_technical_headings_are_not_block_pages(title):
    url = "https://example.org/docs"
    body = f"# {title}\n\n" + "The following examples explain the response. " * 20
    module = _FakeModule(_result(url, body, title=title))
    page = await _reader(module).read(url, context=_context(), execution=_execution())
    assert page.content == body


async def test_article_quoting_a_verification_prompt_remains_readable():
    url = "https://example.org/help"
    body = "环境异常\n\n遇到「当前环境异常，完成验证后即可继续访问」的提示时，请先检查网络。"
    module = _FakeModule(_result(url, body, title="环境异常"))
    page = await _reader(module).read(url, context=_context(), execution=_execution())
    assert page.content == body


async def test_profile_with_posts_and_a_load_more_button_remains_readable():
    url = "https://example.org/profile"
    body = "Show more posts from example\n\nOur next event starts on Friday."
    module = _FakeModule(_result(url, body))
    page = await _reader(module).read(url, context=_context(), execution=_execution())
    assert page.content == body


@pytest.mark.parametrize("title", ["403 Forbidden", "404 Not Found", "CAPTCHA"])
async def test_article_with_only_the_technical_term_as_title(title):
    url = "https://example.org/reference"
    body = (
        f"# {title}\n\n"
        f"The term **{title}** is often used in the documentation for web applications. "
        "This guide explains how it applies to clients and servers.\n\n"
        "The next section compares several examples and describes the response that a client "
        "can expect when it repeats a request."
    )
    module = _FakeModule(_result(url, body, title=title))
    page = await _reader(module).read(url, context=_context(), execution=_execution())
    assert page.content == body


@pytest.mark.parametrize(
    ("title", "notice"),
    [
        ("Access Denied", "Access to this resource is restricted."),
        ("Access Denied - example", "You don't have permission to access this resource."),
        ("403 Forbidden - nginx", "nginx/1.24"),
        ("404 Not Found - example", "The requested URL was not found."),
        ("CAPTCHA verification", "Please complete the CAPTCHA to continue."),
        ("Wait", "Verify that you are a human"),
        ("Skip to", 'To continue, please click the "Continue shopping" button below.'),
        (
            "JavaScript is not available.",
            "We've detected that JavaScript is disabled in this browser.",
        ),
    ],
)
def test_real_challenge_indicators_survive_long_page_padding(title, notice):
    from souwen.common_runtime.content import is_interstitial

    assert is_interstitial(notice + "\n" + "Footer links " * 100, title)
