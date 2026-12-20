"""Bing 新闻 RSS 的原文链接、媒体、日期和来源补查。"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from souwen.agent import AgentRuntime
from souwen.common_runtime.transport.errors import SourceUnavailableError
from souwen.config import SouWenConfig
from souwen.providers.information_sources.bing_news.source import BingNewsClient
from souwen.providers.information_sources.duckduckgo_news.source import DuckDuckGoNewsClient
from souwen.providers.information_sources.google_news.source import GoogleNewsClient
from souwen.runtime import build_target_runtime


def _feed(*links: str):
    items = "".join(
        f"<item><title>报道 {i}</title><link>{url.replace('&', '&amp;')}</link>"
        "<pubDate>Wed, 16 Dec 2026 23:00:00 -0500</pubDate><n:Source>科技日报</n:Source></item>"
        for i, url in enumerate(links)
    )
    return SimpleNamespace(
        status_code=200,
        content=f'<rss xmlns:n="https://example.org"><channel>{items}</channel></rss>'.encode(),
    )


@pytest.mark.parametrize("query", ["网络 技术", "network research"])
async def test_bing_news_preserves_query_and_projects_unique_original_articles(monkeypatch, query):
    wrapper = "http://www.bing.com/news/apiclick.aspx?ref=FexRss&url="
    get = AsyncMock(
        return_value=_feed(
            wrapper + "file%3A%2F%2F%2Fetc%2Fnews",
            wrapper + "https%3A%2F%2Fexample.org%2Fa%3Fx%3D1%26y%3D2",
            "https://example.org/a?x=1&y=2#duplicate",
            wrapper + "https://example.org/first&url=https://example.org/second",
            "https://www.bing.com/news/search?q=example",
            "https://example.net/article",
            "https://example.net/overflow",
        )
    )
    monkeypatch.setattr(BingNewsClient, "_fetch", get)
    async with BingNewsClient() as client:
        result = await client.search(query, max_results=2)
    get.assert_awaited_once_with(
        "https://www.bing.com/news/search", params={"q": query, "format": "rss"}
    )
    assert result.query == query and result.source == "bing_news"
    assert [r.url for r in result.results] == [
        "https://example.org/a?x=1&y=2",
        "https://example.net/article",
    ]
    assert result.results[0].snippet == "科技日报 | 2026-12-17"


@pytest.mark.parametrize(
    "body",
    [
        b"<html>Consent</html>",
        b'<!DOCTYPE rss [<!ENTITY a "x">]><rss><channel>&a;</channel></rss>',
        b"<rss><channel><item><title>news</title><link>file:///bad</link></item></channel></rss>",
    ],
)
async def test_bing_news_rejects_non_feeds_and_unsafe_results(monkeypatch, body):
    monkeypatch.setattr(
        BingNewsClient,
        "_fetch",
        AsyncMock(return_value=SimpleNamespace(status_code=200, content=body)),
    )
    async with BingNewsClient() as client:
        with pytest.raises(SourceUnavailableError):
            await client.search("technology")


async def test_default_news_survives_timeout_and_unavailable_sources(monkeypatch):
    monkeypatch.setattr(GoogleNewsClient, "_fetch", AsyncMock(side_effect=asyncio.TimeoutError))
    monkeypatch.setattr(DuckDuckGoNewsClient, "_get_vqd", AsyncMock(return_value=None))
    links = [f"https://example.org/story-{i}" for i in range(4)]
    monkeypatch.setattr(BingNewsClient, "_fetch", AsyncMock(return_value=_feed(*links)))
    cfg = SouWenConfig()
    agent = AgentRuntime(build_target_runtime(cfg), cfg)
    try:
        run = await agent.search_detailed("科技报道", domain="news", limit=4)
        assert run.page.meta.succeeded == ("bing_news",)
        assert len(run.page.items) == 4 and run.page.meta.partial
        assert {f.provider: f.code for f in run.page.meta.failed} == {
            "google_news": "provider_timeout",
            "duckduckgo_news": "provider_unavailable",
        }
    finally:
        await agent.close()
