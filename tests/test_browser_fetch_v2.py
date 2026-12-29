"""Deterministic tests for the in-process browser acquisition (SPEC 5/10)."""

from __future__ import annotations

import asyncio

import pytest

from souwen.common_runtime.provider_support import browser_fetch
from souwen.common_runtime.provider_support.browser_fetch import BrowserAcquisitionError


class _FakeResponse:
    status = 200

    async def all_headers(self):
        return {"content-type": "text/html; charset=utf-8"}


class _FakePage:
    def __init__(self, html: str, *, final_url: str | None = None) -> None:
        self._html = html
        self.url = final_url or "https://example.com/page"
        self.routed: list[str] = []

    async def route(self, pattern, handler):
        self._handler = handler

    async def goto(self, url, **kwargs):
        self.goto_url = url
        return _FakeResponse()

    async def content(self):
        return self._html

    async def title(self):
        return "Example"

    def locator(self, selector):
        return self

    async def count(self):
        return 0

    async def inner_text(self):
        return self._html


class _FakeRoute:
    def __init__(self, url: str) -> None:
        self.url = url

    async def continue_(self):
        pass

    async def abort(self, reason):
        pass


def _patch_page(monkeypatch, page: _FakePage, *, resolver=None):
    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def fake_validated(url, *, timeout_seconds, proxy):
        yield page, _FakeResponse()

    async def fake_resolver(url):
        if resolver is None:
            from souwen.common_runtime.security import ResolvedFetchTarget

            return (
                ResolvedFetchTarget(
                    original_url=url,
                    connect_url=url,
                    host_header="example.com",
                    sni_hostname=None,
                ),
                None,
            )
        return resolver(url)

    monkeypatch.setattr(browser_fetch, "_validated_page", fake_validated)
    monkeypatch.setattr(browser_fetch, "resolve_fetch_target_async", fake_resolver)


def test_fetch_page_html_returns_wrapped_outcome(monkeypatch) -> None:
    page = _FakePage("<html><body>results</body></html>")
    _patch_page(monkeypatch, page)

    outcome = asyncio.run(browser_fetch.fetch_page_html("https://example.com/page"))

    assert outcome.final_url == "https://example.com/page"
    assert "results" in outcome.content
    assert outcome.media_type == "text/html"


def test_fetch_page_content_extracts_text_and_metadata(monkeypatch) -> None:
    page = _FakePage("readable body text " * 20)
    _patch_page(monkeypatch, page)

    outcome = asyncio.run(
        browser_fetch.fetch_page_content("https://example.com/page", max_code_points=100)
    )

    assert outcome.truncated is True
    assert len(outcome.content) == 100
    assert outcome.media_type == "text/html"
    assert outcome.charset == "utf-8"


@pytest.mark.parametrize("suffix, expected", [("", None), ("; charset=UTF-8", "utf-8")])
async def test_browser_charset_ignores_quoted_filename(monkeypatch, suffix, expected):
    from unittest.mock import AsyncMock

    _patch_page(monkeypatch, _FakePage("readable body text " * 20))
    headers = {"content-type": 'text/html; name="notes; charset=gbk"' + suffix}
    monkeypatch.setattr(_FakeResponse, "all_headers", AsyncMock(return_value=headers))
    result = await browser_fetch.fetch_page_content("https://example.com/page")
    assert result.charset == expected


@pytest.mark.parametrize("status", [200, 206])
async def test_browser_fallback_rejects_partial_content_before_reading(monkeypatch, status):
    from unittest.mock import AsyncMock

    page = _FakePage("partial body " * 60)
    _patch_page(monkeypatch, page)
    monkeypatch.setattr(_FakeResponse, "status", status)
    headers = {"content-range": "bytes 100-355/2048"} if status == 200 else {}
    monkeypatch.setattr(_FakeResponse, "all_headers", AsyncMock(return_value=headers))
    extract = AsyncMock()
    monkeypatch.setattr(browser_fetch, "_rendered_text", extract)
    with pytest.raises(BrowserAcquisitionError, match="invalid_upstream_response"):
        await browser_fetch.fetch_page_content("https://example.com/page")
    extract.assert_not_awaited()


def test_blocked_initial_url_raises_policy(monkeypatch) -> None:
    async def blocking_resolver(url):
        return None, "private address"

    monkeypatch.setattr(browser_fetch, "resolve_fetch_target_async", blocking_resolver)

    with pytest.raises(BrowserAcquisitionError) as exc:
        asyncio.run(browser_fetch.fetch_page_html("http://127.0.0.1:8080/x"))
    assert exc.value.code == "policy_blocked"


@pytest.mark.parametrize(
    ("status", "code"),
    [(401, "policy_blocked"), (403, "policy_blocked"), (404, "invalid_upstream_response")],
)
async def test_browser_target_status_is_not_a_transient_failure(
    monkeypatch, mock_public_dns, status, code
):
    from unittest.mock import AsyncMock, MagicMock
    from souwen.common_runtime.provider_support import browser_pinning_proxy
    from souwen.platform.provider_spi import (
        ExecutionContext,
        FetchTargetRequest,
        ProviderError,
        RequestContext,
    )
    from souwen.providers.runtime_clients.browser_executor import InProcessBrowserFetchExecutor

    proxy = MagicMock(start=AsyncMock(), close=AsyncMock())
    pool = MagicMock()
    pool.page.return_value.__aenter__.return_value = _FakePage("not a document")
    monkeypatch.setattr(browser_pinning_proxy, "PinnedLoopbackProxy", lambda **kwargs: proxy)
    monkeypatch.setattr(browser_fetch, "_shared_pool", lambda: pool)
    monkeypatch.setattr(_FakeResponse, "status", status)
    executor = InProcessBrowserFetchExecutor(proxy_provider=lambda: None)
    with pytest.raises(ProviderError) as caught:
        await executor.fetch(
            FetchTargetRequest(target="https://example.com/page"),
            RequestContext(request_id="status"),
            ExecutionContext.with_timeout(5),
        )
    assert caught.value.code.value == code
    assert not caught.value.retryable and caught.value.provider_id == "builtin-fetch"
    proxy.close.assert_awaited_once()


def test_empty_content_maps_to_error(monkeypatch) -> None:
    page = _FakePage("")
    _patch_page(monkeypatch, page)

    with pytest.raises(BrowserAcquisitionError) as exc:
        asyncio.run(browser_fetch.fetch_page_html("https://example.com/empty"))
    assert exc.value.code == "empty_content"


def test_executor_maps_policy_and_returns_fetch_result(monkeypatch) -> None:
    from souwen.platform.provider_spi import (
        ExecutionContext,
        FetchTargetRequest,
        ProviderError,
        ProviderErrorCode,
        RequestContext,
    )
    from souwen.server.browser_executor import InProcessBrowserFetchExecutor

    page = _FakePage("real content " * 50)
    _patch_page(monkeypatch, page)

    executor = InProcessBrowserFetchExecutor(proxy_provider=lambda: None)
    request = FetchTargetRequest(target="https://example.com/page")
    result = asyncio.run(
        executor.fetch(request, RequestContext(request_id="t"), ExecutionContext.with_timeout(5))
    )
    assert result.status == "success"
    assert result.content_metadata.quality == "high"

    # robots 关闭浏览器路径：INVALID_REQUEST
    request_robots = FetchTargetRequest.model_validate(
        {"target": "https://example.com/page", "policy": {"respect_robots": True}}
    )
    with pytest.raises(ProviderError) as exc2:
        asyncio.run(
            executor.fetch(
                request_robots,
                RequestContext(request_id="t"),
                ExecutionContext.with_timeout(5),
            )
        )
    assert exc2.value.code is ProviderErrorCode.INVALID_REQUEST


@pytest.mark.parametrize("bound", [b"\x01" + bytes(4), b"\x04" + bytes(16), b"\x03\x03abc"])
async def test_proxy_consumes_complete_socks_reply(bound):
    from unittest.mock import AsyncMock, Mock
    from souwen.common_runtime.provider_support.browser_pinning_proxy import _connect_via_socks5

    stream = asyncio.StreamReader()
    stream.feed_data(b"\x05\x00\x05\x00\x00" + bound + b"\x00\x50body")
    stream.feed_eof()
    writer = Mock(drain=AsyncMock())
    await _connect_via_socks5(stream, writer, "192.0.2.1", 443)
    assert await stream.read() == b"body"
    assert writer.write.call_args.args[0] == b"\x05\x01\x00\x01\xc0\x00\x02\x01\x01\xbb"


async def test_proxy_drains_both_directions_on_cancel():
    from unittest.mock import AsyncMock, Mock
    from souwen.common_runtime.provider_support.browser_pinning_proxy import PinnedLoopbackProxy

    proxy = PinnedLoopbackProxy(target_url="https://example.org/")
    reading = set()
    ready = asyncio.Event()

    class Reader:
        async def read(self, _size):
            reading.add(self)
            if len(reading) == 2:
                ready.set()
            try:
                await asyncio.Event().wait()
            finally:
                reading.remove(self)

    writer = Mock(wait_closed=AsyncMock())
    task = asyncio.create_task(proxy._tunnel(Reader(), Mock(), Reader(), writer))
    await asyncio.wait_for(ready.wait(), 1.0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not reading
    writer.close.assert_called_once()


async def test_canvas_controls_keep_shortcuts_with_their_names_only_on_graphical_pages():
    from unittest.mock import AsyncMock, Mock

    canvas = Mock(count=AsyncMock(return_value=1))
    controls = Mock(
        evaluate_all=AsyncMock(
            return_value=[["Draw", "P"], ["Hand", ""], ["Draw", "P"], ["Open", ""]]
        )
    )
    page = Mock()
    page.locator.side_effect = lambda selector: (
        canvas if selector.startswith("canvas") else controls
    )
    assert await browser_fetch._application_text(page, "Open\nP") == "Open\nDraw (P)\nHand"
    canvas.count.return_value = 0
    assert await browser_fetch._application_text(page, "Open\nP") == "Open\nP"
    controls.evaluate_all.assert_awaited_once()
