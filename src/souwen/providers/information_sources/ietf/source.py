"""按标题、RFC 编号或草案名查 IETF Datatracker，返回可直接读取的原文。"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from souwen.common_runtime.channel_overrides import without_source_channel_overrides
from souwen.common_runtime.provider_support.http_client import SouWenHttpClient
from souwen.config import SouWenConfig
from souwen.platform.provider_spec import (
    ClientSearchProvider,
    ClientSearchProviderSpec,
    ClientSearchSpec,
    ClientTransportDeclaration,
    HttpOperation,
    search_manifest,
)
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

_HOST = "datatracker.ietf.org"
_ORIGIN = f"https://{_HOST}"
_PATH = "/api/v1/doc/document/"
_DOCS = _ORIGIN + _PATH
_COUNT = _DOCS + "?format=json&limit=1&type__slug"
_TYPES = "draft,rfc"
_DRAFT = re.compile(r"draft-[a-z0-9][a-z0-9._-]{0,235}")
MANIFEST = search_manifest("ietf", "IetfSearchProvider", [_HOST], max_egress="proxy")
SPEC = ClientSearchProviderSpec(
    provider_id="ietf",
    adapter_id="ietf-search",
    domain="paper",
    adapter_reason="Datatracker assigns different text archives and identifiers to RFCs and drafts",
    transport=ClientTransportDeclaration(
        host=_HOST, protocol="json", operations=(HttpOperation(method="GET", endpoint=_PATH),)
    ),
    configuration_keys=("enabled",),
)
SOURCE_METRICS = SourceMetrics(
    query=QueryMetric("documents", _DOCS, "meta.total_count"),
    corpus=CorpusMetric("documents", _COUNT + "__in=draft%2Crfc", "meta.total_count"),
    breakdown=(
        CorpusMetric("RFCs", _COUNT + "=rfc", "meta.total_count"),
        CorpusMetric("drafts", _COUNT + "=draft", "meta.total_count"),
        CorpusMetric(
            "draft revisions",
            _ORIGIN + "/api/v1/doc/newrevisiondocevent/?format=json&limit=1&doc__type__slug=draft",
            "meta.total_count",
        ),
    ),
)


class IetfClient(SouWenHttpClient):
    async def search(self, query: str, limit: int) -> dict:
        query = query.strip()
        params = {"format": "json", "limit": str(limit), "type__slug__in": _TYPES}
        if match := re.fullmatch(r"rfc[ -]?([0-9]{1,6})", query, re.I):
            params["name"] = f"rfc{int(match[1])}"
        elif _DRAFT.fullmatch(query.lower()):
            params["name"] = query.lower()
        else:
            params["title__icontains"] = query
        return (await self.get(_PATH, params=params)).json()


async def _invoke(client: IetfClient, request: SearchRequest, limit: int) -> Any:
    return await client.search(request.query, limit)


def _item(row: dict, rank: int) -> SearchItem:
    name, title, kind = row.get("name"), row.get("title"), row.get("type")
    if not isinstance(name, str) or not isinstance(title, str) or not title.strip():
        raise ValueError("invalid IETF document")
    if kind == "/api/v1/name/doctypename/rfc/" and re.fullmatch(r"rfc[0-9]{1,6}", name):
        url = f"https://www.rfc-editor.org/rfc/{name}.txt"
        resource = "rfc"
    elif kind == "/api/v1/name/doctypename/draft/" and _DRAFT.fullmatch(name):
        rev = row.get("rev")
        url = (
            f"https://www.ietf.org/archive/id/{name}-{rev}.txt"
            if isinstance(rev, str) and re.fullmatch(r"[0-9]{2,3}", rev)
            else f"{_ORIGIN}/doc/{name}/"
        )
        resource = "internet-draft"
    else:
        raise ValueError("invalid IETF identifier")
    abstract = row.get("abstract")
    return SearchItem(
        id=f"ietf:{name}",
        title=f"{name} · {title.strip()}"[:2048],
        url=url,
        snippet=abstract[:2000] if isinstance(abstract, str) else None,
        rank=rank,
        provenance=(Provenance(provider="ietf", attempt=1, outcome="success"),),
        attributes=SearchAttributes(
            identifiers=(SearchIdentifier(scheme="ietf", value=name),),
            resource_type=resource,
            open_access=True,
        ),
    )


def _project(response: Any, limit: int, context: RequestContext) -> SearchPage:
    rows = response.get("objects")
    total = reported_count(response.get("meta", {}).get("total_count"))
    if not isinstance(rows, list) or len(rows) > limit or (total is not None and total < len(rows)):
        raise ValueError("invalid IETF response")
    return SearchPage(
        items=tuple(_item(row, rank) for rank, row in enumerate(rows, 1)),
        page=PageInfo(limit=limit, total=total),
        meta=SearchMeta(requested=("ietf",), succeeded=("ietf",)),
        context=context,
    )


class IetfSearchProvider(ClientSearchProvider):
    matches = {"rfc": _invoke}

    def __init__(self, client: IetfClient, *, enabled: bool = True):
        super().__init__(
            client, ClientSearchSpec("ietf", "paper", _invoke, _project), enabled=enabled
        )


PROVIDER_TYPE = IetfSearchProvider


def build_provider(
    configuration: Mapping[str, object],
    secrets: Mapping[str, str],
    config: SouWenConfig,
    reviewed_proxy: str | None,
) -> IetfSearchProvider:
    with without_source_channel_overrides(
        proxy=reviewed_proxy, timeout_seconds=config.timeout, max_retries=config.max_retries
    ):
        client = IetfClient(base_url=_ORIGIN, source_name="ietf", follow_redirects=False)
    return IetfSearchProvider(client, enabled=bool(configuration["enabled"]))
