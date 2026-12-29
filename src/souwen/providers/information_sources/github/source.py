"""GitHub 仓库检索、统计和仓库属性。"""

from __future__ import annotations

import logging
import re
import time

from souwen.common_runtime.transport.errors import RateLimitError
from collections.abc import Mapping
from souwen.common_runtime.channel_overrides import without_source_channel_overrides
from souwen.common_runtime.provider_support.http_client import SouWenHttpClient
from souwen.config import get_config, SouWenConfig
from souwen.platform.provider_spec import (
    ClientSearchProviderSpec,
    ClientTransportDeclaration,
    ClientSearchProvider,
    ClientSearchSpec,
)
from souwen.platform.provider_spec.models import AuthDeclaration, HttpOperation
from souwen.platform.provider_spi import (
    RepositoryMetadata,
    SearchMetadata,
    SearchRequest,
)
from souwen.providers.runtime_clients.metrics import QueryMetric, SourceMetrics, reported_count
from souwen.providers.runtime_clients.models import WebSearchResponse, WebSearchResult
from typing import Any, Protocol


from souwen.platform.provider_spec import (
    search_manifest,
    web_search_projection,
    canonical_public_url,
)

SOURCE_METRICS = SourceMetrics(
    query=QueryMetric("repositories", "https://api.github.com/search/repositories", "total_count"),
)

GITHUB_PROVIDER_MANIFEST = search_manifest(
    "github",
    "GitHubSearchProvider",
    ["api.github.com"],
    optional_secrets=["GITHUB_TOKEN"],
    availability="always",
)


GITHUB_PROVIDER_SPEC = ClientSearchProviderSpec(
    provider_id="github",
    adapter_id="github-search",
    domain="code",
    adapter_reason="existing WebSearchResponse normalization and canonical URL identity require a bridge",
    transport=ClientTransportDeclaration(
        host="api.github.com",
        protocol="json",
        operations=(HttpOperation(method="GET", endpoint="/search/repositories"),),
    ),
    auth=AuthDeclaration(
        placement="header",
        reference="GITHUB_TOKEN",
        field_name="Authorization",
        required=False,
    ),
    configuration_keys=("enabled",),
)


logger = logging.getLogger("souwen.providers.runtime_clients.web.github")


class GitHubClient(SouWenHttpClient):
    """GitHub 仓库搜索。未传 token 时读取配置，空字符串明确选择匿名访问。"""

    ENGINE_NAME = "github"
    BASE_URL = "https://api.github.com"

    def __init__(self, token: str | None = None):
        # 从参数或配置读取 Token，未提供也允许（降级为未认证免费额度）
        config = get_config()
        self.token = (
            token if token is not None else config.resolve_api_key("github", "github_token")
        )

        # GitHub 推荐使用 v3 媒体类型并显式带 X-GitHub-Api-Version
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        if self.token:
            # 提供 Token 时附带 Bearer 鉴权头
            headers["Authorization"] = f"Bearer {self.token}"
        else:
            logger.debug("GitHub 未配置 Token，使用未认证模式（10 req/min）")

        super().__init__(
            base_url=self.BASE_URL,
            headers=headers,
            source_name="github",
        )

    @staticmethod
    def _check_response(resp, url=None):
        if resp.status_code in (403, 429):
            wait = SouWenHttpClient._parse_retry_after(resp.headers.get("retry-after", ""))
            exhausted = resp.headers.get("x-ratelimit-remaining") == "0"
            if exhausted:
                reset = resp.headers.get("x-ratelimit-reset", "")
                if reset.isdigit():
                    wait = max(wait or 0.0, float(reset) - time.time(), 0.0)
            if exhausted or wait is not None:
                raise RateLimitError("GitHub 搜索请求受限", retry_after=wait)
        SouWenHttpClient._check_response(resp, url)

    async def search(
        self,
        query: str,
        max_results: int = 10,
        sort: str | None = None,
        order: str = "desc",
    ) -> WebSearchResponse:
        """支持 GitHub 检索表达式和排序参数，例如 language:python stars:>1000，单页上限 100 条。"""
        # GitHub Search API 单页上限 100，超出需要翻页（这里只取首页）
        per_page = min(max_results, 100)
        # 匿名搜索配额有限。中文多词检索一次覆盖简介和 README，避免重复请求。
        plain = not sort and ":" not in query and len(query.split()) > 1
        extended = plain and bool(re.search(r"[㐀-鿿]", query))
        params: dict[str, Any] = {
            "q": f"{query} in:name,description,readme" if extended else query,
            "per_page": per_page,
        }
        if sort:
            params.update(sort=sort, order=order)

        resp = await self.get("/search/repositories", params=params)
        try:
            data = resp.json()
        except Exception as e:
            from souwen.common_runtime.provider_support.exceptions import ParseError

            raise ParseError(f"GitHub 响应解析失败: {e}") from e

        if not isinstance(data, dict) or not isinstance(data.get("items"), list):
            from souwen.common_runtime.provider_support.exceptions import ParseError

            raise ParseError("GitHub 未返回仓库列表")
        # 普通多词查询无结果时只扩大一次范围，保留用户指定的 GitHub 语法。
        incomplete = data.get("incomplete_results") is True
        if not data["items"] and plain and not extended:
            expanded = await self.search(f"{query} in:name,description,readme", max_results)
            return expanded.model_copy(
                update={
                    "query": query,
                    "incomplete_results": incomplete or expanded.incomplete_results,
                }
            )

        results: list[WebSearchResult] = []
        examined = 0
        for item in data["items"]:
            if len(results) >= max_results:
                break
            examined += 1
            # 仓库标题使用 owner/repo 全名，URL 使用 html_url（用户访问页）
            if not isinstance(item, dict):
                continue
            name = item.get("full_name")
            if not isinstance(name, str) or not 0 < len(name.strip()) <= 2048:
                continue
            full_name = name.strip()
            try:
                html_url = canonical_public_url(item.get("html_url"))
            except ValueError:
                continue
            description = item.get("description")
            snippet = description.strip()[:500] if isinstance(description, str) else ""

            # 收集对排序/筛选有用的元数据，避免直接塞整个 item 增大体积
            raw: dict[str, Any] = {
                "stars": item.get("stargazers_count"),
                "forks": item.get("forks_count"),
                "language": item.get("language"),
                "updated_at": item.get("updated_at"),
                "topics": item.get("topics") or [],
                "open_issues": item.get("open_issues_count"),
                "license": item["license"].get("spdx_id")
                if isinstance(item.get("license"), dict)
                else None,
                "owner": item["owner"].get("login")
                if isinstance(item.get("owner"), dict)
                else None,
                "archived": item.get("archived"),
            }

            results.append(
                WebSearchResult(
                    source="github",
                    title=full_name,
                    url=html_url,
                    snippet=snippet,
                    engine=self.ENGINE_NAME,
                    raw=raw,
                    metadata=SearchMetadata(repository=_repository_metadata(raw)),
                )
            )

        total_count = (
            reported_count(data.get("total_count"))
            if data.get("incomplete_results") is False
            else None
        )
        logger.info("GitHub 返回 %d 条结果 (query=%s, total=%s)", len(results), query, total_count)

        return WebSearchResponse(
            query=query,
            source="github",
            results=results,
            total_results=total_count,
            incomplete_results=incomplete,
            dropped_records=examined - len(results),
        )


_PROVIDER_ID = "github"


def _repository_metadata(raw: dict[str, Any]) -> RepositoryMetadata:
    def text(value: object) -> str | None:
        return value.strip()[:256] or None if isinstance(value, str) else None

    topics = raw["topics"]
    return RepositoryMetadata(
        stars=reported_count(raw["stars"]),
        forks=reported_count(raw["forks"]),
        programming_language=text(raw["language"]),
        updated_at=text(raw["updated_at"]),
        license=text(raw["license"]),
        topics=tuple(t for item in topics[:100] if (t := text(item)))
        if isinstance(topics, list)
        else (),
        archived=raw["archived"] if isinstance(raw["archived"], bool) else None,
    )


class GitHubClientProtocol(Protocol):
    async def search(self, query: str, max_results: int = 10) -> Any: ...


class GitHubSearchProvider(ClientSearchProvider):
    def __init__(self, client: GitHubClientProtocol, *, enabled: bool = True) -> None:
        super().__init__(client, _SPEC, enabled=enabled)


async def _invoke(client: Any, request: SearchRequest, limit: int) -> Any:
    return await client.search(request.query, max_results=limit)


_project = web_search_projection(_PROVIDER_ID, skip_invalid=True, snippet_limit=500)
_SPEC = ClientSearchSpec(_PROVIDER_ID, "code", _invoke, _project)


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
        client = GitHubClient(token=secrets.get("GITHUB_TOKEN", ""))
    return GitHubSearchProvider(
        _RuntimeClientAdapter(client),
        enabled=bool(configuration["enabled"]),
    )


MANIFEST = GITHUB_PROVIDER_MANIFEST
SPEC = GITHUB_PROVIDER_SPEC
PROVIDER_TYPE = GitHubSearchProvider


__all__ = ["MANIFEST", "PROVIDER_TYPE", "SPEC", "build_provider"]
