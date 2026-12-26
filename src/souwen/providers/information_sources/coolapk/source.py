"""酷安社区检索。"""

from __future__ import annotations

from collections.abc import Mapping
from souwen.common_runtime.channel_overrides import without_source_channel_overrides
from souwen.config import SouWenConfig
from souwen.platform.provider_spec import (
    ClientSearchProviderSpec,
    ClientTransportDeclaration,
    CnScraperBinding,
    CnScraperSearchProvider,
    provider_manifest,
)
from souwen.platform.provider_spec.models import HttpOperation
from souwen.providers.runtime_clients.web._ddg_site_search import DdgSiteSearchClient
from souwen.providers.runtime_clients.web.duckduckgo import DuckDuckGoClient
from typing import Any, Protocol

COOLAPK_PROVIDER_MANIFEST = provider_manifest(
    "coolapk", "CoolapkSearchProvider", ["html.duckduckgo.com"], max_egress="browser"
)
COOLAPK_PROVIDER_SPEC = ClientSearchProviderSpec(
    provider_id="coolapk",
    adapter_id="coolapk-search",
    domain="community",
    adapter_reason="DDG HTML site-search and canonical URL identity require a bridge",
    transport=ClientTransportDeclaration(
        host="html.duckduckgo.com",
        protocol="html",
        operations=(HttpOperation(method="POST", endpoint="/html/"),),
    ),
    configuration_keys=("enabled",),
)


class CoolapkClient(DdgSiteSearchClient):
    ENGINE_NAME = "coolapk"
    SITE_DOMAIN = "coolapk.com"
    SOURCE_TYPE = "coolapk"


_BINDING = CnScraperBinding("coolapk", "community", result_host="coolapk.com")


class CoolapkClientProtocol(Protocol):
    async def search(self, query: str, max_results: int = 20) -> Any: ...
    async def close(self) -> None: ...


class CoolapkSearchProvider(CnScraperSearchProvider):
    def __init__(self, client: CoolapkClientProtocol, *, enabled: bool = True) -> None:
        super().__init__(client, _BINDING, enabled=enabled)


def create_coolapk_client() -> Any:
    from souwen.providers.runtime_clients.web.coolapk import CoolapkClient

    return CoolapkClient()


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
        client = CoolapkClient(follow_redirects=False)
        client._ddg_client = DuckDuckGoClient()
    return CoolapkSearchProvider(
        _RuntimeClientAdapter(client),
        enabled=bool(configuration["enabled"]),
    )


MANIFEST = COOLAPK_PROVIDER_MANIFEST
SPEC = COOLAPK_PROVIDER_SPEC
PROVIDER_TYPE = CoolapkSearchProvider


__all__ = ["MANIFEST", "PROVIDER_TYPE", "SPEC", "build_provider"]
