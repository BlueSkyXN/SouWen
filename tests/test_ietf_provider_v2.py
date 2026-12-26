"""IETF 标题与编号检索、原文定位和独立口径的统计。"""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from souwen.providers.information_sources.ietf import source
from souwen.platform.provider_spi import RequestContext, SearchRequest
from souwen.platform.provider_spec import validate_spec_manifest

RFC = {
    "name": "rfc8200",
    "title": "IPv6",
    "type": "/api/v1/name/doctypename/rfc/",
    "external_url": "https://example.org/not-the-text",
}
DRAFT = {
    "name": "draft-ietf-example",
    "rev": "03",
    "title": "Example draft",
    "type": "/api/v1/name/doctypename/draft/",
}


@pytest.mark.parametrize(
    ("query", "field", "expected"),
    [
        ("RFC 8200", "name", "rfc8200"),
        ("rfc-0123", "name", "rfc123"),
        ("Draft-IETF-Example", "name", "draft-ietf-example"),
        ("wireless & IP", "title__icontains", "wireless & IP"),
    ],
)
async def test_query_params_and_public_urls(httpx_mock, query, field, expected):
    validate_spec_manifest(source.SPEC, source.MANIFEST)
    httpx_mock.add_response(json={"objects": [RFC, DRAFT], "meta": {"total_count": 25}})
    async with source.IetfClient(base_url=source._ORIGIN) as client:
        payload = await source._invoke(client, SearchRequest(query=query, domains=("paper",)), 2)
    url = httpx_mock.get_request().url
    assert url.path == "/api/v1/doc/document/"
    assert dict(url.params) == {
        "format": "json",
        "limit": "2",
        "type__slug__in": "draft,rfc",
        field: expected,
    }
    page = source._project(payload, 2, RequestContext(request_id="test"))
    assert page.page.total == 25
    assert all(item.attributes.open_access is True for item in page.items)
    assert [str(item.url) for item in page.items] == [
        "https://www.rfc-editor.org/rfc/rfc8200.txt",
        "https://www.ietf.org/archive/id/draft-ietf-example-03.txt",
    ]
    assert page.items[1].attributes.identifiers[0].value == "draft-ietf-example"


@pytest.mark.parametrize(
    "row",
    [
        {**RFC, "name": "rfc1/../../x"},
        {**DRAFT, "name": "draft-evil?secret"},
        {**RFC, "title": " "},
        {**DRAFT, "type": RFC["type"]},
    ],
)
def test_rejects_malformed_documents(row):
    with pytest.raises(ValueError):
        source._item(row, 1)


def test_missing_revision_uses_fixed_datatracker_origin():
    assert (
        str(source._item({**DRAFT, "rev": "unexpected"}, 1).url)
        == "https://datatracker.ietf.org/doc/draft-ietf-example/"
    )


async def test_counts_are_not_summed_and_expire_independently(tmp_path):
    from souwen.stats import source_stat
    from souwen.platform.provider_spi import ProviderError, ProviderErrorCode
    from souwen.agent import AgentSourceStatus

    info = AgentSourceStatus("ietf", "search", "paper", "available", "available", ())

    def page(count):
        return SimpleNamespace(content='{"meta":{"total_count":%d}}' % count)

    agent = SimpleNamespace(
        fetch=AsyncMock(
            side_effect=[
                page(120),
                page(20),
                page(100),
                page(600),
                page(121),
                page(21),
                page(100),
                ProviderError(ProviderErrorCode.RATE_LIMITED),
            ]
        )
    )

    async def read(refresh):
        return await source_stat(
            agent, info, source.SOURCE_METRICS, query=None, cache_dir=tmp_path, refresh=refresh
        )

    first = await read(False)
    assert first.corpus_count == 120
    assert [s.corpus_count for s in first.breakdown] == [20, 100, 600]
    cached = await read(False)
    assert cached.cached and all(s.cached for s in cached.breakdown)
    assert agent.fetch.await_count == 4
    new = await read(True)
    assert new.corpus_count == 121 and not new.cached
    assert [s.status for s in new.breakdown] == ["reported", "reported", "stale"]
    assert new.breakdown[-1].observed_at == first.breakdown[-1].observed_at
