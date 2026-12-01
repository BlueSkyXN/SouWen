from unittest.mock import AsyncMock

import pytest

from souwen.common_runtime.transport.errors import SourceUnavailableError
from souwen.platform.provider_spec import validate_spec_manifest
from souwen.providers.information_sources.duckduckgo_news import (
    DUCKDUCKGO_NEWS_PROVIDER_MANIFEST,
    DUCKDUCKGO_NEWS_PROVIDER_SPEC,
)
from souwen.providers.information_sources.duckduckgo_news.source import DuckDuckGoNewsClient


def test_duckduckgo_news_spec_matches_manifest():
    validate_spec_manifest(DUCKDUCKGO_NEWS_PROVIDER_SPEC, DUCKDUCKGO_NEWS_PROVIDER_MANIFEST)


@pytest.mark.parametrize(
    ("vqd", "page"), [(None, None), ("test", None), ("test", {"error": "unavailable"})]
)
async def test_upstream_failure_is_reported(monkeypatch, vqd, page):
    client = DuckDuckGoNewsClient()
    monkeypatch.setattr(client, "_get_vqd", AsyncMock(return_value=vqd))
    monkeypatch.setattr(client, "_fetch_json_page", AsyncMock(return_value=page))
    with pytest.raises(SourceUnavailableError):
        await client.search("space launch")


async def test_valid_empty_page_and_partial_pagination(monkeypatch):
    client = DuckDuckGoNewsClient()
    monkeypatch.setattr(client, "_get_vqd", AsyncMock(return_value="test"))
    item = {"title": "Launch", "url": "https://example.org/launch"}
    pages = [{"results": []}, {"results": [item], "next": "/news.js?s=10"}, None]
    monkeypatch.setattr(client, "_fetch_json_page", AsyncMock(side_effect=pages))

    assert (await client.search("space launch")).results == []
    partial = await client.search("space launch")
    assert [result.url for result in partial.results] == [item["url"]]
