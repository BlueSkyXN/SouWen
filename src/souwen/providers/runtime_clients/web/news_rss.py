"""RSS 新闻源共用的频道校验、文章去重和日期处理。"""

from __future__ import annotations

from collections.abc import Callable
from datetime import timezone
from email.utils import parsedate_to_datetime
from xml.etree.ElementTree import ParseError

from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException

from souwen.common_runtime.provider_support.scraper.base import BaseScraper
from souwen.common_runtime.transport.errors import SourceUnavailableError
from souwen.platform.provider_spec.search_scraper import canonical_public_url
from souwen.platform.provider_spi import SearchMetadata
from souwen.providers.runtime_clients.models import WebSearchResponse, WebSearchResult


def parse_feed(
    body: bytes,
    limit: int,
    source: str,
    unwrap: Callable[[str], str] | None = None,
) -> list[WebSearchResult]:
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
        publisher = (item.findtext("source") or item.findtext("{*}Source") or "").strip()
        try:
            url = canonical_public_url(item.findtext("link"))
            if unwrap is not None:
                url = canonical_public_url(unwrap(url))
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
                source=source,
                engine=source,
                title=title[:2048],
                url=url,
                snippet=" | ".join(filter(None, (publisher[:200], published))),
                metadata=SearchMetadata(
                    publisher=publisher[:200] or None, published_date=published or None
                ),
            )
        )
        if len(results) >= limit:
            break
    if not results and channel.find("item") is not None:
        raise SourceUnavailableError("新闻订阅源未提供有效条目")
    return results


class NewsRSSClient(BaseScraper):
    def _validate_search_response(self, response) -> None:
        if response.status_code != 200 or b"<rss" not in response.content[:1024]:
            raise SourceUnavailableError("新闻订阅源未返回 RSS")

    async def _read_feed(
        self,
        query: str,
        params: dict[str, str],
        limit: int,
        unwrap: Callable[[str], str] | None = None,
    ) -> WebSearchResponse:
        response = await self._fetch(self.BASE_URL, params={"q": query, **params})
        self._validate_search_response(response)
        results = parse_feed(response.content, limit, self.ENGINE_NAME, unwrap)
        return WebSearchResponse(
            query=query, source=self.ENGINE_NAME, results=results, total_results=len(results)
        )
