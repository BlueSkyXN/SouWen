"""In-process browser acquisition over the shared Playwright pool (SPEC 5.6).

The Browser Worker subprocess, its HMAC loopback protocol, and the worker
client are gone; the acquisition logic they contained runs here instead:
every browser request is resolved through the SSRF validator before it may
proceed (route enforcement), the final URL is re-validated after navigation,
and pages are bounded by the caller's timeout. Two entry points serve both
sides of the product: ``fetch_page_content`` extracts readable text for the
fetch ladder, ``fetch_page_html`` returns raw HTML for search parsers.
"""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any, AsyncIterator
from urllib.parse import urlsplit

from souwen.common_runtime.content import is_full_response
from souwen.common_runtime.security import resolve_fetch_target_async

logger = logging.getLogger("souwen.common_runtime.provider_support.browser_fetch")

_MAX_CODE_POINTS = 1_000_000


@dataclass(frozen=True, slots=True)
class BrowserPageOutcome:
    final_url: str
    title: str | None
    content: str
    media_type: str
    charset: str | None
    truncated: bool


class BrowserAcquisitionError(Exception):
    """Typed browser-level failure with a safe code."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


# 每个请求各建 pool 会各自启动一个 Chromium；浏览器进程按 key 共享，
# 每请求的 SSRF 约束由 context 级 pinned 代理承担，与浏览器进程无关。
_shared_pools: dict[str, Any] = {}
_client_pools: ContextVar[dict[str, Any] | None] = ContextVar("souwen_client_pools", default=None)


@contextmanager
def browser_pool_scope(pools: dict[str, Any]):
    """SDK 实例仅关闭自己启动的浏览器，子任务自动继承当前实例的池。"""
    token = _client_pools.set(pools)
    try:
        yield
    finally:
        _client_pools.reset(token)


def _shared_pool() -> Any:
    from souwen.common_runtime.provider_support.browser_pool import PlaywrightBrowserPool

    pools = _client_pools.get()
    if pools is None:
        pools = _shared_pools
    pool = pools.get("default")
    if pool is None:
        pool = PlaywrightBrowserPool()
        pools["default"] = pool
    return pool


def chromium_available() -> bool:
    """Playwright 包与 Chromium 浏览器目录都存在才可用（不依赖私有 API）。"""

    import os
    from pathlib import Path

    import sys
    from importlib.util import find_spec

    if find_spec("playwright") is None:
        return False

    cache = Path.home() / ("Library/Caches" if sys.platform == "darwin" else ".cache")
    browsers_root = os.environ.get("PLAYWRIGHT_BROWSERS_PATH") or str(cache / "ms-playwright")
    base = Path(browsers_root)
    if not base.is_dir():
        return False
    try:
        return any(entry.name.startswith("chromium") for entry in base.iterdir() if entry.is_dir())
    except OSError:
        return False


async def close_shared_pools(owned: dict[str, Any] | None = None) -> None:
    """Close the specified client's pools, or the shared pools at process shutdown."""

    registry = _shared_pools if owned is None else owned
    pools = list(registry.values())
    registry.clear()
    for pool in pools:
        try:
            await pool.close()
        except Exception:
            pass


@asynccontextmanager
async def _validated_page(
    url: str, *, timeout_seconds: float, proxy: str | None
) -> AsyncIterator[Any]:
    resolved, _reason = await resolve_fetch_target_async(url)
    if resolved is None:
        raise BrowserAcquisitionError("policy_blocked")

    from souwen.common_runtime.provider_support.browser_pinning_proxy import PinnedLoopbackProxy

    # 连接级 SSRF 约束（SPEC 10）：浏览器所有流量走本请求的回环代理，
    # 代理对每个 origin 重新校验并以校验后的 IP 直连，杜绝 DNS 重绑定。
    # 外层 proxy 参数是 browser 级的上游代理（WARP/用户代理）：回环代理把
    # 已校验的 IP 经上游连出，pinning 与代理同时成立（SPEC 5.1）。
    pinned = PinnedLoopbackProxy(
        target_url=url,
        resolver=resolve_fetch_target_async,
        upstream_proxy=proxy,
    )
    await pinned.start()
    try:
        pool = _shared_pool()
        policy_blocked = False

        async def enforce_policy(route, browser_request) -> None:
            nonlocal policy_blocked
            request_url = str(browser_request.url)
            parsed = urlsplit(request_url)
            if parsed.scheme in {"data", "blob", "about"}:
                await route.continue_()
                return
            current, _current_reason = await resolve_fetch_target_async(request_url)
            if current is None:
                policy_blocked = True
                await route.abort("blockedbyclient")
                return
            pinned.allow_url(request_url)
            await route.continue_()

        async with pool.page(
            accept_downloads=False,
            service_workers="block",
            proxy=pinned.url,
        ) as page:
            try:
                await page.route("**/*", enforce_policy)
                response = await page.goto(
                    url, wait_until="domcontentloaded", timeout=max(1, int(timeout_seconds * 1000))
                )
            except Exception as exc:
                if policy_blocked:
                    raise BrowserAcquisitionError("policy_blocked") from None
                raise BrowserAcquisitionError("browser_unavailable") from exc
            if policy_blocked:
                raise BrowserAcquisitionError("policy_blocked")
            if response is not None and response.status in (401, 403):
                raise BrowserAcquisitionError("policy_blocked")
            if response is not None and response.status == 404:
                raise BrowserAcquisitionError("invalid_upstream_response")
            if response is None or int(response.status) >= 400:
                raise BrowserAcquisitionError("bad_status")
            final_url = str(page.url)
            final_target, _final_reason = await resolve_fetch_target_async(final_url)
            if final_target is None:
                raise BrowserAcquisitionError("policy_blocked")
            yield page, response
            if policy_blocked:
                raise BrowserAcquisitionError("policy_blocked")
            if str(page.url) != final_url:
                current, _reason = await resolve_fetch_target_async(str(page.url))
                if current is None:
                    raise BrowserAcquisitionError("policy_blocked")
    finally:
        await pinned.close()


async def _application_text(page, text: str) -> str:
    """图形应用常把工具名放在可访问标签中，innerText 只留下单个快捷键。"""
    if not await page.locator("canvas:visible, [role=application]:visible").count():
        return text
    controls = page.locator(
        "button[aria-label]:visible, [role=button][aria-label]:visible, "
        "a[aria-label]:visible, img[alt]:visible"
    )
    labels = await controls.evaluate_all(
        """nodes => nodes.filter(n => !n.closest('nav, [aria-hidden=true], [hidden]'))
          .map(n => [(n.getAttribute('aria-label') || n.getAttribute('alt') || '').trim(),
                     (n.innerText || '').trim()])
          .filter(([name, key]) => name && name.length <= 160 && key.length <= 1)
          .slice(0, 80)"""
    )
    lines = text.splitlines()
    seen = {line.strip().casefold() for line in lines}
    for label, key in labels:
        if label.casefold() in seen:
            continue
        seen.add(label.casefold())
        if key and lines.count(key) == 1:
            lines[lines.index(key)] = f"{label} ({key})"
        else:
            lines.append(label)
    return "\n".join(lines)


async def _rendered_text(page, timeout_seconds: float) -> str:
    """短页先等两秒，内容仍在变化时最多等四秒。"""
    loop = asyncio.get_running_loop()
    start = loop.time()
    deadline = start + min(2.0, timeout_seconds / 3)
    body = page.locator("body")
    text = (await body.inner_text()).strip()
    stable = 0
    while loop.time() < deadline and (len(text) < 500 or stable < 1):
        await asyncio.sleep(min(0.25, max(0, deadline - loop.time())))
        current = (await body.inner_text()).strip()
        stable = stable + 1 if current == text else 0
        if current and current != text:
            text = current
            deadline = min(start + min(4.0, timeout_seconds / 3), loop.time() + 2.0)
    # 优先使用页面标注的正文区域，避免导航和页脚挤占正文。
    main = page.locator("main:visible, [role=main]:visible, article:visible")
    if await main.count():
        try:
            candidate = (await main.first.inner_text(timeout=750)).strip()
        except Exception:
            # 组件可能在两次读取之间重新挂载，仍保留已取得的可见文本。
            candidate = ""
        if len(candidate) >= 500:
            return candidate
    return await _application_text(page, text) if text else text


async def fetch_page_content(
    url: str,
    *,
    max_code_points: int = 200_000,
    timeout_seconds: float = 30.0,
    proxy: str | None = None,
) -> BrowserPageOutcome:
    """Load the page and return its readable text (fetch ladder executor)."""

    try:
        async with _validated_page(url, timeout_seconds=timeout_seconds, proxy=proxy) as (
            page,
            response,
        ):
            headers = await response.all_headers()
            if not is_full_response(response.status, headers):
                raise BrowserAcquisitionError("invalid_upstream_response")
            content = await _rendered_text(page, timeout_seconds)
            if not content:
                raise BrowserAcquisitionError("empty_content")
            truncated = len(content) > max_code_points
            normalized = content[:max_code_points]
            raw_content_type = headers.get("content-type", "text/html")
            media_type, _, parameters = raw_content_type.partition(";")
            charset = None
            for parameter in parameters.split(";"):
                key, separator, value = parameter.strip().partition("=")
                if separator and key.lower() == "charset":
                    charset = value.strip().strip('"') or None
                    break
            return BrowserPageOutcome(
                final_url=str(page.url),
                title=(await page.title()).strip() or None,
                content=normalized,
                media_type=media_type.strip().lower() or "text/html",
                charset=charset,
                truncated=truncated,
            )
    except asyncio.TimeoutError:
        raise BrowserAcquisitionError("browser_timeout") from None


async def fetch_page_html(
    url: str,
    *,
    timeout_seconds: float = 30.0,
    proxy: str | None = None,
) -> BrowserPageOutcome:
    """Load the page and return its raw HTML (search parsers, SPEC 5.4)."""

    try:
        async with _validated_page(url, timeout_seconds=timeout_seconds, proxy=proxy) as (
            page,
            _response,
        ):
            content = await page.content()
            if not content.strip():
                raise BrowserAcquisitionError("empty_content")
            truncated = len(content) > _MAX_CODE_POINTS
            return BrowserPageOutcome(
                final_url=str(page.url),
                title=(await page.title()).strip() or None,
                content=content[:_MAX_CODE_POINTS],
                media_type="text/html",
                charset=None,
                truncated=truncated,
            )
    except asyncio.TimeoutError:
        raise BrowserAcquisitionError("browser_timeout") from None
