"""爬虫基类：curl_cffi/httpx 双引擎、礼貌延迟、自适应退避、出口阶梯。

子类只实现解析；传输、重试、代理与 SSRF IP-pin 都在这里。
集成 egress 阶梯（SPEC 5）与解析请求的 IP-pin 路径（SPEC 10）。
"""

from __future__ import annotations

import asyncio
import logging
import random
import time
import zlib
from typing import Any
from urllib.parse import urljoin, urlparse, urlsplit

import httpx

from souwen import __version__
from souwen.common_runtime.security import (
    ResolvedFetchTarget,
    resolve_fetch_target as resolve_fetch_target,
    resolve_fetch_target_async,
)
from souwen.config import get_config
from souwen.common_runtime.channel_overrides import (
    reviewed_source_max_retries,
    reviewed_source_proxy,
    reviewed_source_timeout_seconds,
    source_channel_overrides_enabled,
)
from souwen.common_runtime.provider_support.exceptions import RateLimitError, SourceUnavailableError
from souwen.common_runtime.provider_support.fingerprint import get_random_fingerprint
from souwen.common_runtime.transport import HttpTransport

logger = logging.getLogger("souwen.common_runtime.provider_support.scraper")
_REDIRECT_CODES = frozenset({301, 302, 303, 307, 308})
# 单次 _fetch 内最多向上爬两级；跨请求的持续升级交给按主机记忆。
_EGRESS_MAX_CLIMBS = 2
# 非顶层级别的单次尝试限时：保证失败快速暴露、阶梯来得及升级
_EGRESS_PROBE_TIMEOUT_SECONDS = 4.0

# 维基媒体旗下站点的机器人政策要求自动化 UA 可识别且带联系方式。
_WIKIMEDIA_HOST_SUFFIXES = (
    ".wikipedia.org",
    ".wikimedia.org",
    ".wikisource.org",
    ".wiktionary.org",
    ".wikibooks.org",
    ".wikiquote.org",
    ".wikiversity.org",
    ".wikidata.org",
    ".mediawiki.org",
)
_BOT_USER_AGENT = (
    f"SouWen/{__version__} (free search & fetch for agents; https://github.com/BlueSkyXN/SouWen)"
)


def _respect_retry_after(response: Any) -> None:
    """把明确的等待时间交给编排层，避免在重试等待期间耗尽单源预算。"""
    value = response.headers.get("Retry-After")
    delay = HttpTransport._parse_retry_after(value) if value else None
    if delay is not None and delay > 0:
        raise RateLimitError("目标暂时限制请求", retry_after=delay)


def _wants_bot_user_agent(url: str) -> bool:
    try:
        host = httpx.URL(url).host
    except Exception:
        return False
    if host is None:
        return False
    host = host.lower()
    return any(
        host == suffix.lstrip(".") or host.endswith(suffix) for suffix in _WIKIMEDIA_HOST_SUFFIXES
    )


def _decoded_response_headers(headers: httpx.Headers, content_length: int) -> httpx.Headers:
    normalized = httpx.Headers(headers)
    for name in ("content-encoding", "content-length"):
        if name in normalized:
            del normalized[name]
    normalized["Content-Length"] = str(content_length)
    return normalized


def _response_too_large(response: httpx.Response, max_response_bytes: int) -> httpx.Response:
    extensions = dict(response.extensions)
    extensions.update(
        {
            "souwen_response_too_large": True,
            "souwen_response_size_lower_bound": max_response_bytes + 1,
        }
    )
    return httpx.Response(
        response.status_code,
        headers=_decoded_response_headers(response.headers, 0),
        content=b"",
        request=response.request,
        extensions=extensions,
    )


def _is_zlib_wrapped_deflate(prefix: bytes) -> bool:
    """Choose the RFC zlib wrapper deterministically from its two-byte header."""

    if len(prefix) < 2:
        return False
    compression_method, flags = prefix[0], prefix[1]
    return (
        compression_method & 0x0F == 8
        and compression_method >> 4 <= 7
        and (compression_method << 8 | flags) % 31 == 0
    )


async def _read_bounded_httpx_response(
    response: httpx.Response,
    max_response_bytes: int,
) -> httpx.Response:
    """Read at most ``max + 1`` decoded bytes from one streamed HTTPX response."""

    if max_response_bytes < 1:
        raise ValueError("max_response_bytes must be positive")
    encoding_header = response.headers.get("content-encoding", "").strip().lower()
    encodings = tuple(part.strip() for part in encoding_header.split(",") if part.strip())
    if len(encodings) > 1 or (encodings and encodings[0] not in {"identity", "gzip", "deflate"}):
        raise httpx.DecodingError(f"unsupported content encoding: {encoding_header}")
    encoding = encodings[0] if encodings else "identity"
    body = bytearray()

    if encoding == "identity":
        async for raw_chunk in response.aiter_raw():
            remaining = max_response_bytes + 1 - len(body)
            body.extend(raw_chunk[:remaining])
            if len(body) > max_response_bytes:
                return _response_too_large(response, max_response_bytes)
        return httpx.Response(
            response.status_code,
            headers=_decoded_response_headers(response.headers, len(body)),
            content=bytes(body),
            request=response.request,
            extensions=dict(response.extensions),
        )

    decoder: Any | None = None
    deflate_prefix = bytearray()
    deflate_raw: bool | None = None
    completed_stream = False
    async for raw_chunk in response.aiter_raw():
        if not raw_chunk:
            continue
        if encoding == "deflate" and completed_stream:
            raise httpx.DecodingError("trailing data after deflate stream")
        if encoding == "deflate" and deflate_raw is None:
            deflate_prefix.extend(raw_chunk)
            if len(deflate_prefix) < 2:
                continue
            pending = bytes(deflate_prefix)
            deflate_prefix.clear()
            deflate_raw = not _is_zlib_wrapped_deflate(pending[:2])
        else:
            pending = raw_chunk
        while pending:
            if decoder is None:
                decoder = zlib.decompressobj(
                    -zlib.MAX_WBITS
                    if deflate_raw is True
                    else zlib.MAX_WBITS | 16
                    if encoding == "gzip"
                    else zlib.MAX_WBITS
                )
            remaining = max_response_bytes + 1 - len(body)
            input_chunk = pending
            try:
                decoded = decoder.decompress(input_chunk, remaining)
            except zlib.error as exc:
                raise httpx.DecodingError(str(exc)) from exc
            body.extend(decoded)
            if len(body) > max_response_bytes:
                return _response_too_large(response, max_response_bytes)

            pending = decoder.unconsumed_tail
            if decoder.eof:
                try:
                    body.extend(decoder.flush(max_response_bytes + 1 - len(body)))
                except zlib.error as exc:
                    raise httpx.DecodingError(str(exc)) from exc
                if len(body) > max_response_bytes:
                    return _response_too_large(response, max_response_bytes)
                pending = decoder.unused_data or pending
                completed_stream = True
                decoder = None
                if encoding == "deflate" and pending:
                    raise httpx.DecodingError("trailing data after deflate stream")
            elif pending == input_chunk and not decoded:
                raise httpx.DecodingError("content decoder made no progress")

    if deflate_prefix or decoder is not None or not completed_stream:
        raise httpx.DecodingError(f"incomplete {encoding} stream")
    return httpx.Response(
        response.status_code,
        headers=_decoded_response_headers(response.headers, len(body)),
        content=bytes(body),
        request=response.request,
        extensions=dict(response.extensions),
    )


# 尝试导入 curl_cffi（TLS 指纹模拟）— 可选依赖，缺失时自动回退 httpx
_HAS_CURL_CFFI = False
try:
    from curl_cffi.requests import AsyncSession as CurlAsyncSession

    _HAS_CURL_CFFI = True
    logger.debug("curl_cffi 可用，启用 TLS 指纹模拟")
except ImportError:
    logger.info(
        "curl_cffi 未安装，TLS 指纹模拟已禁用，将使用 httpx 回退"
        '（如需启用，请在源码目录安装 `pip install -e ".[tls]"` 或 `pip install -e ".[scraper]"`）'
    )


class BaseScraper:
    """所有爬虫的基类 — 强制礼貌爬取 + TLS 指纹模拟 + 自适应限速

    功能特性：
    - 优先使用 curl_cffi（Chrome TLS 指纹），回退到 httpx
    - 所有请求自带完整浏览器指纹头（Sec-CH-UA 系列）
    - 礼貌延迟：请求间随机间隔 + 被限流时指数退避
    - 自动重试：指数退避，重试间隔从 2s 增长到 120s
    - 支持代理和频道自定义请求头

    Args:
        min_delay: 请求最小间隔（秒），默认 2.0
        max_delay: 请求最大间隔（秒），默认 5.0
        max_retries: 最大重试次数，默认 3
        use_curl_cffi: 是否使用 curl_cffi（None 自动检测）

    Attributes:
        _backoff_multiplier: 自适应退避系数，被 429 时翻倍（上限 16x），成功时逐步回落 * 0.8
        _fingerprint: 浏览器指纹（User-Agent、Sec-CH-UA 系列头）
        _use_curl_cffi: 是否使用 curl_cffi
        _curl_session: curl_cffi AsyncSession（若启用）
        _httpx_client: httpx AsyncClient（若使用 httpx）

    HTTP 后端选择优先级：
        1. 显式参数 use_curl_cffi
        2. 频道配置 sources.<name>.http_backend
        3. 旧版全局配置 http_backend.<name>
        4. 全局默认 default_http_backend
        5. 自动检测（curl_cffi 可用则用，否则 httpx）
    """

    def __init__(
        self,
        min_delay: float = 2.0,
        max_delay: float = 5.0,
        max_retries: int = 3,
        use_curl_cffi: bool | None = None,
        follow_redirects: bool = True,
    ):
        self.min_delay = min_delay
        self.max_delay = max_delay
        self._backoff_multiplier = 1.0  # 自适应退避系数，被 429 时翻倍，成功时逐步回落
        self._last_response_at: float | None = None
        self._fingerprint = get_random_fingerprint()
        config = get_config()
        source_name = getattr(self, "ENGINE_NAME", None)
        channel_overrides = source_channel_overrides_enabled()
        reviewed_timeout = reviewed_source_timeout_seconds()
        reviewed_retries = reviewed_source_max_retries()
        request_timeout = (
            config.timeout if channel_overrides or reviewed_timeout is None else reviewed_timeout
        )
        self.max_retries = (
            max_retries if channel_overrides or reviewed_retries is None else reviewed_retries
        )

        # 解析 HTTP 后端：显式参数 > 频道配置 > 旧版配置 > 自动检测
        if use_curl_cffi is None:
            if source_name and channel_overrides:
                backend = config.resolve_backend(source_name)
                if backend == "curl_cffi":
                    if not _HAS_CURL_CFFI:
                        logger.warning(
                            "配置要求 %s 使用 curl_cffi 但未安装，回退到 httpx", source_name
                        )
                    use_curl_cffi = _HAS_CURL_CFFI
                elif backend == "httpx":
                    use_curl_cffi = False
                else:  # auto
                    use_curl_cffi = _HAS_CURL_CFFI
            else:
                use_curl_cffi = _HAS_CURL_CFFI

        # 解析代理：频道配置 > 全局代理
        if not channel_overrides:
            proxy = reviewed_source_proxy()
        elif source_name:
            proxy = config.resolve_proxy(source_name)
        else:
            proxy = config.get_proxy()

        # 解析 base_url：频道配置覆盖 > 类属性 BASE_URL
        _class_base = getattr(self, "BASE_URL", "")
        self._resolved_base_url: str = (
            config.resolve_base_url(source_name, default=_class_base)
            if source_name and channel_overrides
            else _class_base
        )

        # 频道自定义请求头（将在 _fetch 中合并）
        self._channel_headers: dict[str, str] = (
            config.resolve_headers(source_name) if source_name and channel_overrides else {}
        )

        self._use_curl_cffi = use_curl_cffi
        self._follow_redirects = follow_redirects
        self._proxy = proxy
        self._request_timeout = request_timeout
        self._curl_session: Any = None
        self._httpx_client: httpx.AsyncClient | None = None
        self._safe_httpx_clients: dict[
            tuple[tuple[str, str, str | None], str | None], httpx.AsyncClient
        ] = {}
        self._safe_httpx_client_proxies: dict[
            tuple[tuple[str, str, str | None], str | None], str | None
        ] = {}

        # egress 阶梯：按源的 min/max 级别与按主机记忆选级（SPEC 5）。
        from souwen.common_runtime.egress import egress_bounds_for, get_egress_planner

        self._egress_source_id = source_name
        self._egress_bounds = egress_bounds_for(source_name or "")
        self._egress_planner = get_egress_planner(proxy_provider=lambda: proxy)
        self._egress_enabled = True
        self._retry_at = 0.0
        self._level_httpx_direct: httpx.AsyncClient | None = None
        self._level_curl_no_proxy: Any = None
        self._level_curl_proxy: Any = None

        if self._use_curl_cffi and _HAS_CURL_CFFI:
            logger.info("使用 curl_cffi (impersonate=%s)", self._fingerprint.impersonate)
            self._curl_session = CurlAsyncSession(
                impersonate=self._fingerprint.impersonate,
                proxy=proxy,
                trust_env=False,
                timeout=request_timeout,
            )
        else:
            self._httpx_client = httpx.AsyncClient(
                timeout=httpx.Timeout(request_timeout),
                proxy=proxy,
                trust_env=False,
                follow_redirects=follow_redirects,
            )

    async def __aenter__(self) -> "BaseScraper":
        return self

    async def __aexit__(self, *args: Any) -> None:
        await self.close()

    async def close(self) -> None:
        """关闭底层连接 — 释放 curl_cffi/httpx 客户端资源

        应在爬虫使用完毕后调用，或使用 async with 自动调用。
        """
        curl_session = getattr(self, "_curl_session", None)
        httpx_client = getattr(self, "_httpx_client", None)
        safe_httpx_clients = getattr(self, "_safe_httpx_clients", {})
        if curl_session is not None:
            await curl_session.close()
        if httpx_client is not None:
            await httpx_client.aclose()
        for level_client in (
            getattr(self, "_level_httpx_direct", None),
            getattr(self, "_level_curl_no_proxy", None),
            getattr(self, "_level_curl_proxy", None),
        ):
            if level_client is None:
                continue
            closer = getattr(level_client, "aclose", None) or getattr(level_client, "close", None)
            if closer is not None:
                result = closer()
                if hasattr(result, "__await__"):
                    await result
        for safe_httpx_client in safe_httpx_clients.values():
            await safe_httpx_client.aclose()
        safe_httpx_clients.clear()

    async def _polite_delay(self) -> None:
        """礼貌等待 — 随机间隔 + 自适应退避

        在每次请求前等待一段随机时间（在 min_delay 到 max_delay 之间）。
        当被限流（429）时，退避系数翻倍，延迟相应增加；
        成功请求时，系数逐步回落 * 0.8，恢复到正常水平。

        这样实现了 "被限流时退避、恢复时逐步加速" 的自适应策略。
        """
        base_delay = random.uniform(self.min_delay, self.max_delay)
        actual_delay = base_delay * self._backoff_multiplier
        if self._last_response_at is not None and self._backoff_multiplier > 1:
            # 指数重试、其他处理和空闲时间均已计入两次请求的间隔，保留基础礼貌延迟。
            elapsed = time.monotonic() - self._last_response_at
            actual_delay = max(base_delay, actual_delay - elapsed)
        logger.debug("礼貌等待 %.1f 秒", actual_delay)
        await asyncio.sleep(actual_delay)

    def _validate_search_response(self, response: Any) -> None:
        """由具体搜索源识别状态码正常的验证页、缺失的结果容器等异常。"""

    async def _fetch(
        self,
        url: str,
        method: str = "GET",
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        data: dict[str, Any] | None = None,
        *,
        _resolved_target: ResolvedFetchTarget | None = None,
        _proxy_override: str | None = None,
        _include_configured_headers: bool = True,
        _max_response_bytes: int | None = None,
    ) -> httpx.Response:
        """带重试和礼貌延迟的请求方法

        优先使用 curl_cffi（TLS 指纹模拟），回退到 httpx。
        自动携带完整浏览器指纹头。

        Args:
            url: 目标 URL
            method: HTTP 方法
            params: 查询参数
            headers: 额外请求头
            data: POST 表单数据（application/x-www-form-urlencoded）

        Returns:
            httpx.Response（或 curl_cffi 兼容的响应对象）

        Raises:
            RateLimitError: 重试耗尽仍被限流
            SourceUnavailableError: 服务不可用
        """
        # 使用浏览器指纹头 + 频道自定义头
        request_headers = dict(self._fingerprint.headers)
        if _wants_bot_user_agent(url):
            # 维基媒体机器人政策：自动访问需可识别并带联系方式的 UA，
            # 浏览器指纹 UA 会拿到 robot-policy 提示页而非正文。
            request_headers["User-Agent"] = _BOT_USER_AGENT
        if _include_configured_headers and self._channel_headers:
            request_headers.update(self._channel_headers)
        if _include_configured_headers and headers:
            request_headers.update(headers)
        if _resolved_target is not None:
            for header_name in tuple(request_headers):
                if header_name.lower() == "host":
                    request_headers.pop(header_name)
            request_headers["Host"] = _resolved_target.host_header

        last_error: Exception | None = None
        display_url = _resolved_target.original_url if _resolved_target is not None else url

        # egress 阶梯：未解析的常规请求与 SSRF 解析请求都按主机记忆选级；
        # 解析请求（_resolved_target）保持 IP-pin 连接语义，级别只决定
        # 是否经代理（direct/proxy），BROWSER 级由 Fetch 编排层的
        # browser executor 承担（内容质量升级条件见 SPEC 4.3）。
        egress_level = None
        bounds = None
        if self._egress_enabled:
            from souwen.common_runtime.egress import EgressLevel
            from souwen.common_runtime.egress.levels import EgressBounds

            bounds = self._egress_planner.effective_bounds(self._egress_bounds)
            decision = self._egress_planner.plan(urlsplit(url).hostname or "", self._egress_bounds)
            egress_level = decision.level
            # 解析请求的级别天花板是 PROXY（浏览器不属于本方法）；
            # 未解析请求原样走四级。起步级已达天花板时（如无代理环境
            # IMPERSONATE 即有效上限），解析请求没有可爬空间，直接走
            # legacy 重试循环（_proxy_override 由调用方决定）。
            request_bounds = bounds
            if _resolved_target is not None:
                request_bounds = EgressBounds(
                    min_level=request_bounds.min_level,
                    max_level=min(request_bounds.max_level, EgressLevel.PROXY),
                )
                if int(egress_level) >= int(request_bounds.max_level):
                    egress_level = None  # 无爬升空间：走 legacy 路径
            if egress_level is not None:
                climbs = 0
                while True:
                    try:
                        if _resolved_target is not None:
                            # 解析请求：IP-pin 语义不变，级别只决定是否经代理。
                            # 非天花板级别单次尝试且限时（快速失败换快速爬级），
                            # 天花板级别交给 legacy 重试循环（保住重试预算）。
                            proxy_override_for_level: str | None = None
                            if egress_level is EgressLevel.PROXY and self._proxy:
                                proxy_override_for_level = self._proxy
                            elif self._proxy:
                                proxy_override_for_level = ""  # 显式直连，覆盖默认代理
                            attempt = self._do_resolved_request(
                                method,
                                _resolved_target,
                                params,
                                request_headers,
                                data=data,
                                proxy_override=proxy_override_for_level,
                                _max_response_bytes=_max_response_bytes,
                            )
                            resp = await asyncio.wait_for(
                                attempt, timeout=_EGRESS_PROBE_TIMEOUT_SECONDS
                            )
                            if resp.status_code == 429:
                                _respect_retry_after(resp)
                            if resp.status_code in (429, 401, 403) or resp.status_code >= 500:
                                raise SourceUnavailableError(
                                    f"upstream status {resp.status_code}: {display_url}"
                                )
                        else:
                            resp = await self._request_with_retries(
                                method,
                                url,
                                params,
                                request_headers,
                                data,
                                egress_level,
                                display_url,
                                attempts=(
                                    1 if int(egress_level) < int(request_bounds.max_level) else None
                                ),
                            )
                            self._validate_search_response(resp)
                    except (SourceUnavailableError, RateLimitError, asyncio.TimeoutError) as exc:
                        if isinstance(exc, RateLimitError) and exc.retry_after is not None:
                            if _resolved_target is None:
                                # 分页源可能保留前几页并返回成功，后续请求仍要遵守等待时间。
                                self._retry_at = max(
                                    self._retry_at, time.monotonic() + exc.retry_after
                                )
                            raise
                        # SSRF/策略类失败与出口无关，爬级救不了：直接抛出
                        if "SSRF" in str(exc) or "被拦截" in str(exc):
                            raise
                        self._egress_planner.report_failure(
                            urlsplit(url).hostname or "", egress_level
                        )
                        if climbs < _EGRESS_MAX_CLIMBS and int(egress_level) < int(
                            request_bounds.max_level
                        ):
                            climbs += 1
                            egress_level = EgressLevel(int(egress_level) + 1)
                            if egress_level is EgressLevel.PROXY:
                                # 当前源没有代理时，跳过代理级别。
                                next_step = self._egress_planner.plan(
                                    urlsplit(url).hostname or "",
                                    EgressBounds(
                                        min_level=egress_level, max_level=request_bounds.max_level
                                    ),
                                )
                                egress_level = next_step.level
                            last_error = exc
                            logger.info(
                                "egress 升级到 %s 重试 %s",
                                egress_level.label,
                                display_url,
                            )
                            continue
                        if _resolved_target is not None:
                            # 到天花板：交 legacy 重试循环（保留既有 429/5xx 重试语义）
                            break
                        raise
                    self._egress_planner.report_success(urlsplit(url).hostname or "", egress_level)
                    self._tag_egress(
                        resp,
                        ("proxy" if proxy_override_for_level else "direct")
                        if _resolved_target is not None
                        else egress_level,
                    )
                    return resp

        # A configured zero means no retry after the initial request, not zero requests.
        budget = max(1, self.max_retries)
        for attempt in range(1, budget + 1):
            await self._polite_delay()

            try:
                if _resolved_target is not None:
                    resolved_kwargs: dict[str, Any] = {"data": data}
                    if _max_response_bytes is not None:
                        resolved_kwargs["_max_response_bytes"] = _max_response_bytes
                    resp = await self._do_resolved_request(
                        method,
                        _resolved_target,
                        params,
                        request_headers,
                        proxy_override=_proxy_override,
                        **resolved_kwargs,
                    )
                else:
                    resp = await self._do_request(method, url, params, request_headers, data=data)

                self._last_response_at = time.monotonic()
                if resp.status_code == 429:
                    _respect_retry_after(resp)
                    # 被限流：退避系数翻倍（上限 16x），大幅增加后续请求间隔
                    self._backoff_multiplier = min(self._backoff_multiplier * 2, 16.0)
                    wait = min(2**attempt, 120.0)
                    if attempt >= budget:
                        raise RateLimitError("目标暂时限制请求", retry_after=wait)
                    logger.warning("被限流 (429)，第 %d 次重试，等待 %.1fs", attempt, wait)
                    await asyncio.sleep(wait)
                    continue

                if resp.status_code >= 500:
                    if attempt >= budget:
                        raise SourceUnavailableError(f"上游 HTTP {resp.status_code}")
                    logger.warning("服务器错误 (%d)，第 %d 次重试", resp.status_code, attempt)
                    await asyncio.sleep(2**attempt)
                    continue

                if _resolved_target is not None:
                    proxy = self._proxy if _proxy_override is None else _proxy_override
                    self._tag_egress(resp, "proxy" if proxy else "direct")
                # 请求成功：退避系数乘 0.8 逐步回落（而非直接重置为 1，避免抖动）
                self._backoff_multiplier = max(1.0, self._backoff_multiplier * 0.8)
                return resp

            except (RateLimitError, SourceUnavailableError):
                raise
            except Exception as e:
                last_error = e
                logger.warning("请求失败 (%s)，第 %d 次重试", type(e).__name__, attempt)
                if attempt < budget:
                    await asyncio.sleep(2**attempt)

        if last_error:
            raise SourceUnavailableError(
                f"重试 {self.max_retries} 次后仍失败: {display_url}"
            ) from last_error
        raise RateLimitError(f"重试 {self.max_retries} 次后仍被限流: {display_url}")

    async def _request_with_retries(
        self,
        method: str,
        url: str,
        params: dict[str, Any] | None,
        request_headers: dict[str, str],
        data: dict[str, Any] | None,
        egress_level,
        display_url: str,
        attempts: int | None = None,
    ) -> Any:
        """按给定 egress 级别执行一次常规重试循环；attempts 可收窄次数。"""

        last_error: Exception | None = None
        budget = max(1, attempts if attempts is not None else self.max_retries)
        for attempt in range(1, budget + 1):
            if self._retry_at <= time.monotonic():
                await self._polite_delay()
            remaining = self._retry_at - time.monotonic()
            if remaining > 0:
                raise RateLimitError("目标暂时限制请求", retry_after=remaining)
            try:
                attempt_coro = self._do_request(
                    method, url, params, request_headers, data=data, egress_level=egress_level
                )
                if budget == 1 and int(egress_level) < int(self._egress_ceiling_for_probe()):
                    # 非顶层尝试限时：tarpit 不能耗尽上层请求预算（阶梯要能爬）
                    resp = await asyncio.wait_for(
                        attempt_coro, timeout=_EGRESS_PROBE_TIMEOUT_SECONDS
                    )
                else:
                    resp = await attempt_coro
                self._last_response_at = time.monotonic()
                if resp.status_code == 429:
                    _respect_retry_after(resp)
                    self._backoff_multiplier = min(self._backoff_multiplier * 2, 16.0)
                    if budget == 1:
                        # 还能爬级：不在本级睡等待，把时间留给更高级别
                        raise RateLimitError(f"被限流 (429): {display_url}")
                    wait = min(2**attempt, 120.0)
                    if attempt >= budget:
                        raise RateLimitError("目标暂时限制请求", retry_after=wait)
                    logger.warning("被限流 (429)，第 %d 次重试，等待 %.1fs", attempt, wait)
                    await asyncio.sleep(wait)
                    continue
                if resp.status_code in (401, 403):
                    raise SourceUnavailableError(f"访问被拒 ({resp.status_code}): {display_url}")
                if resp.status_code >= 500:
                    if budget == 1:
                        raise SourceUnavailableError(
                            f"服务器错误 ({resp.status_code}): {display_url}"
                        )
                    if attempt >= budget:
                        raise SourceUnavailableError(f"上游 HTTP {resp.status_code}")
                    logger.warning("服务器错误 (%d)，第 %d 次重试", resp.status_code, attempt)
                    await asyncio.sleep(2**attempt)
                    continue
                self._backoff_multiplier = max(1.0, self._backoff_multiplier * 0.8)
                return resp
            except (SourceUnavailableError, RateLimitError):
                raise
            except Exception as e:
                last_error = e
                logger.warning("请求失败 (%s)，第 %d 次重试", type(e).__name__, attempt)
                if attempt < budget:
                    await asyncio.sleep(2**attempt)
        if last_error:
            raise SourceUnavailableError(
                f"重试 {self.max_retries} 次后仍失败: {display_url}"
            ) from last_error
        raise RateLimitError(f"重试 {self.max_retries} 次后仍被限流: {display_url}")

    def _egress_ceiling_for_probe(self) -> int:
        bounds = getattr(self, "_egress_bounds", None)
        if bounds is None:
            return 0
        return int(bounds.max_level)

    def _tag_egress(self, resp: Any, egress_level) -> None:
        label = getattr(egress_level, "label", str(egress_level))
        extensions = getattr(resp, "extensions", None)
        if isinstance(extensions, dict):
            extensions["souwen_egress"] = label
        try:
            setattr(resp, "souwen_egress", label)
        except Exception:
            pass

    async def _browser_request(
        self,
        method: str,
        url: str,
        params: dict[str, Any] | None,
        headers: dict[str, str],
    ) -> httpx.Response:
        """BROWSER 级别：Chromium 载入页面，HTML 包成 httpx.Response 交给同一解析函数。

        仅支持 GET（SPEC 5.4 的"取结果页 HTML"）；POST 视为该级别失败，
        由阶梯向上层报告真实错误类别。
        """

        if method.upper() != "GET":
            raise SourceUnavailableError("browser egress supports GET only")
        from souwen.common_runtime.provider_support import browser_fetch

        target_url = str(httpx.URL(url, params=params)) if params else url
        outcome = await browser_fetch.fetch_page_html(
            target_url,
            timeout_seconds=self._request_timeout,
            proxy=self._proxy,
        )
        request = httpx.Request("GET", target_url)
        response = httpx.Response(
            int(200),
            text=outcome.content,
            request=request,
            headers={"content-type": "text/html"},
        )
        response.extensions["souwen_egress"] = "browser"
        return response

    def _lazy_direct_httpx(self) -> httpx.AsyncClient:
        """无代理、无指纹 TLS 的 httpx 客户端（DIRECT 级别）。"""

        if self._level_httpx_direct is None:
            self._level_httpx_direct = httpx.AsyncClient(
                timeout=httpx.Timeout(self._request_timeout),
                proxy=None,
                trust_env=False,
                follow_redirects=self._follow_redirects,
            )
        return self._level_httpx_direct

    def _lazy_curl(self, *, proxy: str | None):
        """按需构建 curl_cffi 会话；未安装时返回 None 交由调用方回退 httpx。"""

        if not _HAS_CURL_CFFI:
            return None
        if proxy is None:
            if self._level_curl_no_proxy is None:
                self._level_curl_no_proxy = CurlAsyncSession(
                    impersonate=self._fingerprint.impersonate,
                    proxy=None,
                    trust_env=False,
                    timeout=self._request_timeout,
                )
            return self._level_curl_no_proxy
        if self._level_curl_proxy is None:
            self._level_curl_proxy = CurlAsyncSession(
                impersonate=self._fingerprint.impersonate,
                proxy=proxy,
                trust_env=False,
                timeout=self._request_timeout,
            )
        return self._level_curl_proxy

    async def _fetch_with_safe_redirects(
        self,
        url: str,
        method: str = "GET",
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        data: dict[str, Any] | None = None,
        max_redirects: int = 5,
    ) -> httpx.Response:
        """手动跟踪重定向，在每一跳执行 SSRF 校验，并按出口阶梯升级。

        阶梯在整条重定向链外层：direct（无代理）→ proxy（配置的代理）→
        browser（Chromium 重新载入页面）。链条任一跳出现阶梯类失败时
        升级重跑整条链；每跳的 IP-pin、Host/SNI 与校验行为保持不变。
        """
        if getattr(self, "_egress_enabled", False) and method.upper() == "GET":
            return await self._safe_redirects_with_ladder(
                url, method, params, headers, data, max_redirects
            )
        return await self._safe_redirects_chain(
            url, method, params, headers, data, max_redirects, proxy_override=None
        )

    async def _safe_redirects_with_ladder(
        self,
        url: str,
        method: str,
        params: dict[str, Any] | None,
        headers: dict[str, str] | None,
        data: dict[str, Any] | None,
        max_redirects: int,
    ) -> httpx.Response:
        from souwen.common_runtime.egress import EgressLevel

        bounds = self._egress_planner.effective_bounds(self._egress_bounds)
        decision = self._egress_planner.plan(urlsplit(url).hostname or "", self._egress_bounds)
        level = decision.level
        climbs = 0
        while True:
            try:
                if level is EgressLevel.BROWSER:
                    resp = await self._browser_request(method, url, params, headers or {})
                else:
                    chain = self._safe_redirects_chain(
                        url,
                        method,
                        params,
                        headers,
                        data,
                        max_redirects,
                        proxy_override=decision.proxy if level is EgressLevel.PROXY else None,
                    )
                    if int(level) < int(bounds.max_level):
                        # 非顶层整链限时，避免 tarpit 耗尽上层预算
                        resp = await asyncio.wait_for(
                            chain, timeout=_EGRESS_PROBE_TIMEOUT_SECONDS + 2.0
                        )
                    else:
                        resp = await chain
            except (SourceUnavailableError, RateLimitError) as exc:
                if isinstance(exc, RateLimitError) and exc.retry_after is not None:
                    raise
                # SSRF/策略类失败与出口无关，爬级救不了：直接抛出
                if "SSRF" in str(exc) or "被拦截" in str(exc):
                    raise
                self._egress_planner.report_failure(urlsplit(url).hostname or "", level)
                if climbs < _EGRESS_MAX_CLIMBS and int(level) < int(bounds.max_level):
                    climbs += 1
                    level = EgressLevel(int(level) + 1)
                    logger.info("egress 升级到 %s 重试 %s", level.label, url)
                    continue
                raise
            self._egress_planner.report_success(urlsplit(url).hostname or "", level)
            self._tag_egress(resp, level)
            return resp

    async def _safe_redirects_chain(
        self,
        url: str,
        method: str,
        params: dict[str, Any] | None,
        headers: dict[str, str] | None,
        data: dict[str, Any] | None,
        max_redirects: int,
        *,
        proxy_override: str | None,
    ) -> httpx.Response:
        current_url = url
        current_method = method
        current_params = params
        current_data = data
        include_configured_headers = True
        for hop in range(max_redirects + 1):
            target, reason = await resolve_fetch_target_async(current_url)
            if target is None:
                target_label = "重定向目标" if hop else "目标地址"
                raise SourceUnavailableError(f"SSRF: {target_label}被拦截 ({reason})")
            resp = await self._fetch(
                target.original_url,
                method=current_method,
                params=current_params,
                headers=headers if include_configured_headers else None,
                data=current_data if include_configured_headers else None,
                _resolved_target=target,
                _proxy_override=proxy_override,
                _include_configured_headers=include_configured_headers,
            )
            if resp.status_code not in _REDIRECT_CODES:
                response_extensions = getattr(resp, "extensions", None)
                if isinstance(response_extensions, dict):
                    response_extensions["souwen_final_url"] = current_url
                return resp

            location = resp.headers.get("location")
            if not location:
                response_extensions = getattr(resp, "extensions", None)
                if isinstance(response_extensions, dict):
                    response_extensions["souwen_final_url"] = current_url
                return resp

            redirect_url = urljoin(current_url, location)
            if not self._same_origin(current_url, redirect_url):
                include_configured_headers = False
                current_data = None
            if resp.status_code == 303 or (
                resp.status_code in {301, 302} and current_method.upper() == "POST"
            ):
                current_method = "GET"
                current_data = None
            current_params = None
            current_url = redirect_url

        raise SourceUnavailableError(f"重定向次数超过上限 ({max_redirects})")

    async def _do_request(
        self,
        method: str,
        url: str,
        params: dict[str, Any] | None,
        headers: dict[str, str],
        data: dict[str, Any] | None = None,
        *,
        egress_level=None,
    ) -> Any:
        """执行实际的 HTTP 请求 — 按 egress 级别或旧构造双引擎

        指定 ``egress_level`` 时按级别选客户端：DIRECT 用无代理 httpx，
        IMPERSONATE 用无代理 curl_cffi，PROXY 用带代理的 curl_cffi（缺
        curl_cffi 时退 httpx+代理）。未指定时维持构造期决定的行为。

        Args:
            method: HTTP 方法（GET、POST 等）
            url: 目标 URL
            params: 查询参数字典
            headers: 请求头字典（已包含浏览器指纹和频道自定义头）
            data: POST 表单数据
            egress_level: egress 级别（可选）

        Returns:
            响应对象（curl_cffi.Response 或 httpx.Response）

        Raises:
            RuntimeError：无可用 HTTP 客户端（极少见）
        """
        if egress_level is not None:
            from souwen.common_runtime.egress import EgressLevel

            if egress_level is EgressLevel.BROWSER:
                return await self._browser_request(method, url, params, headers)
            if egress_level is EgressLevel.DIRECT:
                client = self._lazy_direct_httpx()
                return await client.request(method, url, params=params, headers=headers, data=data)
            if egress_level is EgressLevel.IMPERSONATE:
                session = self._lazy_curl(proxy=None)
                if session is not None:
                    return await session.request(
                        method,
                        url,
                        params=params,
                        headers=headers,
                        data=data,
                        allow_redirects=self._follow_redirects,
                    )
                client = self._lazy_direct_httpx()
                return await client.request(method, url, params=params, headers=headers, data=data)
            # 未配置代理时不能把实际直连标记为代理。
            if not self._proxy:
                raise SourceUnavailableError("代理出口未配置")
            session = self._lazy_curl(proxy=self._proxy)
            if session is not None:
                return await session.request(
                    method,
                    url,
                    params=params,
                    headers=headers,
                    data=data,
                    allow_redirects=self._follow_redirects,
                )
            async with httpx.AsyncClient(
                proxy=self._proxy,
                trust_env=False,
                timeout=self._request_timeout,
                follow_redirects=self._follow_redirects,
            ) as client:
                return await client.request(method, url, params=params, headers=headers, data=data)
        if self._use_curl_cffi and self._curl_session is not None:
            # curl_cffi 路径 — TLS 指纹模拟
            return await self._curl_session.request(
                method,
                url,
                params=params,
                headers=headers,
                data=data,
                allow_redirects=self._follow_redirects,
            )
        elif self._httpx_client is not None:
            # httpx 回退路径
            return await self._httpx_client.request(
                method, url, params=params, headers=headers, data=data
            )
        else:
            raise RuntimeError("无可用 HTTP 客户端")

    @staticmethod
    def _origin(url: str) -> tuple[str, str, int | None]:
        parsed = urlparse(url)
        try:
            port = parsed.port
        except ValueError:
            port = None
        if port is None:
            port = 443 if parsed.scheme.lower() == "https" else 80
        return parsed.scheme.lower(), (parsed.hostname or "").lower(), port

    @classmethod
    def _same_origin(cls, first_url: str, second_url: str) -> bool:
        """Return whether two URLs share scheme, hostname, and effective port."""
        return cls._origin(first_url) == cls._origin(second_url)

    @staticmethod
    def _safe_client_key(target: ResolvedFetchTarget) -> tuple[str, str, str | None]:
        """Isolate connection pools and cookie jars by the original URL authority."""
        parsed = urlparse(target.original_url)
        return parsed.scheme.lower(), target.host_header.lower(), target.sni_hostname

    async def _do_resolved_request(
        self,
        method: str,
        target: ResolvedFetchTarget,
        params: dict[str, Any] | None,
        headers: dict[str, str],
        data: dict[str, Any] | None = None,
        *,
        proxy_override: str | None = None,
        _max_response_bytes: int | None = None,
    ) -> httpx.Response:
        """Request an IP-pinned target while preserving the original Host and HTTPS SNI.

        Untrusted direct URLs intentionally use HTTPX even when the configured scraper backend is
        curl_cffi. A shared curl session cannot safely install per-request DNS bindings without
        cross-request races. HTTPX receives an IP-literal URL, and clients are isolated by original
        authority so different hostnames on one IP cannot share TLS connections or cookies. Ambient
        system proxies are disabled because they can re-route the validated IP literal; an explicit
        SouWen/WARP proxy remains available through ``self._proxy``.
        """
        client_key = self._safe_client_key(target)
        # proxy_override: None = 默认（self._proxy）；"" = 显式直连；其余为指定代理
        effective_proxy = self._proxy if proxy_override is None else (proxy_override or None)
        pool_key = (client_key, effective_proxy)
        safe_httpx_client = self._safe_httpx_clients.get(pool_key)
        if safe_httpx_client is None:
            safe_httpx_client = httpx.AsyncClient(
                timeout=httpx.Timeout(self._request_timeout),
                proxy=effective_proxy,
                trust_env=False,
                follow_redirects=False,
            )
            self._safe_httpx_clients[pool_key] = safe_httpx_client
            # 记录该连接池实际使用的代理，供出口打标（不重建池）
            self._safe_httpx_client_proxies[pool_key] = effective_proxy
        extensions = (
            {"sni_hostname": target.sni_hostname} if target.sni_hostname is not None else None
        )
        safe_headers = dict(headers)
        for header_name in tuple(safe_headers):
            if header_name.lower() == "accept-encoding":
                safe_headers.pop(header_name)
        # The IP-pinned path always uses HTTPX, which only guarantees gzip/deflate decoders.
        # Do not advertise optional Brotli support inherited from the browser fingerprint.
        safe_headers["Accept-Encoding"] = "gzip, deflate"
        request_kwargs = {
            "params": params,
            "headers": safe_headers,
            "data": data,
            "extensions": extensions,
        }
        # 如实标记本池实际使用的出口（direct/proxy）
        pool_proxy = self._safe_httpx_client_proxies.get(pool_key)
        egress_label = "proxy" if pool_proxy is not None else "direct"
        if _max_response_bytes is None:
            response = await safe_httpx_client.request(
                method,
                target.connect_url,
                follow_redirects=False,
                **request_kwargs,
            )
            resp_extensions = getattr(response, "extensions", None)
            if isinstance(resp_extensions, dict):
                resp_extensions.setdefault("souwen_egress", egress_label)
            return response
        request = safe_httpx_client.build_request(method, target.connect_url, **request_kwargs)
        response = await safe_httpx_client.send(request, stream=True, follow_redirects=False)
        try:
            bounded = await _read_bounded_httpx_response(response, _max_response_bytes)
            resp_extensions = getattr(bounded, "extensions", None)
            if isinstance(resp_extensions, dict):
                resp_extensions.setdefault("souwen_egress", egress_label)
            return bounded
        finally:
            await response.aclose()
