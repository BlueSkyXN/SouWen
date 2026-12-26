"""掘金社区文章检索。"""

from __future__ import annotations

import logging
import re
from collections.abc import Mapping
from souwen.common_runtime.channel_overrides import without_source_channel_overrides
from souwen.common_runtime.provider_support.scraper.base import BaseScraper
from souwen.common_runtime.transport.errors import RateLimitError
from souwen.config import SouWenConfig
from souwen.platform.provider_spec import (
    ClientSearchProviderSpec,
    ClientTransportDeclaration,
    CnScraperBinding,
    CnScraperSearchProvider,
    provider_manifest,
)
from souwen.platform.provider_spec.models import HttpOperation
from souwen.providers.runtime_clients.models import WebSearchResult, WebSearchResponse
from typing import Any, Protocol

JUEJIN_PROVIDER_MANIFEST = provider_manifest(
    "juejin", "JuejinSearchProvider", ["api.juejin.cn"], max_egress="proxy"
)
JUEJIN_PROVIDER_SPEC = ClientSearchProviderSpec(
    provider_id="juejin",
    adapter_id="juejin-search",
    domain="community",
    adapter_reason="existing cursor-paged JSON normalization requires a first-page bridge",
    transport=ClientTransportDeclaration(
        host="api.juejin.cn",
        protocol="json",
        operations=(HttpOperation(method="GET", endpoint="/search_api/v1/search"),),
    ),
    configuration_keys=("enabled",),
)
logger = logging.getLogger("souwen.providers.runtime_clients.web.juejin")

_HTML_TAG_RE = re.compile(r"<[^>]+>")


def _clean_html(text: str) -> str:
    """移除 HTML 标签（如 <em> 高亮标记）"""
    if not text:
        return ""
    return _HTML_TAG_RE.sub("", text).strip()


class JuejinClient(BaseScraper):
    """通过掘金的搜索接口检索社区文章。"""

    ENGINE_NAME = "juejin"
    BASE_URL = "https://api.juejin.cn/search_api/v1/search"

    def __init__(self, **kwargs):
        super().__init__(min_delay=1.0, max_delay=3.0, max_retries=3, **kwargs)

    async def search(self, query: str, max_results: int = 20) -> WebSearchResponse:
        """按关键词检索，使用上游游标补齐结果。"""
        results: list[WebSearchResult] = []
        cursor = "0"

        while len(results) < max_results:
            try:
                batch_size = min(20, max_results - len(results))

                resp = await self._fetch(
                    self._resolved_base_url,
                    params={
                        "aid": "2608",
                        "uuid": "7259393293459605051",
                        "query": query,
                        "id_type": "0",
                        "cursor": cursor,
                        "limit": str(batch_size),
                        "search_type": "0",
                        "sort_type": "0",
                        "version": "1",
                    },
                    headers={
                        "Accept": "application/json, text/plain, */*",
                        "Content-Type": "application/json",
                        "Referer": "https://juejin.cn/",
                        "Origin": "https://juejin.cn",
                    },
                )

                data = resp.json()

                if data.get("err_no") != 0:
                    logger.warning("Juejin API 错误: %s", data.get("err_msg", "unknown"))
                    break

                items = data.get("data")
                if not items or not isinstance(items, list):
                    break

                for item in items:
                    if len(results) >= max_results:
                        break

                    result_model = item.get("result_model", {})
                    article_info = result_model.get("article_info", {})
                    author_info = result_model.get("author_user_info", {})
                    category = result_model.get("category", {})
                    tags = result_model.get("tags", [])

                    # 优先使用高亮标题，退而用原始标题
                    title = _clean_html(
                        item.get("title_highlight", "") or article_info.get("title", "")
                    )
                    article_id = result_model.get("article_id", "")

                    if not title or not article_id:
                        continue

                    url = f"https://juejin.cn/post/{article_id}"

                    # 构建 snippet
                    brief = _clean_html(
                        item.get("content_highlight", "") or article_info.get("brief_content", "")
                    )
                    tag_names = ", ".join(t.get("tag_name", "") for t in tags if t.get("tag_name"))
                    cat_name = category.get("category_name", "")
                    author_name = author_info.get("user_name", "")
                    digg_count = article_info.get("digg_count", 0)
                    view_count = article_info.get("view_count", 0)

                    parts = [brief]
                    if cat_name:
                        parts.append(f"分类: {cat_name}")
                    if tag_names:
                        parts.append(f"标签: {tag_names}")
                    if author_name:
                        parts.append(f"作者: {author_name}")
                    if digg_count or view_count:
                        parts.append(f"👍{digg_count} 👀{view_count}")

                    snippet = " | ".join(p for p in parts if p)

                    results.append(
                        WebSearchResult(
                            source="juejin",
                            title=title,
                            url=url,
                            snippet=snippet,
                            engine=self.ENGINE_NAME,
                        )
                    )

                # 检查是否有下一页
                has_more = data.get("has_more", False)
                next_cursor = data.get("cursor", "")

                if not has_more or not next_cursor or len(items) == 0:
                    break

                cursor = next_cursor

            except RateLimitError:
                if not results:
                    raise
                break
            except Exception as e:
                logger.warning("Juejin 搜索失败 (cursor=%s): %s", cursor, e)
                break

        logger.info("Juejin 返回 %d 条结果 (query=%s)", len(results), query)

        return WebSearchResponse(
            query=query,
            source="juejin",
            results=results,
            total_results=len(results),
        )


_BINDING = CnScraperBinding("juejin", "community", result_host="juejin.cn")


class JuejinClientProtocol(Protocol):
    async def search(self, query: str, max_results: int = 20) -> Any: ...
    async def close(self) -> None: ...


class JuejinSearchProvider(CnScraperSearchProvider):
    def __init__(self, client: JuejinClientProtocol, *, enabled: bool = True) -> None:
        super().__init__(client, _BINDING, enabled=enabled)


def create_juejin_client() -> Any:
    from souwen.providers.runtime_clients.web.juejin import JuejinClient

    return JuejinClient(follow_redirects=False)


def build_provider(
    configuration: Mapping[str, object],
    secrets: Mapping[str, str],
    config: SouWenConfig,
    reviewed_proxy: str | None,
) -> Any:
    from souwen.providers.runtime_clients.adapter import _RuntimeClientAdapter

    with without_source_channel_overrides(
        proxy=reviewed_proxy,
        timeout_seconds=config.timeout,
        max_retries=config.max_retries,
    ):
        client = JuejinClient(follow_redirects=False)
    return JuejinSearchProvider(
        _RuntimeClientAdapter(client),
        enabled=bool(configuration["enabled"]),
    )


MANIFEST = JUEJIN_PROVIDER_MANIFEST
SPEC = JUEJIN_PROVIDER_SPEC
PROVIDER_TYPE = JuejinSearchProvider


__all__ = ["MANIFEST", "PROVIDER_TYPE", "SPEC", "build_provider"]
