"""在 Bing 新闻的 RSS 结果中读取报道原始链接。"""

from __future__ import annotations

from urllib.parse import parse_qs, urlsplit

from souwen.common_runtime.channel_overrides import without_source_channel_overrides
from souwen.platform.provider_spec import (
    HttpOperation,
    ScraperSearchProvider,
    client_scraper_spec,
    scraper_search_manifest,
)
from souwen.providers.runtime_clients.models import WebSearchResponse
from souwen.providers.runtime_clients.web.news_rss import NewsRSSClient

MANIFEST = scraper_search_manifest("bing_news", "BingNewsSearchProvider", ["www.bing.com"])
SPEC = client_scraper_spec(
    "bing_news",
    "news",
    "www.bing.com",
    "xml",
    (HttpOperation(method="GET", endpoint="/news/search"),),
)


def _article_url(link: str) -> str:
    parsed = urlsplit(link)
    if parsed.hostname not in {"www.bing.com", "bing.com"}:
        return link
    if parsed.path.lower() != "/news/apiclick.aspx":
        raise ValueError("缺少报道链接")
    targets = parse_qs(parsed.query, keep_blank_values=True, max_num_fields=64).get("url", [])
    if len(targets) != 1:
        raise ValueError("报道链接缺失或不唯一")
    return targets[0]


class BingNewsClient(NewsRSSClient):
    ENGINE_NAME = MANIFEST.id
    BASE_URL = "https://www.bing.com/news/search"

    async def search(self, query: str, max_results: int = 8) -> WebSearchResponse:
        return await self._read_feed(query, {"format": "rss"}, max_results, _article_url)


class BingNewsSearchProvider(ScraperSearchProvider):
    def __init__(self, client, *, enabled=True):
        super().__init__(client, provider_id=MANIFEST.id, domain=SPEC.domain, enabled=enabled)


PROVIDER_TYPE = BingNewsSearchProvider


def build_provider(configuration, secrets, config, reviewed_proxy):
    with without_source_channel_overrides(
        proxy=reviewed_proxy, timeout_seconds=config.timeout, max_retries=config.max_retries
    ):
        client = BingNewsClient(min_delay=0.8, max_delay=1.5, follow_redirects=False)
    return BingNewsSearchProvider(client, enabled=configuration["enabled"])
