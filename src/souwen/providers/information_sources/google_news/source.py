"""按查询语言检索 Google 新闻 RSS，保留媒体名称、发布日期与订阅源提供的链接。"""

from __future__ import annotations

import re

from souwen.common_runtime.channel_overrides import without_source_channel_overrides
from souwen.platform.provider_spec import (
    HttpOperation,
    ScraperSearchProvider,
    client_scraper_spec,
    scraper_search_manifest,
)
from souwen.providers.runtime_clients.models import WebSearchResponse, WebSearchResult
from souwen.providers.runtime_clients.web.news_rss import NewsRSSClient, parse_feed

MANIFEST = scraper_search_manifest("google_news", "GoogleNewsSearchProvider", ["news.google.com"])
SPEC = client_scraper_spec(
    "google_news",
    "news",
    "news.google.com",
    "xml",
    (HttpOperation(method="GET", endpoint="/rss/search"),),
)


def _parse_feed(body: bytes, limit: int) -> list[WebSearchResult]:
    return parse_feed(body, limit, MANIFEST.id)


class GoogleNewsClient(NewsRSSClient):
    ENGINE_NAME = MANIFEST.id
    BASE_URL = "https://news.google.com/rss/search"

    async def search(self, query: str, max_results: int = 8) -> WebSearchResponse:
        chinese = re.search(r"[\u3400-\u9fff]", query)
        locale = (
            {"hl": "zh-CN", "gl": "CN", "ceid": "CN:zh-Hans"}
            if chinese
            else {"hl": "en-US", "gl": "US", "ceid": "US:en"}
        )
        return await self._read_feed(query, locale, max_results)


class GoogleNewsSearchProvider(ScraperSearchProvider):
    def __init__(self, client, *, enabled=True):
        super().__init__(client, provider_id=MANIFEST.id, domain=SPEC.domain, enabled=enabled)


PROVIDER_TYPE = GoogleNewsSearchProvider


def build_provider(configuration, secrets, config, reviewed_proxy):
    with without_source_channel_overrides(
        proxy=reviewed_proxy, timeout_seconds=config.timeout, max_retries=config.max_retries
    ):
        client = GoogleNewsClient(min_delay=0.8, max_delay=1.5, follow_redirects=False)
    return GoogleNewsSearchProvider(client, enabled=configuration["enabled"])
