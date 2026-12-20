"""Yahoo! JAPAN的公开网页搜索，提取自然结果的原始网址。"""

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
    "yahoo_japan", "YahooJapanSearchProvider", ["search.yahoo.co.jp"], max_egress="browser"
)
SPEC = client_scraper_spec(
    MANIFEST.id,
    "web",
    "search.yahoo.co.jp",
    "html",
    (HttpOperation(method="GET", endpoint="/search"),),
)


class YahooJapanClient(OrganicSearchClient):
    ENGINE_NAME = MANIFEST.id
    BASE_URL = "https://search.yahoo.co.jp/search"
    QUERY_KEY = "p"

    def records(self, doc):
        for card in doc.select(".sw-Card.Algo"):
            link = card.select_one("a.sw-Card__titleInner[href]")
            if link:
                yield (
                    clean_text(link.select_one("h3")),
                    link["href"],
                    clean_text(card.select_one(".sw-Card__summary")),
                )


class YahooJapanSearchProvider(ScraperSearchProvider):
    def __init__(self, client, *, enabled=True):
        super().__init__(client, provider_id=MANIFEST.id, domain=SPEC.domain, enabled=enabled)


PROVIDER_TYPE = YahooJapanSearchProvider


def build_provider(configuration, secrets, config, reviewed_proxy):
    with without_source_channel_overrides(
        proxy=reviewed_proxy, timeout_seconds=config.timeout, max_retries=config.max_retries
    ):
        client = YahooJapanClient(min_delay=1.0, max_delay=1.8, follow_redirects=False)
    return PROVIDER_TYPE(client, enabled=configuration["enabled"])
