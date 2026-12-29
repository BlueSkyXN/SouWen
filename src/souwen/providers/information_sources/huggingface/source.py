"""Hugging Face Papers 检索。"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from souwen.common_runtime.provider_support.exceptions import ParseError
from souwen.common_runtime.provider_support.http_client import SouWenHttpClient
from souwen.common_runtime.provider_support.rate_limiter import TokenBucketLimiter
from souwen.config import SouWenConfig
from souwen.platform.provider_spec import (
    RestJsonProviderSpec,
    RestJsonSearchProvider,
    provider_manifest,
)
from souwen.platform.provider_spec.models import (
    HttpOperation,
    SearchRequestMapping,
    SearchResponseMapping,
)
from souwen.providers.runtime_clients.models import Author, PaperResult, SearchResponse
from typing import Any, Protocol
from urllib.parse import quote

HUGGINGFACE_PROVIDER_MANIFEST = provider_manifest(
    "huggingface", "HuggingFaceSearchProvider", ["huggingface.co"]
)


HUGGINGFACE_REST_SPEC = RestJsonProviderSpec(
    provider_id="huggingface",
    adapter_id="huggingface-search",
    host="huggingface.co",
    operation=HttpOperation(method="GET", endpoint="/api/papers/search"),
    request_mapping=SearchRequestMapping(query_field="query", limit_field="top_n"),
    response_mapping=SearchResponseMapping(
        source_field="source",
        items_field="results",
        total_field="total_results",
        page_field="page",
        limit_field="per_page",
        item_source_field="source",
        identifier_path="raw.arxiv_id",
        identifier_pattern=r"[A-Za-z0-9._-]+",
        identifier_scheme="arxiv",
        title_path="title",
        snippet_path="abstract",
        year_path="year",
        authors_path="authors",
        author_name_path="name",
        record_url_path="source_url",
        record_host="huggingface.co",
        record_path_template="/papers/{identifier}",
    ),
    configuration_keys=("enabled",),
)


logger = logging.getLogger(__name__)

_BASE_URL = "https://huggingface.co"

_DEFAULT_RPS = 5.0

_HF_PAPERS_URL = "https://huggingface.co/papers"


class HuggingFaceClient:
    """Hugging Face Papers 免密钥检索，作品关联 arXiv，upvotes 表示社区热度。"""

    def __init__(self) -> None:
        """初始化 HuggingFace Papers 客户端。"""
        self._client = SouWenHttpClient(base_url=_BASE_URL, source_name="huggingface")
        self._limiter = TokenBucketLimiter(rate=_DEFAULT_RPS, burst=_DEFAULT_RPS)

    # ------------------------------------------------------------------
    # async context manager
    # ------------------------------------------------------------------

    async def __aenter__(self) -> HuggingFaceClient:
        await self._client.__aenter__()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: Any,
    ) -> None:
        await self._client.__aexit__(exc_type, exc_val, exc_tb)

    # ------------------------------------------------------------------
    # 内部工具
    # ------------------------------------------------------------------

    @staticmethod
    def _parse_paper(item: dict) -> PaperResult:
        """从搜索结果的 paper 对象读取 arXiv ID、摘要、作者及热度。"""
        try:
            paper = item.get("paper", item)

            arxiv_id: str = paper.get("id", "")
            title: str = paper.get("title", "")
            summary: str = paper.get("summary", "")
            upvotes: int = paper.get("upvotes", 0)

            # 作者解析：API 返回 [{"name": "..."}, ...]
            authors: list[Author] = []
            for author_item in paper.get("authors", []):
                name = (
                    author_item.get("name", "")
                    if isinstance(author_item, dict)
                    else str(author_item)
                )
                if name:
                    authors.append(Author(name=name))

            # 构建 URL
            source_url = f"{_HF_PAPERS_URL}/{arxiv_id}" if arxiv_id else _HF_PAPERS_URL
            pdf_url = f"https://arxiv.org/pdf/{arxiv_id}" if arxiv_id else None

            # 发表日期（HF API 提供 publishedAt 字段，格式 YYYY-MM-DDTHH:MM:SS.sssZ）
            published_at: str | None = paper.get("publishedAt")
            pub_date: str | None = None
            year: int | None = None
            if published_at:
                pub_date = published_at[:10]  # 取 YYYY-MM-DD
                try:
                    year = int(published_at[:4])
                except ValueError:
                    pass

            return PaperResult(
                title=title,
                authors=authors,
                abstract=summary,
                doi=None,
                year=year,
                publication_date=pub_date,
                source="huggingface",
                source_url=source_url,
                pdf_url=pdf_url,
                citation_count=None,  # HF 不提供引用数
                raw={
                    "arxiv_id": arxiv_id,
                    "upvotes": upvotes,
                },
            )
        except Exception as exc:
            raise ParseError(f"解析 HuggingFace paper 失败: {exc}") from exc

    # ------------------------------------------------------------------
    # 公开方法
    # ------------------------------------------------------------------

    async def search(
        self,
        query: str,
        top_n: int = 10,
    ) -> SearchResponse:
        """支持自然语言或关键词查询，建议单次取回不超过 50 条。"""
        await self._limiter.acquire()

        # HuggingFace 搜索端点：/api/papers/search?q=<query>
        encoded_query = quote(query, safe="")
        resp = await self._client.get(f"/api/papers/search?q={encoded_query}")
        data = resp.json()

        # API 返回列表，每项含 paper 子键
        if not isinstance(data, list):
            logger.warning("HuggingFace API 返回非预期格式: %s", type(data).__name__)
            data = []

        results: list[PaperResult] = []
        for item in data[:top_n]:
            try:
                results.append(self._parse_paper(item))
            except ParseError as exc:
                logger.debug("跳过解析失败的论文: %s", exc)

        return SearchResponse(
            query=query,
            total_results=len(results),
            page=1,
            per_page=top_n,
            results=results,
            source="huggingface",
        )


class HuggingFaceClientProtocol(Protocol):
    async def search(self, query: str, top_n: int = 10) -> Any: ...
    async def close(self) -> None: ...


class HuggingFaceSearchProvider(RestJsonSearchProvider):
    def __init__(self, client: HuggingFaceClientProtocol, *, enabled: bool = True) -> None:
        super().__init__(client, HUGGINGFACE_REST_SPEC, enabled=enabled)


def build_provider(
    configuration: Mapping[str, object],
    secrets: Mapping[str, str],
    config: SouWenConfig,
    reviewed_proxy: str | None,
) -> Any:
    del secrets, config, reviewed_proxy  # 零 Key、无通道覆盖
    return HuggingFaceSearchProvider(
        HuggingFaceClient(),
        enabled=bool(configuration["enabled"]),
    )


MANIFEST = HUGGINGFACE_PROVIDER_MANIFEST
SPEC = HUGGINGFACE_REST_SPEC
PROVIDER_TYPE = HuggingFaceSearchProvider


__all__ = ["MANIFEST", "PROVIDER_TYPE", "SPEC", "build_provider"]
