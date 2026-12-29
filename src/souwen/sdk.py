"""应用内使用的异步客户端。与 CLI、HTTP 共用请求、结果和运行时。"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from typing import Any

from souwen.agent import AgentRuntime, AgentSourceStatus
from souwen.common_runtime.provider_support.browser_fetch import (
    browser_pool_scope,
    close_shared_pools,
)
from souwen.config import SouWenConfig, get_config
from souwen.config.loader import client_config
from souwen.inputs import FetchInput, InputError, SearchInput, SearchPlan, parse_input
from souwen.platform.provider_spi.dto import SearchMatch
from souwen.modules.fetch.application.reader import DEFAULT_MAX_CHARS
from souwen.platform.provider_spi import ProviderError, ProviderErrorCode, SearchDomain
from souwen.results import ErrorInfo, FetchResult, SearchResult, fetch_result, search_result
from souwen.runtime import build_target_runtime
from souwen.stats import SourceStat


class SouWenError(Exception):
    """可按 code 处理的调用错误。单源错误带 provider，多源全败带 failures。"""

    def __init__(self, error: ProviderError, message: str | None = None) -> None:
        super().__init__(message or str(error))
        self.info = ErrorInfo.from_error(error)
        self.code = self.info.code.value
        self.provider = self.info.provider
        self.failures = self.info.failed
        self.retryable = self.info.retryable
        self.retry_after_seconds = self.info.retry_after_seconds


class SouWen:
    """在同一事件循环内复用连接、限流状态和正文缓存。用 async with 或 aclose() 释放。"""

    def __init__(self, config: SouWenConfig | None = None) -> None:
        if config is not None and not isinstance(config, SouWenConfig):
            raise SouWenError(ProviderError(ProviderErrorCode.INVALID_CONFIG))
        try:
            self._config = (get_config() if config is None else config).model_copy(deep=True)
            with client_config(self._config):
                self._agent = AgentRuntime(build_target_runtime(self._config), self._config)
        except (ValueError, RuntimeError):
            raise SouWenError(ProviderError(ProviderErrorCode.INVALID_CONFIG)) from None
        self._pools: dict[str, Any] = {}
        self._active = 0
        self._idle = asyncio.Event()
        self._idle.set()
        self._closing: asyncio.Task[None] | None = None

    def _check_open(self) -> None:
        if self._closing is not None:
            raise RuntimeError("SouWen 客户端已关闭，请新建实例")

    async def __aenter__(self) -> SouWen:
        self._check_open()
        return self

    async def __aexit__(self, *args: object) -> None:
        await self.aclose()

    @contextmanager
    def _operation(self) -> Iterator[None]:
        self._check_open()
        self._active += 1
        self._idle.clear()
        try:
            with client_config(self._config), browser_pool_scope(self._pools):
                yield
        except ProviderError as exc:
            raise SouWenError(exc) from None
        except InputError as exc:
            raise SouWenError(ProviderError(ProviderErrorCode.INVALID_REQUEST), str(exc)) from None
        finally:
            self._active -= 1
            if not self._active:
                self._idle.set()

    def explain(self, query: str, **options: Any) -> SearchPlan:
        """在本地预览与 search 相同的查询，不访问上游。"""
        with self._operation():
            if options.get("domain") is None:
                options.pop("domain", None)
            return self._agent.explain(parse_input(SearchInput, query=query, **options))

    async def search(
        self,
        query: str,
        *,
        domain: SearchDomain | None = None,
        limit: int = 8,
        providers: Sequence[str] | None = None,
        match: SearchMatch = "text",
        language: str | None = None,
        year_from: int | None = None,
        year_to: int | None = None,
        open_access: bool | None = None,
        resource_type: str | None = None,
    ) -> SearchResult:
        """按领域能力或显式来源查询，返回去重记录、逐源计数和消息。"""
        with self._operation():
            request = parse_input(
                SearchInput,
                query=query,
                limit=limit,
                providers=providers,
                match=match,
                language=language,
                year_from=year_from,
                year_to=year_to,
                open_access=open_access,
                resource_type=resource_type,
                **({"domain": domain} if domain is not None else {}),
            )
            return await search_result(self._agent, request)

    async def fetch(
        self,
        url: str,
        *,
        max_chars: int = DEFAULT_MAX_CHARS,
        start: int = 0,
        provider: str | None = None,
    ) -> FetchResult:
        """读取一页正文。若 next_start 有值，使用原 URL 和该偏移量续读。"""
        with self._operation():
            request = parse_input(
                FetchInput, url=url, max_chars=max_chars, start=start, provider=provider
            )
            return await fetch_result(self._agent, request)

    def sources(self) -> tuple[AgentSourceStatus, ...]:
        """查看当前配置下的来源和统计、筛选能力，不发起网络请求。"""
        self._check_open()
        return self._agent.sources()

    async def stats(
        self,
        provider: str | None = None,
        *,
        domain: SearchDomain | None = None,
        query: str | None = None,
        refresh: bool = False,
    ) -> tuple[SourceStat, ...]:
        """按源读取收录量或查询命中量，未知值不补零。"""
        with self._operation():
            return await self._agent.stats(provider, domain=domain, query=query, refresh=refresh)

    async def _close(self) -> None:
        await self._idle.wait()
        try:
            with client_config(self._config):
                await self._agent.close()
        finally:
            await close_shared_pools(self._pools)

    async def aclose(self) -> None:
        """停止接受新调用，等正在执行的请求结束后释放资源。可重复调用。"""
        if self._closing is None:
            self._closing = asyncio.create_task(self._close())
        await asyncio.shield(self._closing)
