"""按查询语言检索 Google 新闻 RSS，保留媒体名称、发布日期与订阅源提供的链接。"""

from __future__ import annotations

import re
from datetime import timezone
from email.utils import parsedate_to_datetime
from xml.etree.ElementTree import ParseError

from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException

from souwen.common_runtime.channel_overrides import without_source_channel_overrides
from souwen.common_runtime.provider_support.scraper.base import BaseScraper
from souwen.common_runtime.transport.errors import SourceUnavailableError
from souwen.platform.provider_spec import (
    HttpOperation,
    ScraperSearchProvider,
    client_scraper_spec,
    scraper_search_manifest,
)
from souwen.platform.provider_spec.search_scraper import canonical_public_url
from souwen.providers.runtime_clients.models import WebSearchResponse, WebSearchResult

MANIFEST = scraper_search_manifest("google_news", "GoogleNewsSearchProvider", ["news.google.com"])
SPEC = client_scraper_spec(
    "google_news",
    "news",
    "news.google.com",
    "xml",
    (HttpOperation(method="GET", endpoint="/rss/search"),),
)


def _parse_feed(body: bytes, limit: int) -> list[WebSearchResult]:
    try:
        root = ElementTree.fromstring(body, forbid_dtd=True)
        channel = root.find("channel") if root.tag == "rss" else None
    except (DefusedXmlException, ParseError, LookupError, ValueError) as exc:
        raise SourceUnavailableError("无法解析新闻订阅源") from exc
    if channel is None:
        raise SourceUnavailableError("新闻订阅源缺少频道")
    seen = set()
    results = []
    for item in channel.findall("item"):
        title = (item.findtext("title") or "").strip()
        publisher = (item.findtext("source") or "").strip()
        try:
            url = canonical_public_url(item.findtext("link"))
        except ValueError:
            continue
        if not title or url in seen:
            continue
        seen.add(url)
        try:
            date = parsedate_to_datetime(item.findtext("pubDate") or "")
            published = date.astimezone(timezone.utc).date().isoformat() if date.tzinfo else ""
        except (TypeError, ValueError, OverflowError):
            published = ""
        results.append(
            WebSearchResult(
                source=MANIFEST.id,
                engine=MANIFEST.id,
                title=title[:2048],
                url=url,
                snippet=" | ".join(filter(None, (publisher[:200], published))),
            )
        )
        if len(results) >= limit:
            break
    if not results and channel.find("item") is not None:
        raise SourceUnavailableError("新闻订阅源未提供有效条目")
    return results


class GoogleNewsClient(BaseScraper):
    ENGINE_NAME = MANIFEST.id
    BASE_URL = "https://news.google.com/rss/search"

    def _validate_search_response(self, response) -> None:
        # 状态码正常的验证页不应使出口被记为可用。
        if response.status_code != 200 or b"<rss" not in response.content[:1024]:
            raise SourceUnavailableError("新闻订阅源未返回 RSS")

    async def search(self, query: str, max_results: int = 8) -> WebSearchResponse:
        chinese = re.search(r"[\u3400-\u9fff]", query)
        locale = (
            {"hl": "zh-CN", "gl": "CN", "ceid": "CN:zh-Hans"}
            if chinese
            else {"hl": "en-US", "gl": "US", "ceid": "US:en"}
        )
        response = await self._fetch(self.BASE_URL, params={"q": query, **locale})
        if response.status_code != 200:
            raise SourceUnavailableError("新闻订阅源暂时不可用")
        results = _parse_feed(response.content, max_results)
        return WebSearchResponse(
            query=query, source=MANIFEST.id, results=results, total_results=len(results)
        )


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
