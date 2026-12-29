"""Crossref 论文检索、标识符与计数。"""

from __future__ import annotations

import logging
import re
from collections.abc import Sequence, Mapping
from souwen.common_runtime.provider_support.exceptions import NotFoundError, ParseError
from souwen.common_runtime.provider_support.http_client import SouWenHttpClient
from souwen.common_runtime.provider_support.rate_limiter import TokenBucketLimiter
from souwen.config import get_config, SouWenConfig
from souwen.platform.provider_spec import (
    ClientSearchProviderSpec,
    ClientTransportDeclaration,
    ClientSearchProvider,
    ClientSearchSpec,
)
from souwen.platform.provider_spec.models import HttpOperation
from souwen.platform.provider_spi import (
    PageInfo,
    Provenance,
    RequestContext,
    SearchAttributes,
    SearchIdentifier,
    SearchItem,
    SearchMeta,
    SearchPage,
    SearchRequest,
)
from souwen.providers.runtime_clients.metrics import (
    CorpusMetric,
    QueryMetric,
    SourceMetrics,
    reported_count,
)
from souwen.providers.runtime_clients.models import Author, PaperResult, SearchResponse
from typing import Any, Protocol


from souwen.platform.provider_spec import search_manifest


SOURCE_METRICS = SourceMetrics(
    query=QueryMetric("works", "https://api.crossref.org/works", "message.total-results"),
    corpus=CorpusMetric("works", "https://api.crossref.org/works?rows=0", "message.total-results"),
)

CROSSREF_PROVIDER_MANIFEST = search_manifest(
    "crossref", "CrossrefSearchProvider", ["api.crossref.org"]
)


CROSSREF_PROVIDER_SPEC = ClientSearchProviderSpec(
    provider_id="crossref",
    adapter_id="crossref-search",
    review_status="reviewed_adapter",
    adapter_reason="existing free-form filters and DOI-only canonical identity require custom projection",
    transport=ClientTransportDeclaration(
        scheme="https",
        host="api.crossref.org",
        base_path="/",
        protocol="json",
        operations=(HttpOperation(method="GET", endpoint="/works"),),
    ),
    configuration_keys=("enabled",),
)


logger = logging.getLogger(__name__)

_BASE_URL = "https://api.crossref.org"

_DEFAULT_RPS = 10.0


class CrossrefClient:
    """Crossref 论文元数据客户端。

    Attributes:
        mailto: 用于进入 polite pool 的邮箱地址。
    """

    def __init__(self, mailto: str | None = None) -> None:
        """初始化 Crossref 客户端。

        Args:
            mailto: 联系邮箱。未提供时从全局配置读取。
        """
        cfg = get_config()
        self.mailto: str | None = mailto or cfg.resolve_api_key("crossref", "crossref_mailto")

        headers: dict[str, str] = {
            "User-Agent": f"SouWen/1.0 (mailto:{self.mailto})" if self.mailto else "SouWen/1.0",
        }

        self._client = SouWenHttpClient(base_url=_BASE_URL, headers=headers, source_name="crossref")
        self._limiter = TokenBucketLimiter(rate=_DEFAULT_RPS, burst=_DEFAULT_RPS)

    # ------------------------------------------------------------------
    # async context manager
    # ------------------------------------------------------------------

    async def __aenter__(self) -> CrossrefClient:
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
    def _extract_publication_date(
        item: dict[str, Any],
    ) -> tuple[int | None, str | None, str | None, int | None]:
        """分别保留发表年、日期、精度及旧紧凑结果使用的创建年。"""
        fallback = None
        for key in ("published-print", "published-online", "published", "issued", "created"):
            if item.get(key) is None:
                continue
            parts = item[key].get("date-parts")
            if not parts or not parts[0]:
                continue
            numbers = []
            for part in parts[0][:3]:
                try:
                    numbers.append(int(part))
                except (TypeError, ValueError):
                    break
            if not numbers:
                continue
            if key == "created":
                return fallback or (None, None, None, numbers[0])
            raw = f"{numbers[0]:04d}" + "".join(f"-{n:02d}" for n in numbers[1:])
            candidate = numbers[0], raw, ("year", "month", "day")[len(numbers) - 1], None
            if SearchAttributes.publication_precision(raw):
                return candidate
            # 月日无效时继续找有效发表日期，找不到仍保留原有年份和校验规则。
            fallback = fallback or candidate
        return fallback or (None, None, None, None)

    @staticmethod
    def _parse_item(item: dict[str, Any]) -> PaperResult:
        """将 Crossref 作品转为论文记录，关键字段格式异常时抛出 ParseError。"""
        try:
            # 提取标题（Crossref 返回标题为列表）
            titles: list[str] = item.get("title", [])
            title = titles[0] if titles else ""

            # 提取作者列表及其机构信息
            authors: list[Author] = []
            for a in item.get("author", []):
                # 作者名称由 given（名）和 family（姓）组成
                name_parts = [a.get("given", ""), a.get("family", "")]
                full_name = " ".join(p for p in name_parts if p).strip()
                # 提取所有关联机构
                affiliations = [
                    aff.get("name", "") for aff in a.get("affiliation", []) if aff.get("name")
                ]
                if full_name:
                    authors.append(
                        Author(
                            name=full_name,
                            affiliation="; ".join(affiliations) if affiliations else None,
                        )
                    )

            # 提取摘要（部分记录可能含 JATS XML 标签，需清理）
            abstract_raw: str = item.get("abstract", "")
            # 简单去除常见的 JATS 标签
            abstract = abstract_raw
            for tag in ("<jats:p>", "</jats:p>", "<jats:title>", "</jats:title>"):
                abstract = abstract.replace(tag, "")
            abstract = abstract.strip()

            # 提取发表日期及年份
            year, raw_pub_date, date_precision, legacy_year = (
                CrossrefClient._extract_publication_date(item)
            )

            # 提取 DOI
            doi: str | None = item.get("DOI")

            # 提取 PDF 下载链接
            links = item.get("link", [])
            pdf_url: str | None = None
            for link in links:
                if link.get("content-type") == "application/pdf":
                    pdf_url = link.get("URL")
                    break

            # 提取期刊名称（container-title 是列表）
            container_title = (item.get("container-title") or [None])[0]

            return PaperResult(
                title=title,
                authors=authors,
                abstract=abstract,
                doi=doi,
                year=year,
                publication_date=raw_pub_date,
                source="crossref",
                source_url=f"https://doi.org/{doi}" if doi else "",
                pdf_url=pdf_url,
                citation_count=item.get("is-referenced-by-count"),
                journal=container_title,
                raw={
                    "type": item.get("type"),
                    "container_title": (item.get("container-title") or [None])[0],
                    "issn": item.get("ISSN"),
                    "publisher": item.get("publisher"),
                    "language": item.get("language"),
                    "subject": item.get("subject"),
                    "publication_date_raw": raw_pub_date,
                    "legacy_year": legacy_year,
                    "publication_date_precision": date_precision,
                },
            )
        except Exception as exc:
            raise ParseError(f"解析 Crossref item 失败: {exc}") from exc

    # ------------------------------------------------------------------
    # 公开方法
    # ------------------------------------------------------------------

    async def search(
        self,
        query: str,
        filters: dict[str, str] | None = None,
        sort: str | None = None,
        rows: int = 10,
        offset: int = 0,
    ) -> SearchResponse:
        """按 Crossref filter 和排序参数检索。offset 按条计，单页最多 1000 条。"""
        await self._limiter.acquire()

        params: dict[str, str | int] = {
            "query": query,
            "rows": min(rows, 1000),
            "offset": offset,
        }
        if self.mailto:
            params["mailto"] = self.mailto
        if filters:
            filter_parts = [f"{k}:{v}" for k, v in filters.items()]
            params["filter"] = ",".join(filter_parts)
        if sort:
            params["sort"] = sort

        resp = await self._client.get("/works", params=params)
        data: dict[str, Any] = resp.json()
        message = data.get("message") if isinstance(data, dict) else None
        if not isinstance(message, dict) or not isinstance(message.get("items"), list):
            raise ParseError("Crossref 未返回有效的论文列表")

        results: list[PaperResult] = []
        for item in message["items"]:
            try:
                results.append(self._parse_item(item))
            except ParseError as exc:
                logger.warning(
                    "Crossref item parse failure: %s (doi=%s, title=%s)",
                    exc,
                    item.get("DOI"),
                    (item.get("title") or [None])[0],
                )

        return SearchResponse(
            query=query,
            total_results=reported_count(message.get("total-results")),
            dropped_records=len(message["items"]) - len(results),
            page=(offset // rows) + 1 if rows else 1,
            per_page=rows,
            results=results,
            source="crossref",
        )

    async def get_by_doi(self, doi: str) -> PaperResult:
        """按 DOI 查询论文，找不到时抛出 NotFoundError。"""
        await self._limiter.acquire()

        params: dict[str, str] = {}
        if self.mailto:
            params["mailto"] = self.mailto

        resp = await self._client.get(f"/works/{doi}", params=params)

        if resp.status_code == 404:
            raise NotFoundError(f"Crossref 未找到 DOI: {doi}")

        data: dict[str, Any] = resp.json()
        return self._parse_item(data.get("message", {}))


_DOI = re.compile(r"^10\.\d{4,9}/\S+$", re.I)


class CrossrefClientProtocol(Protocol):
    async def search(self, query: str, rows: int = 10, offset: int = 0) -> Any: ...


class CrossrefSearchProvider(ClientSearchProvider):
    def __init__(self, client: CrossrefClientProtocol, *, enabled: bool = True) -> None:
        super().__init__(client, _SPEC, enabled=enabled)


async def _invoke(client: Any, request: SearchRequest, limit: int) -> Any:
    return await client.search(request.query, rows=limit, offset=0)


def _project(response: Any, limit: int, context: RequestContext) -> SearchPage:
    results = getattr(response, "results", None)
    total = getattr(response, "total_results", None)
    if (
        getattr(response, "source", None) != "crossref"
        or getattr(response, "page", None) != 1
        or getattr(response, "per_page", None) != limit
        or not isinstance(results, Sequence)
        or isinstance(results, (str, bytes))
        or (total is not None and (reported_count(total) is None or total < len(results)))
        or len(results) > limit
    ):
        raise ValueError("invalid Crossref response")
    return SearchPage(
        items=tuple(_item(paper, index) for index, paper in enumerate(results, 1)),
        page=PageInfo(limit=limit, total=total),
        dropped_records=getattr(response, "dropped_records", 0),
        meta=SearchMeta(requested=("crossref",), succeeded=("crossref",)),
        context=context,
    )


def _item(paper: Any, rank: int) -> SearchItem:
    doi = getattr(paper, "doi", None)
    if (
        getattr(paper, "source", None) != "crossref"
        or not isinstance(doi, str)
        or _DOI.fullmatch(doi) is None
        or getattr(paper, "source_url", None) != f"https://doi.org/{doi}"
        or not isinstance(getattr(paper, "title", None), str)
        or not paper.title.strip()
    ):
        raise ValueError("invalid Crossref identifier")
    language = paper.raw.get("language")
    publisher = paper.raw.get("publisher")
    return SearchItem(
        id=f"doi:{doi.lower()}",
        legacy_year=paper.raw.get("legacy_year"),
        title=paper.title.strip(),
        url=paper.source_url,
        snippet=paper.abstract,
        rank=rank,
        provenance=(Provenance(provider="crossref", attempt=1, outcome="success"),),
        attributes=SearchAttributes(
            year=paper.year,
            authors=tuple(author.name for author in paper.authors),
            identifiers=(SearchIdentifier(scheme="doi", value=doi),),
            resource_type=paper.raw.get("type"),
            citation_count=paper.citation_count,
            journal=getattr(paper, "journal", None),
            publisher=publisher.strip()[:512] or None if isinstance(publisher, str) else None,
            published_date=paper.raw.get("publication_date_raw"),
            language=language if isinstance(language, str) and 2 <= len(language) <= 35 else None,
        ),
    )


_SPEC = ClientSearchSpec("crossref", "paper", _invoke, _project)


def build_provider(
    configuration: Mapping[str, object],
    secrets: Mapping[str, str],
    config: SouWenConfig,
    reviewed_proxy: str | None,
) -> Any:
    del secrets, config, reviewed_proxy  # 零 Key、无通道覆盖
    return CrossrefSearchProvider(
        CrossrefClient(),
        enabled=bool(configuration["enabled"]),
    )


MANIFEST = CROSSREF_PROVIDER_MANIFEST
SPEC = CROSSREF_PROVIDER_SPEC
PROVIDER_TYPE = CrossrefSearchProvider


__all__ = ["MANIFEST", "PROVIDER_TYPE", "SPEC", "build_provider"]
