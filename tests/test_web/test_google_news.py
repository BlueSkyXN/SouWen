"""新闻订阅源解析和中英文检索参数。"""

from types import SimpleNamespace

import pytest

from souwen.common_runtime.transport.errors import SourceUnavailableError
from souwen.providers.information_sources.google_news.source import GoogleNewsClient, _parse_feed

_FEED = b"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel>
<item><title>Invalid link</title><link>file:///tmp/story</link></item>
<item><title>Research &amp; development</title>
<link>https://news.google.com/rss/articles/first?oc=5</link>
<pubDate>Fri, 11 Dec 2026 23:15:00 -0500</pubDate>
<source url="https://example.org">Science Desk</source></item>
<item><title>Duplicate</title><link>https://news.google.com/rss/articles/first?oc=5</link></item>
<item><title>Another story</title><link>https://example.org/news</link><pubDate>bad date</pubDate></item>
</channel></rss>"""


@pytest.mark.parametrize(("query", "locale"), [("人工智能", "CN:zh-Hans"), ("climate", "US:en")])
async def test_google_news_uses_locale_and_keeps_feed_metadata(monkeypatch, query, locale):
    async def fetch(self, url, *, params):
        assert url == "https://news.google.com/rss/search"
        assert params["q"] == query and params["ceid"] == locale
        response = SimpleNamespace(status_code=200, content=_FEED)
        self._validate_search_response(response)
        return response

    monkeypatch.setattr(GoogleNewsClient, "_fetch", fetch)
    async with GoogleNewsClient() as client:
        response = await client.search(query, max_results=2)
    assert response.total_results == 2
    first, second = response.results
    assert first.title == "Research & development"
    assert first.snippet == "Science Desk | 2026-12-12"
    assert first.url.endswith("/first?oc=5")
    assert second.title == "Another story" and second.snippet == ""
    assert len(_parse_feed(_FEED, 1)) == 1


@pytest.mark.parametrize(
    "feed",
    [
        b"<html><body>Just a moment...</body></html>",
        b"<rss><channel><item/></channel></rss>",
        b"<rss>",
        b'<!DOCTYPE rss [<!ENTITY x "y">]><rss><channel>&x;</channel></rss>',
    ],
)
def test_google_news_bad_feed_is_not_a_successful_empty_search(feed):
    with pytest.raises(SourceUnavailableError):
        _parse_feed(feed, 5)
    assert _parse_feed(b"<rss><channel/></rss>", 5) == []
