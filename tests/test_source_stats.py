"""用本地响应覆盖收录量、实时命中量、未知值和缓存边界。"""

from __future__ import annotations

import json
import os
import re
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from souwen import cli
from souwen.agent import AgentRuntime
from souwen.config import SouWenConfig
from souwen.platform.provider_manager import ProviderManager
from souwen.platform.provider_spi import (
    PageInfo,
    ProviderError,
    ProviderErrorCode,
    SearchMeta,
    SearchPage,
)
from souwen.providers.information_sources.arxiv import source as arxiv
from souwen.providers.information_sources.crossref import source as crossref
from souwen.providers.information_sources.openalex import source as openalex
from souwen.runtime import build_target_runtime


@pytest.fixture(autouse=True)
def _workspace(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    for key in tuple(os.environ):
        if key.startswith(("SOUWEN_", "WARP_")):
            monkeypatch.delenv(key)


@pytest.fixture
async def agent(tmp_path):
    cfg = SouWenConfig(data_dir=str(tmp_path))
    runtime = AgentRuntime(build_target_runtime(cfg), cfg)
    try:
        yield runtime
    finally:
        await runtime.close()


def _article_page(count):
    return SimpleNamespace(
        content=f"Submissions 99,999. The total number of articles available is **{count}**.\n"
        "There were 9,000 new submissions."
    )


@pytest.mark.parametrize(
    "source,raw,expected",
    [
        (arxiv, _article_page("3,123,456").content, 3123456),
        (arxiv, _article_page("1024").content, 1024),
        (openalex, '{"meta":{"count":2000},"results":[{}]}', 2000),
        (crossref, '{"message":{"total-results":3,"items":[]}}', 3),
        (openalex, '{"meta":{"count":0}}', 0),
    ],
)
def test_source_specific_corpus_parsers(source, raw, expected):
    assert source.SOURCE_METRICS.corpus.parse(raw) == expected


@pytest.mark.parametrize(
    "provider,raw",
    [
        ("arxiv", "Monthly new submissions: 123,456"),
        ("arxiv", _article_page("42,12").content),
        ("arxiv", _article_page("12.75").content),
        ("openalex", '{"meta":{"count":true}}'),
        ("openalex", '{"meta":{"count":-3}}'),
        ("openalex", '{"meta":{"count":"234"}}'),
        ("crossref", '{"message":{"items":[]}}'),
        ("crossref", '{"message":{"total-results":4.9}}'),
        ("crossref", "not json"),
    ],
)
async def test_malformed_corpus_never_becomes_zero_or_a_cached_result(
    agent, tmp_path, provider, raw
):
    agent.fetch = AsyncMock(return_value=SimpleNamespace(content=raw))
    (row,) = await agent.stats(provider)
    assert row.status == "failed" and row.error == "invalid_upstream_response"
    assert row.corpus_count is None and not (tmp_path / "stats").exists()


async def test_refresh_bypasses_both_caches_and_keeps_a_dated_fallback(agent, tmp_path):
    agent.fetch = AsyncMock(
        side_effect=[
            _article_page("10"),
            _article_page("20"),
            ProviderError(ProviderErrorCode.RATE_LIMITED),
        ]
    )
    (first,) = await agent.stats("arxiv")
    (cached,) = await agent.stats("arxiv")
    assert first.corpus_count == cached.corpus_count == 10
    assert first.observed_at == cached.observed_at and not first.cached and cached.cached
    assert agent.fetch.await_count == 1
    (new,) = await agent.stats("arxiv", refresh=True)
    assert not new.cached and new.corpus_count == 20
    (old,) = await agent.stats("arxiv", refresh=True)
    assert old.status == "stale" and old.error == "rate_limited"
    assert old.cached and old.observed_at == new.observed_at and old.corpus_count == 20
    assert agent.fetch.await_count == 3
    for call in agent.fetch.await_args_list:
        assert call.args == (arxiv.SOURCE_METRICS.corpus.url,)
        assert call.kwargs["provider"] == "builtin-fetch" and call.kwargs["refresh"]
    record = json.loads((tmp_path / "stats/arxiv.json").read_text())
    assert set(record) == {"url", "unit", "count", "observed_at"} and record["count"] == 20


@pytest.mark.parametrize("state", ["expired", "malformed", "future", "wrong_origin", "negative"])
async def test_cache_validation_and_expiry(agent, tmp_path, state):
    folder = tmp_path / "stats"
    folder.mkdir()
    now = datetime.now(timezone.utc)
    record = {
        "count": -1 if state == "negative" else 8,
        "unit": "articles",
        "url": "https://example.org"
        if state == "wrong_origin"
        else arxiv.SOURCE_METRICS.corpus.url,
        "observed_at": (
            now + timedelta(days={"expired": -2, "future": 2}.get(state, 0))
        ).isoformat(),
    }
    (folder / "arxiv.json").write_text("{" if state == "malformed" else json.dumps(record))
    agent.fetch = AsyncMock(return_value=_article_page("111"))
    (row,) = await agent.stats("arxiv")
    assert row.status == "reported" and row.corpus_count == 111 and not row.cached
    agent.fetch.assert_awaited_once()


async def test_read_only_cache_location_does_not_block_live_counts(agent, tmp_path):
    (tmp_path / "stats").write_text("occupied")
    agent.fetch = AsyncMock(return_value=_article_page("30"))
    (row,) = await agent.stats("arxiv")
    assert row.corpus_count == 30 and (tmp_path / "stats").read_text() == "occupied"


async def test_disabled_and_unsupported_sources_do_not_call_network(tmp_path):
    cfg = SouWenConfig(data_dir=str(tmp_path), sources={"arxiv": {"enabled": False}})
    runtime = AgentRuntime(build_target_runtime(cfg), cfg)
    runtime.fetch = AsyncMock()
    runtime.search_detailed = AsyncMock()
    try:
        (unavailable,) = await runtime.stats("arxiv")
        assert unavailable.status == "unavailable" and unavailable.error == "disabled"
        assert (await runtime.stats("arxiv", query="test"))[0].status == "unavailable"
        (unsupported,) = await runtime.stats("iacr")
        assert unsupported.status == "unsupported" and unsupported.corpus_count is None
        assert await runtime.stats(domain="web") == ()
        runtime.fetch.assert_not_called()
        runtime.search_detailed.assert_not_called()
    finally:
        await runtime.close()


async def test_query_uses_live_provider_metadata_one_item_and_no_disk_cache(
    agent, tmp_path, monkeypatch
):
    calls = []

    async def execute(self, adapter, request, context, execution):
        calls.append((adapter, request.query, request.page.limit))
        if adapter == "crossref-search":
            raise ProviderError(ProviderErrorCode.RATE_LIMITED)
        total = 0 if adapter == "arxiv-search" else None
        return SearchPage(
            items=(), page=PageInfo(limit=1, total=total), meta=SearchMeta(), context=context
        )

    monkeypatch.setattr(ProviderManager, "execute", execute)
    agent.fetch = AsyncMock()
    rows = {row.provider: row for row in await agent.stats(domain="paper", query="private search")}
    assert set(rows) == {
        "arxiv",
        "crossref",
        "datacite",
        "doaj",
        "eric",
        "europepmc",
        "hal",
        "ietf",
        "openaire",
        "openalex",
        "osti",
        "pubmed",
        "zenodo",
    }
    assert rows["arxiv"].matched == 0 and rows["arxiv"].status == "reported"
    assert rows["arxiv"].field == "opensearch:totalResults"
    assert rows["openalex"].matched is None and rows["openalex"].status == "unknown"
    assert rows["crossref"].status == "failed" and rows["crossref"].error == "rate_limited"
    assert all(row.corpus_count is None and not row.cached for row in rows.values())
    assert len(calls) == len(rows) and all(call[1:] == ("private search", 1) for call in calls)
    agent.fetch.assert_not_called()
    assert not (tmp_path / "stats").exists()


@pytest.mark.parametrize(
    "source,client,body",
    [
        (openalex, openalex.OpenAlexClient, {"meta": {}, "results": []}),
        (crossref, crossref.CrossrefClient, {"message": {"items": []}}),
        (openalex, openalex.OpenAlexClient, {"meta": {"count": True}, "results": []}),
        (crossref, crossref.CrossrefClient, {"message": {"total-results": -1, "items": []}}),
    ],
)
async def test_missing_or_invalid_upstream_totals_stay_unknown(httpx_mock, source, client, body):
    httpx_mock.add_response(
        url=re.compile(re.escape(source.SOURCE_METRICS.query.url) + ".*"), json=body
    )
    async with client() as transport:
        assert (await transport.search("fixture")).total_results is None


async def test_arxiv_entry_keeps_doi_without_fabricating_a_total(httpx_mock):
    xml = """<feed xmlns="http://www.w3.org/2005/Atom" xmlns:arxiv="http://arxiv.org/schemas/atom">
      <entry><id>http://arxiv.org/abs/2401.12345</id><title>Example</title>
      <summary>Fixture</summary><arxiv:doi>10.1000/demo</arxiv:doi></entry></feed>"""
    httpx_mock.add_response(url=re.compile(r"https://export\.arxiv\.org/api/query.*"), text=xml)
    async with arxiv.ArxivClient() as client:
        response = await client.search("fixture")
    assert response.total_results is None
    item = arxiv._item(response.results[0], 1)
    assert {x.scheme: x.value for x in item.attributes.identifiers} == {
        "arxiv": "2401.12345",
        "doi": "10.1000/demo",
    }


def test_stats_cli_marks_partial_and_reuses_public_cache_across_runs(monkeypatch, capsys):
    calls = []

    async def read(self, url, **kwargs):
        calls.append(url)
        if url == arxiv.SOURCE_METRICS.corpus.url:
            return _article_page("999")
        raise ProviderError(ProviderErrorCode.PROVIDER_UNAVAILABLE)

    monkeypatch.setattr(AgentRuntime, "fetch", read)
    assert cli.main(["stats", "--domain", "paper", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["partial"] and payload["metric"] == "corpus_count"
    assert len(payload["stats"]) == 11 and "total" not in payload
    assert len(calls) == 14  # IETF 的三个分项各取一次
    assert cli.main(["sources", "arxiv", "--stats", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)["sources"][0]["stats"]
    assert data["cached"] and data["corpus_count"] == 999 and len(calls) == 14
    assert cli.main(["stats", "iacr", "--json"]) == 1
    assert json.loads(capsys.readouterr().out)["stats"][0]["status"] == "unsupported"
    assert len(calls) == 14


@pytest.mark.parametrize(
    ("provider", "body", "expected"),
    [
        ("datacite", {"meta": {"total": 21, "totalPages": 7}}, 21),
        ("datacite", {"meta": {"total": False}}, None),
        ("openaire", {"header": {"numFound": 22, "pageSize": 1}}, 22),
        ("eric", {"response": {"numFound": 23, "numFoundExact": True}}, 23),
        ("eric", {"response": {"numFound": 23, "numFoundExact": False}}, None),
        ("doaj", {"total": 24, "pageSize": 1}, 24),
        ("hal", {"response": {"numFound": 25}}, 25),
        ("internet_archive", {"response": {"numFound": 26, "start": 0}}, 26),
        ("library_of_congress", {"pagination": {"total": 27, "perpage": 1}}, 27),
        ("europepmc", {"hitCount": 28}, 28),
        ("pubmed", {"einforesult": {"dbinfo": [{"dbname": "pubmed", "count": "29"}]}}, 29),
        ("pubmed", {"einforesult": {"dbinfo": [{"dbname": "other", "count": "29"}]}}, None),
        ("pubmed", {"einforesult": {"dbinfo": [{"dbname": "pubmed", "count": "-1"}]}}, None),
        ("wikipedia", {"query": {"statistics": {"articles": 30, "pages": 999}}}, 30),
    ],
)
async def test_corpus_scope_field_and_invalid_counts(agent, provider, body, expected):
    agent.fetch = AsyncMock(return_value=SimpleNamespace(content=json.dumps(body)))
    (row,) = await agent.stats(provider)
    assert row.corpus_count == expected and row.matched is None
    assert row.status == ("reported" if expected is not None else "failed")
    assert row.source_url == agent.fetch.await_args.args[0] and row.field
    assert agent.fetch.await_args.kwargs["provider"] == "builtin-fetch"
    assert row.relation == ("eq" if expected is not None else None)


@pytest.mark.parametrize(
    ("provider", "body", "matched", "relation"),
    [
        ("datacite", {"data": [], "meta": {"total": 101}}, 101, "eq"),
        ("datacite", {"data": [], "meta": {"total": True}}, None, None),
        ("doaj", {"results": [], "total": 103}, 103, "eq"),
        ("doaj", {"results": []}, None, None),
        ("europepmc", {"hitCount": 104, "resultList": {"result": []}}, 104, "eq"),
        ("europepmc", {"resultList": {"result": []}}, None, None),
        ("eric", {"response": {"docs": [], "numFound": 105}}, 105, "eq"),
        ("eric", {"response": {"docs": [], "numFound": 3, "numFoundExact": False}}, None, None),
        ("internet_archive", {"response": {"docs": [], "numFound": 106}}, 106, "eq"),
        ("library_of_congress", {"results": [], "pagination": {"total": 107}}, 107, "eq"),
        ("open_library", {"docs": [], "numFound": 108, "numFoundExact": False}, 108, "estimate"),
        ("open_library", {"docs": [], "numFound": 0, "numFoundExact": True}, 0, "eq"),
        ("openaire", {"results": [], "header": {"numFound": 109}}, 109, "eq"),
        ("openaire", {"results": []}, None, None),
        (
            "zenodo",
            {"hits": {"hits": [], "total": {"value": 10000, "relation": "gte"}}},
            10000,
            "gte",
        ),
        ("zenodo", {"hits": {"hits": [], "total": {"value": 1, "relation": "bad"}}}, None, None),
        ("zenodo", {"hits": {"hits": [], "total": 110}}, 110, "eq"),
        ("zenodo", {"hits": {"hits": []}}, None, None),
        ("github", {"items": [], "incomplete_results": True, "total_count": 5}, None, None),
        ("github", {"items": [], "incomplete_results": False, "total_count": 111}, 111, "eq"),
        ("wikipedia", {"query": {"search": [], "searchinfo": {"totalhits": 112}}}, 112, "eq"),
        ("wikipedia", {"query": {"search": []}}, None, None),
        ("hal", {"response": {"docs": [], "numFound": 113}}, 113, "eq"),
        ("hal", {"response": {"docs": []}}, None, None),
        ("pubmed", "<eSearchResult><Count>114</Count><IdList/></eSearchResult>", 114, "eq"),
        ("pubmed", "<eSearchResult><IdList/></eSearchResult>", None, None),
        ("pubmed", "<eSearchResult><Count>-1</Count></eSearchResult>", None, None),
        ("osti", [], 115, "eq"),
        ("osti", None, None, None),
    ],
)
async def test_query_counts_across_real_adapters(
    agent, provider, body, matched, relation, monkeypatch
):
    from souwen.common_runtime.transport import HttpTransport

    response = SimpleNamespace(
        json=lambda: body if body is not None else [],
        text=body if isinstance(body, str) else "",
        headers={"x-total-count": "115"} if provider == "osti" and body == [] else {},
    )
    get = AsyncMock(return_value=response)
    monkeypatch.setattr(HttpTransport, "get", get)
    (row,) = await agent.stats(provider, query="ethernet")
    assert row.status == ("reported" if matched is not None else "unknown"), row
    assert row.matched == matched and row.relation == relation
    assert row.corpus_count is None and row.observed_at and row.field
    get.assert_awaited_once()


async def test_query_only_source_does_not_fetch_fake_corpus(agent):
    catalog = {s.id: s for s in agent.sources()}
    assert catalog["open_library"].stats_modes == ("query",)
    assert catalog["pubmed"].stats_modes == ("corpus", "query")
    assert not catalog["iacr"].stats_modes
    agent.fetch = AsyncMock()
    agent.search_detailed = AsyncMock()
    (row,) = await agent.stats("open_library")
    assert row.status == "unsupported" and await agent.stats(domain="code") == ()
    agent.fetch.assert_not_called()
    agent.search_detailed.assert_not_called()


async def test_hal_institution_url_normalized_only_for_same_document(agent, monkeypatch):
    from souwen.common_runtime.transport import HttpTransport

    doc = {
        "halId_s": "hal-01585853",
        "uri_s": "https://inria.hal.science/hal-01585853v1",
        "title_s": ["Ethernet"],
    }
    monkeypatch.setattr(
        HttpTransport,
        "get",
        AsyncMock(
            return_value=SimpleNamespace(
                json=lambda: {"response": {"numFound": 721, "docs": [doc]}}
            )
        ),
    )
    run = await agent.search_detailed("ethernet", domain="paper", limit=1, providers=("hal",))
    assert run.counts[0].matched == 721 and run.counts[0].returned == 1
    assert str(run.page.items[0].url) == "https://hal.science/hal-01585853v1"
    doc["uri_s"] = "https://inria.hal.science/hal-99999999v1"
    (invalid,) = await agent.stats("hal", query="ethernet")
    assert invalid.status == "failed" and invalid.error == "invalid_upstream_response"
