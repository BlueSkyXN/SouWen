"""学术来源通用的客户端生命周期、编号读取和单页校验。"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from souwen.common_runtime.provider_support.exceptions import NotFoundError
from souwen.common_runtime.provider_support.http_client import SouWenHttpClient
from souwen.platform.provider_spi import (
    PageInfo,
    RequestContext,
    SearchItem,
    SearchMeta,
    SearchPage,
    SearchRequest,
)
from .metrics import reported_count
from .models import SearchResponse


class PaperClient:
    _client: SouWenHttpClient

    async def __aenter__(self):
        await self._client.__aenter__()
        return self

    async def __aexit__(self, *args: Any) -> None:
        await self._client.__aexit__(*args)


async def doi_page(
    provider: str, client: Any, request: SearchRequest, limit: int
) -> SearchResponse:
    """详情未找到时交付正常空页。详情接口没有报告检索总数。"""
    try:
        records = [await client.get_by_doi(request.query)]
    except NotFoundError:
        records = []
    return SearchResponse(query=request.query, source=provider, results=records, per_page=limit)


def paper_page(
    provider: str,
    project: Callable[[Any, int], SearchItem],
    *,
    relation: bool = False,
    max_rows: int | None = None,
):
    """在来源内转换条目，在此统一检查所属来源、第一页和数量。"""

    def convert(response: Any, limit: int, context: RequestContext) -> SearchPage:
        rows = getattr(response, "results", None)
        total = getattr(response, "total_results", None)
        if (
            getattr(response, "source", None) != provider
            or getattr(response, "page", None) != 1
            or getattr(response, "per_page", None) != limit
            or not isinstance(rows, Sequence)
            or isinstance(rows, (str, bytes))
            or len(rows) > (limit if max_rows is None else max_rows)
            or (total is not None and (reported_count(total) is None or total < len(rows)))
        ):
            raise ValueError(f"invalid {provider} response")
        return SearchPage(
            items=tuple(project(item, rank) for rank, item in enumerate(rows, 1)),
            page=PageInfo(
                limit=limit,
                total=total,
                total_relation=getattr(response, "total_relation", None)
                if relation and total is not None
                else None,
            ),
            dropped_records=getattr(response, "dropped_records", 0),
            meta=SearchMeta(requested=(provider,), succeeded=(provider,)),
            context=context,
        )

    return convert
