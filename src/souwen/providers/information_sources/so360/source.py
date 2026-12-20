"""360 搜索的公开网页搜索，提取自然结果的原始网址。"""

from __future__ import annotations

from souwen.common_runtime.channel_overrides import without_source_channel_overrides
from souwen.platform.provider_spec import (
    HttpOperation,
    ScraperSearchProvider,
    client_scraper_spec,
    scraper_search_manifest,
)
from souwen.providers.runtime_clients.web._organic import OrganicSearchClient, clean_text

MANIFEST = scraper_search_manifest(
    "so360", "So360SearchProvider", ["www.so.com"], max_egress="browser"
)
SPEC = client_scraper_spec(
    MANIFEST.id,
    "web",
    "www.so.com",
    "html",
    (HttpOperation(method="GET", endpoint="/s"),),
)


class So360Client(OrganicSearchClient):
    ENGINE_NAME = MANIFEST.id
    BASE_URL = "https://www.so.com/s"
    QUERY_KEY = "q"

    def records(self, doc):
        for card in doc.select(".res-list"):
            link = card.select_one("h3.res-title a[data-mdurl]")
            if link:
                yield (
                    clean_text(link),
                    link["data-mdurl"],
                    clean_text(card.select_one(".res-desc, .res-comm-con")),
                )


class So360SearchProvider(ScraperSearchProvider):
    def __init__(self, client, *, enabled=True):
        super().__init__(client, provider_id=MANIFEST.id, domain=SPEC.domain, enabled=enabled)


PROVIDER_TYPE = So360SearchProvider


def build_provider(configuration, secrets, config, reviewed_proxy):
    with without_source_channel_overrides(
        proxy=reviewed_proxy, timeout_seconds=config.timeout, max_retries=config.max_retries
    ):
        client = So360Client(min_delay=1.0, max_delay=1.8, follow_redirects=False)
    return PROVIDER_TYPE(client, enabled=configuration["enabled"])
