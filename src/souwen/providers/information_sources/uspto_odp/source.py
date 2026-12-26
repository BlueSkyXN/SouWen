"""USPTO 开放数据门户专利检索。"""

from __future__ import annotations

import logging
import httpx
from collections.abc import Sequence, Mapping
from datetime import date
from souwen.common_runtime.provider_support.exceptions import ConfigError, NotFoundError, ParseError
from souwen.common_runtime.provider_support.http_client import SouWenHttpClient
from souwen.common_runtime.provider_support.rate_limiter import TokenBucketLimiter
from souwen.config import get_config, SouWenConfig
from souwen.platform.provider_spec import (
    ClientSearchProviderSpec,
    ClientTransportDeclaration,
    ClientSearchProvider,
    ClientSearchSpec,
    provider_manifest,
)
from souwen.platform.provider_spec.models import AuthDeclaration, HttpOperation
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
from souwen.providers.runtime_clients.models import Applicant, PatentResult, SearchResponse
from typing import Any, Protocol
from urllib.parse import urlsplit


USPTO_ODP_PROVIDER_MANIFEST = provider_manifest(
    "uspto_odp", "UsptoOdpSearchProvider", ["data.uspto.gov"], required_secrets=("USPTO_API_KEY",)
)

USPTO_ODP_BRIDGE_SPEC = ClientSearchProviderSpec(
    provider_id="uspto_odp",
    adapter_id="uspto_odp-search",
    domain="patent",
    adapter_reason="USPTO application response compatibility parsing remains in the existing bridge",
    transport=ClientTransportDeclaration(
        host="data.uspto.gov",
        base_path="/api/v1",
        protocol="json",
        operations=(HttpOperation(method="GET", endpoint="/patent/applications"),),
    ),
    auth=AuthDeclaration(placement="header", reference="USPTO_API_KEY", field_name="X-API-Key"),
    configuration_keys=("enabled",),
)

logger = logging.getLogger(__name__)


class UsptoOdpClient:
    """通过 X-API-Key 访问 USPTO 开放数据门户的申请、转让及审判记录。"""

    BASE_URL = "https://data.uspto.gov/api/v1"

    def __init__(self, api_key: str | None = None) -> None:
        """初始化 USPTO ODP 客户端

        从配置读取 API Key，建立连接和限流控制。
        默认限流 5 req/s（保守估计，基于 5M req/week ≈ 8.3 req/s）。

        Raises:
            ConfigError: 缺少 API Key 时抛出
        """
        cfg = get_config()
        api_key = api_key or cfg.resolve_api_key("uspto_odp", "uspto_api_key")
        if not api_key:
            raise ConfigError(
                key="uspto_api_key",
                service="USPTO Open Data Portal",
                register_url="https://data.uspto.gov/",
            )
        self._api_key = api_key
        self._http = SouWenHttpClient(
            base_url=self.BASE_URL,
            headers={"X-API-Key": self._api_key},
            source_name="uspto_odp",
        )
        # 5M req/week ≈ ~8.3 req/s，保守设为 5 req/s，突发 10 req
        self._limiter = TokenBucketLimiter(rate=5.0, burst=10)

    async def __aenter__(self) -> UsptoOdpClient:
        await self._http.__aenter__()
        return self

    async def __aexit__(self, *args: Any) -> None:
        await self._http.__aexit__(*args)

    async def close(self) -> None:
        """关闭 HTTP 连接"""
        await self._http.close()

    # ------------------------------------------------------------------
    # 公开方法
    # ------------------------------------------------------------------

    async def search_applications(
        self,
        query: str,
        per_page: int = 10,
        offset: int = 0,
    ) -> SearchResponse:
        """检索专利申请，兼容 results / patents 和 recordTotalQuantity / totalCount 两套字段。"""
        await self._limiter.acquire()
        resp = await self._http.get(
            "/patent/applications",
            params={
                "q": query,
                "rows": per_page,
                "start": offset,
            },
        )
        data = self._parse_json(resp)

        # 容错处理：支持 results 或 patents 两种字段名
        results_raw = data.get("results", data.get("patents", []))
        patents = [self._to_patent_result(item) for item in results_raw]

        return SearchResponse(
            query=query,
            source="uspto_odp",
            total_results=data.get("recordTotalQuantity", data.get("totalCount")),
            results=patents,
            page=(offset // per_page) + 1 if per_page else 1,
            per_page=per_page,
        )

    async def get_transactions(
        self,
        app_number: str,
    ) -> list[dict[str, Any]]:
        """按申请号读取原始事务历史，未找到时抛出 NotFoundError。"""
        await self._limiter.acquire()
        resp = await self._http.get(
            f"/patent/applications/{app_number}/transactions",
        )
        if resp.status_code == 404:
            raise NotFoundError(f"申请 {app_number} 未找到")
        data = self._parse_json(resp)
        # 支持 transactions 或 results 两种字段名
        return data.get("transactions", data.get("results", []))

    async def get_assignments(
        self,
        patent_id: str,
    ) -> list[dict[str, Any]]:
        """按专利号查询转让、抵押及许可等原始记录。"""
        await self._limiter.acquire()
        resp = await self._http.get(
            "/patent/assignments",
            params={"patentNumber": patent_id},
        )
        data = self._parse_json(resp)
        # 支持 assignments 或 results 两种字段名
        return data.get("assignments", data.get("results", []))

    async def get_ptab_decisions(
        self,
        query: str,
    ) -> list[dict[str, Any]]:
        """按案号或关键词查询 PTAB 审判决定，保留原始记录。"""
        await self._limiter.acquire()
        resp = await self._http.get(
            "/patent/ptab",
            params={"q": query},
        )
        data = self._parse_json(resp)
        return data.get("results", [])

    async def get_office_actions(
        self,
        app_number: str,
    ) -> list[dict[str, Any]]:
        """按申请号查询原始审查意见，找不到申请时抛出 NotFoundError。"""
        await self._limiter.acquire()
        resp = await self._http.get(
            f"/patent/applications/{app_number}/office-actions",
        )
        if resp.status_code == 404:
            raise NotFoundError(f"申请 {app_number} 的审查意见未找到")
        data = self._parse_json(resp)
        # 支持 officeActions 或 results 两种字段名
        return data.get("officeActions", data.get("results", []))

    # ------------------------------------------------------------------
    # 内部方法
    # ------------------------------------------------------------------

    @staticmethod
    def _parse_json(resp: httpx.Response) -> dict[str, Any]:
        """安全解析 JSON 响应

        Raises:
            ParseError: JSON 格式错误时抛出
        """
        try:
            return resp.json()
        except Exception as exc:
            raise ParseError(f"USPTO ODP 响应 JSON 解析失败: {exc}") from exc

    @staticmethod
    def _to_patent_result(raw: dict[str, Any]) -> PatentResult:
        """将 USPTO ODP 原始数据转换为统一 PatentResult 模型

        仅在 search_applications 中使用。
        USPTO ODP 的专利号可能在多个字段中，优先级为：
        patentNumber > publicationNumber > applicationNumber

        申请人可能在 applicants 或 assignees 字段中（对象或字符串）。
        日期字段采用 ISO 8601 格式（YYYY-MM-DD）。
        """
        # 专利号优先级
        patent_id = raw.get(
            "patentNumber",
            raw.get("publicationNumber", raw.get("applicationNumber", "")),
        )
        app_number = raw.get("applicationNumber")

        # 申请人：处理字符串或对象
        applicants: list[Applicant] = []
        for a in raw.get("applicants", raw.get("assignees", [])) or []:
            name = a if isinstance(a, str) else a.get("name", "")
            country = a.get("country") if isinstance(a, dict) else None
            if name:
                applicants.append(Applicant(name=name, country=country))

        # 发明人：处理字符串或对象
        inventors: list[str] = []
        for inv in raw.get("inventors", []) or []:
            name = inv if isinstance(inv, str) else inv.get("name", "")
            if name:
                inventors.append(name)

        # 分类号：直接提取字符串列表
        ipc_codes: list[str] = [c for c in (raw.get("ipcCodes", []) or []) if isinstance(c, str)]
        cpc_codes: list[str] = [c for c in (raw.get("cpcCodes", []) or []) if isinstance(c, str)]

        return PatentResult(
            source="uspto_odp",
            title=raw.get("inventionTitle", raw.get("title", "")),
            patent_id=patent_id,
            application_number=app_number,
            publication_date=_safe_date(raw.get("publicationDate")),
            filing_date=_safe_date(raw.get("filingDate")),
            applicants=applicants,
            inventors=inventors,
            abstract=raw.get("abstract"),
            ipc_codes=ipc_codes,
            cpc_codes=cpc_codes,
            source_url=f"https://data.uspto.gov/patent/{patent_id}" if patent_id else "",
            raw=raw,
        )


def _safe_date(value: str | None) -> date | None:
    """安全解析日期字符串

    支持 ISO 8601 格式（YYYY-MM-DD），取前 10 字符处理。
    """
    if not value:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except (ValueError, TypeError):
        return None


_PROVIDER_ID = "uspto_odp"


class UsptoOdpClientProtocol(Protocol):
    async def search_applications(self, query: str, per_page: int = 10, offset: int = 0) -> Any: ...
    async def close(self) -> None: ...


class UsptoOdpSearchProvider(ClientSearchProvider):
    capability = "search"

    def __init__(self, client: UsptoOdpClientProtocol, *, enabled: bool = True) -> None:
        super().__init__(client, _BRIDGE, enabled=enabled)


async def _invoke(client: Any, request: SearchRequest, limit: int) -> Any:
    return await client.search_applications(request.query, per_page=limit, offset=0)


def _project(response: Any, limit: int, context: RequestContext) -> SearchPage:
    results, total = getattr(response, "results", None), getattr(response, "total_results", None)
    if (
        getattr(response, "source", None) != _PROVIDER_ID
        or not isinstance(results, Sequence)
        or isinstance(results, (str, bytes))
        or not isinstance(total, int)
        or isinstance(total, bool)
        or total < len(results)
        or len(results) > limit
        or getattr(response, "page", None) != 1
        or getattr(response, "per_page", None) != limit
    ):
        raise ValueError("invalid USPTO ODP response")
    return SearchPage(
        items=tuple(_item(item, rank) for rank, item in enumerate(results, 1)),
        page=PageInfo(limit=limit, next_cursor=None, total=total),
        meta=SearchMeta(requested=(_PROVIDER_ID,), succeeded=(_PROVIDER_ID,)),
        context=context,
    )


def _item(value: Any, rank: int) -> SearchItem:
    identifier = _text(getattr(value, "patent_id", None))
    if getattr(value, "source", None) != _PROVIDER_ID:
        raise ValueError("invalid USPTO patent")
    parsed = urlsplit(_text(getattr(value, "source_url", None)))
    if (
        parsed.scheme,
        parsed.hostname,
        parsed.path,
        parsed.username,
        parsed.password,
        parsed.port,
        parsed.query,
        parsed.fragment,
    ) != ("https", "data.uspto.gov", f"/patent/{identifier}", None, None, None, "", ""):
        raise ValueError("invalid USPTO ODP record URL")
    date = getattr(value, "publication_date", None)
    year = getattr(date, "year", None) if date else None
    if year is not None and (
        not isinstance(year, int) or isinstance(year, bool) or not 0 <= year <= 9999
    ):
        raise ValueError("invalid USPTO year")
    return SearchItem(
        id=f"uspto_odp:{identifier}",
        title=_text(getattr(value, "title", None)),
        url=f"https://data.uspto.gov/patent/{identifier}",
        snippet=_optional(getattr(value, "abstract", None)),
        rank=rank,
        provenance=(Provenance(provider=_PROVIDER_ID, attempt=1, outcome="success"),),
        attributes=SearchAttributes(
            published_date=getattr(value, "publication_date", None),
            year=year,
            identifiers=(SearchIdentifier(scheme="uspto_odp", value=identifier),),
            resource_type="patent",
        ),
    )


def _optional(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ValueError("invalid text")
    return value.strip()


def _text(value: Any) -> str:
    result = _optional(value)
    if result is None:
        raise ValueError("missing text")
    return result


_BRIDGE = ClientSearchSpec(_PROVIDER_ID, "patent", _invoke, _project)

assert USPTO_ODP_BRIDGE_SPEC.adapter_kind == "client_adapter"


def build_provider(
    configuration: Mapping[str, object],
    secrets: Mapping[str, str],
    config: SouWenConfig,
    reviewed_proxy: str | None,
) -> Any:
    del config, reviewed_proxy
    return UsptoOdpSearchProvider(
        UsptoOdpClient(api_key=secrets["USPTO_API_KEY"]),
        enabled=bool(configuration["enabled"]),
    )


MANIFEST = USPTO_ODP_PROVIDER_MANIFEST
SPEC = USPTO_ODP_BRIDGE_SPEC
PROVIDER_TYPE = UsptoOdpSearchProvider


__all__ = ["MANIFEST", "PROVIDER_TYPE", "SPEC", "build_provider"]
