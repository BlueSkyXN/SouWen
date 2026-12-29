"""同一批离线输入验证原生 Python 客户端、CLI JSON 和 HTTP。"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from souwen import FetchResult, SearchResult, SouWen, SouWenConfig, SouWenError, cli
from souwen.agent import AgentRuntime
from souwen.common_runtime.provider_support import browser_fetch, browser_pool
from souwen.config import get_config
from souwen.modules.fetch.application.orchestration import FetchModuleService
from souwen.platform.provider_manager import ProviderManager
from souwen.platform.provider_spi import (
    ContentMetadata,
    FetchBatch,
    FetchMeta,
    FetchResult as ProviderFetchResult,
    PageInfo,
    Provenance,
    ProviderError,
    ProviderErrorCode,
    SearchAttributes,
    SearchFilters,
    SearchIdentifier,
    SearchItem,
    SearchMeta,
    SearchPage,
)
from souwen.runtime import build_target_runtime
from souwen.server.agent_api import create_agent_api_router
from souwen.server.middleware import RequestIDMiddleware

FIXTURE = Path(__file__).parent / "fixtures/parity/search/detailed.json"
QUERY = json.loads(FIXTURE.with_name("query.json").read_text(encoding="utf-8"))
LIMITED = json.loads((FIXTURE.parents[1] / "fetch/rate-limited.json").read_text(encoding="utf-8"))
REJECTED = json.loads((FIXTURE.parents[1] / "fetch/rejected.json").read_text(encoding="utf-8"))
CHARSETS = json.loads((FIXTURE.parents[1] / "fetch/charsets.json").read_text(encoding="utf-8"))
URL = "https://example.org/article"


@pytest.fixture(autouse=True)
def workspace(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(browser_fetch, "chromium_available", lambda: False)
    for key in tuple(os.environ):
        if key.startswith(("SOUWEN_", "WARP_")):
            monkeypatch.delenv(key)
    monkeypatch.setenv("SOUWEN_DATA_DIR", str(tmp_path))


@pytest.fixture
def http():
    cfg = get_config()
    runtime = AgentRuntime(build_target_runtime(cfg), cfg)
    app = FastAPI()
    app.add_middleware(RequestIDMiddleware)
    app.include_router(
        create_agent_api_router(runtime, require_user=lambda: None, rate_limit=lambda: None)
    )
    try:
        with TestClient(app) as client:
            yield client
    finally:
        asyncio.run(runtime.close())


def from_cli(capsys, *args):
    assert cli.main([*args, "--detailed"]) == 0
    streams = capsys.readouterr()
    assert not streams.err
    return json.loads(streams.out)


def stable(data):
    assert data["stats"].pop("duration_ms") >= 0
    return data


def test_plan_without_dispatch(http, capsys, httpx_mock):
    catalog = http.get("/sources?detailed=true").json()["sources"]
    assert {s["id"]: s["search_matches"] for s in catalog if s["search_matches"]} == {
        "arxiv": ["arxiv"],
        "crossref": ["doi"],
        "datacite": ["doi"],
        "openalex": ["doi"],
        "ietf": ["rfc"],
    }
    assert cli.main(["sources", "ietf", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["sources"][0]["search_matches"] == ["rfc"]
    request = {"query": "optics", "domain": "paper", "open_access": False}
    response = http.post("/search", json={**request, "explain": True})
    assert response.status_code == 200
    plan = response.json()
    assert plan["eligible"] == ["openalex"]
    assert plan["excluded"]["crossref"] == "unsupported_filter"
    assert plan["filters"] == {"open_access": False}
    assert (
        cli.main(
            ["search", "optics", "--domain", "paper", "--no-open-access", "--explain", "--json"]
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out) == plan
    assert (
        http.post("/search", json={"query": "q", "domain": "patent", "explain": True}).json()[
            "eligible"
        ]
        == []
    )
    for data in (
        {"match": "doi"},
        {"match": "rfc", "domain": "web"},
        {"match": "rfc", "providers": ["crossref"]},
        {"match": "rfc", "year_from": 2025},
        {"explain": True, "detailed": True},
    ):
        assert http.post("/search", json={"query": "RFC 8200", **data}).status_code == 422
    assert not httpx_mock.get_requests()


async def test_explain_respects_user_defaults_and_source_readiness(httpx_mock):
    from souwen import SouWenConfig

    defaults = {**SouWenConfig().search_defaults, "paper": ("crossref",)}
    async with SouWen(SouWenConfig(search_defaults=defaults)) as client:
        assert client.explain("RFC 8200").domain == "web"
        assert client.explain("RFC 8200", match="rfc").eligible == ("ietf",)
        assert client.explain("10.1234/lens", match="doi").eligible == ("crossref",)
        plan = client.explain("optics", domain="paper", year_from=2024)
        assert plan.eligible == () and plan.excluded["openalex"] == "not_default"
        assert client.explain("optics", providers=["openalex"], year_from=2024).eligible == (
            "openalex",
        )
        assert client.explain("video", providers=["youtube"]).excluded == {
            "youtube": "missing_configuration"
        }
        with pytest.raises(SouWenError) as exc:
            await client.search("optics", domain="paper", year_from=2024)
        assert exc.value.code == "provider_unavailable"
    assert not httpx_mock.get_requests()


async def test_mcp_can_preview_and_resolve_a_single_rfc(httpx_mock):
    from souwen.server.mcp_server import build_mcp_server

    cfg = get_config()
    agent = AgentRuntime(build_target_runtime(cfg), cfg)
    try:
        mcp = build_mcp_server(agent, cfg)
        (resource,) = await mcp.read_resource("souwen://sources")
        lines = resource.content.splitlines()
        assert "matches=rfc" in next(line for line in lines if line.startswith("ietf:"))
        assert "year_from" in next(line for line in lines if line.startswith("openalex:"))
        rfc = QUERY["rfc"]
        args = {"query": rfc["query"], "match": "rfc", "providers": ["ietf"]}
        out, _ = await mcp.call_tool("search", {**args, "explain": True})
        assert json.loads(out[0].text)["eligible"] == ["ietf"]
        assert not httpx_mock.get_requests()
        httpx_mock.add_response(json=rfc["response"])
        out, _ = await mcp.call_tool("search", args)
        assert "rfc8200.txt" in out[0].text
    finally:
        await agent.close()


async def test_mcp_validates_raw_search_arguments_before_dispatch(httpx_mock):
    from mcp.shared.memory import create_connected_server_and_client_session
    from souwen.server.mcp_server import build_mcp_server

    cfg = get_config()
    agent = AgentRuntime(build_target_runtime(cfg), cfg)
    try:
        async with create_connected_server_and_client_session(
            build_mcp_server(agent, cfg)
        ) as session:
            search = next(t for t in (await session.list_tools()).tools if t.name == "search")
            args = {"query": "light", "providers": ["openalex"]}
            for bad in (
                {"openAccess": True, "year_from": 2020},
                {"yearFrom": 2020},
                {"year_form": 2020},
                {"filters": {"year_from": 2020}},
                {"year_from": True},
                {"year_to": "2025"},
                {"open_access": "false"},
                {"open_access": 0},
            ):
                for explain in (True, False):
                    result = await session.call_tool("search", {**args, **bad, "explain": explain})
                    assert result.isError, (bad, explain)
            assert not httpx_mock.get_requests()
            schema = search.inputSchema
            assert schema["additionalProperties"] is False
            assert {"query", "providers", "year_from", "open_access"} <= schema["properties"].keys()
            filters = {"year_from": 2020, "open_access": False}
            preview = await session.call_tool("search", {**args, **filters, "explain": True})
            assert json.loads(preview.content[0].text)["filters"] == filters
            assert not httpx_mock.get_requests()
            httpx_mock.add_response(json=QUERY["filtered"]["response"])
            result = await session.call_tool("search", {**args, **filters})
            assert not result.isError and "Verified" in result.content[0].text
            assert (
                httpx_mock.get_request().url.params["filter"]
                == "from_publication_date:2020-01-01,is_oa:false"
            )
    finally:
        await agent.close()


async def test_mcp_explains_all_excluded_page(httpx_mock):
    from souwen.server.mcp_server import build_mcp_server

    cfg = get_config()
    agent = AgentRuntime(build_target_runtime(cfg), cfg)
    try:
        mcp = build_mcp_server(agent, cfg)
        httpx_mock.add_response(json=QUERY["filtered"]["response"])
        out, _ = await mcp.call_tool("search", {"query": "q", "domain": "paper", "year_to": 2018})
        assert "No records on this page passed" in out[0].text
        assert "openalex excluded 3 for conflicting values and 2 for missing fields" in out[0].text
    finally:
        await agent.close()


def test_cli_explains_filtered_records(capsys, httpx_mock):
    httpx_mock.add_response(json=QUERY["filtered"]["response"])
    assert cli.main(["search", "q", "--domain", "paper", "--year-to", "2018"]) == 0
    text = capsys.readouterr().out
    assert "openalex excluded 3 for conflicting values and 2 for missing fields" in text


def test_query_options_compact_and_strict(http, httpx_mock):
    data = {"query": "RFC 8200", "match": "rfc"}
    for bad in (
        {"page": 2},
        {"match": "other"},
        {"match": "doi"},
        {"explain": "true"},
        {"explain": True, "traceId": "context"},
        {"diagnostics": True, "explain": True},
    ):
        assert http.post("/search", json={**data, **bad}).status_code == 422
    assert not httpx_mock.get_requests()
    httpx_mock.add_response(json=QUERY["rfc"]["response"])
    res = http.post(
        "/search", json={**data, "traceId": "context", "limit": "1", "diagnostics": "yes"}
    )
    assert res.status_code == 200 and res.json()["provider_outcomes"] == {"ietf": 1}
    assert httpx_mock.get_request().url.params["name"] == "rfc8200"
    assert "context" not in res.text


@pytest.mark.parametrize(
    "identifier", ["RFC 0", "RFC8200 IP", "10.1234/../x", "10.1234/", "arXiv:bad", "1706.03762v0"]
)
async def test_invalid_identifier_never_falls_back_to_keywords(identifier, httpx_mock):
    mode = (
        "rfc"
        if identifier.startswith("RFC")
        else "doi"
        if identifier.startswith("10.")
        else "arxiv"
    )
    async with SouWen() as client:
        with pytest.raises(SouWenError) as exc:
            await client.search(identifier, match=mode)
        assert exc.value.code == "invalid_request"
    assert not httpx_mock.get_requests()


async def test_filtered_empty_is_distinct_from_no_results(httpx_mock):
    httpx_mock.add_response(json=QUERY["filtered"]["response"])
    async with SouWen() as client:
        result = await client.search("q", providers=["openalex"], year_to=2018)
    assert not result.items and not result.meta.partial
    assert {m.code: m.count for m in result.messages} == {
        "filter_mismatch": 3,
        "filter_unverified": 2,
    }


async def test_doi_partial_failure_and_valid_empty(httpx_mock):
    httpx_mock.add_response(
        method="GET",
        url="https://api.crossref.org/works/10.1234/OPTICS",
        json=QUERY["doi"]["crossref"],
    )
    httpx_mock.add_response(
        method="GET",
        url="https://api.openalex.org/works/https://doi.org/10.1234/OPTICS",
        status_code=429,
        headers={"retry-after": "20"},
    )
    httpx_mock.add_response(
        method="GET",
        url="https://api.datacite.org/dois/10.1234/unseen?affiliation=true&publisher=true",
        status_code=404,
    )
    async with SouWen() as client:
        result = await client.search(
            "doi:10.1234/OPTICS", match="doi", providers=["crossref", "openalex"]
        )
        assert result.meta.partial and result.meta.failed[0].code == "rate_limited"
        assert result.items[0].id == QUERY["doi"]["id"]
        empty = await client.search("10.1234/unseen", match="doi", providers=["datacite"])
        assert empty.meta.succeeded == ("datacite",) and not empty.items
        assert [m.code for m in empty.messages] == ["no_results"]


@pytest.mark.parametrize(
    "record_id,doi,same",
    [
        ("10.1234/lens", "10.1234/lens", True),
        ("10.1234/LENS", "10.1234/lens", True),
        ("10.1234/lens", None, True),
        (None, "10.1234/lens", True),
        ("10.1234/other", "10.1234/other", False),
        ("10.1234/other", "10.1234/lens", False),
        ("10.1234/lens", "10.1234/other", False),
    ],
)
async def test_datacite_checks_primary_doi(record_id, doi, same, httpx_mock):
    record = {"attributes": {"titles": [{"title": "Lens"}]}}
    if record_id:
        record["id"] = record_id
    if doi:
        record["attributes"]["doi"] = doi
    httpx_mock.add_response(json={"data": record})
    async with SouWen() as client:
        if same:
            data = await client.search("10.1234/lens", providers=["datacite"], match="doi")
            assert data.items[0].id == "datacite:10.1234/lens"
        else:
            with pytest.raises(SouWenError) as exc:
                await client.search("10.1234/lens", providers=["datacite"], match="doi")
            assert exc.value.code == "invalid_upstream_response"


@pytest.mark.parametrize("entry", ["sdk", "cli", "http"])
def test_strict_filtered_search(entry, http, capsys, httpx_mock):
    sample = QUERY["filtered"]
    request = dict(
        query=sample["query"], domain="paper", language="EN", open_access=False, year_from=2020
    )
    httpx_mock.add_response(json=sample["response"])

    async def run():
        async with SouWen() as client:
            assert client.explain(**request).eligible == ("openalex",)
            return (await client.search(**request)).model_dump(mode="json")

    if entry == "sdk":
        data = asyncio.run(run())
    elif entry == "cli":
        data = from_cli(
            capsys,
            "search",
            "optics",
            "--domain",
            "paper",
            "--language",
            "EN",
            "--no-open-access",
            "--year-from",
            "2020",
        )
    else:
        response = http.post("/search", json={**request, "detailed": True})
        assert response.status_code == 200
        data = response.json()
    assert httpx_mock.get_request().url.host == "api.openalex.org"
    assert [hit["title"] for hit in data["items"]] == sample["titles"]
    assert {m["code"]: m["count"] for m in data["messages"]} == sample["counts"]
    assert all(m["provider"] == "openalex" for m in data["messages"])
    assert data["stats"]["received"] == 1 and data["counts"][0]["matched"] == 5


@pytest.mark.parametrize("entry", ["cli", "http"])
def test_openalex_extra_rows_are_merged_before_limit(entry, http, httpx_mock, capsys):
    httpx_mock.add_response(json=QUERY["openalexExtra"])
    if entry == "cli":
        data = from_cli(capsys, "search", "light", "--provider", "openalex", "--limit", "1")
    else:
        response = http.post(
            "/search",
            json={"query": "light", "providers": ["openalex"], "limit": 1, "detailed": True},
        )
        assert response.status_code == 200
        data = response.json()
    assert [row["title"] for row in data["items"]] == ["First"]
    assert data["stats"]["received"] == 2 and data["stats"]["omitted"] == 1
    assert data["counts"][0]["matched"] == 2
    assert [m["code"] for m in data["messages"]] == ["result_limit"]


async def test_openalex_extra_rows_keep_filters_and_other_page_guards(httpx_mock):
    page = QUERY["openalexExtra"]
    httpx_mock.add_response(json=page)
    httpx_mock.add_response(json={**page, "meta": {"count": 1}})
    rows = [{"DOI": f"10.1234/{n}", "title": [str(n)]} for n in (1, 2)]
    httpx_mock.add_response(json={"message": {"items": rows, "total-results": 2}})
    async with SouWen() as sdk:
        result = await sdk.search("light", providers=["openalex"], limit=1, year_from=2020)
        assert [item.title for item in result.items] == ["Second"]
        for provider in ("openalex", "crossref"):
            with pytest.raises(SouWenError) as exc:
                await sdk.search("light", providers=[provider], limit=1)
            assert exc.value.code == "invalid_upstream_response"


@pytest.mark.parametrize("query,doi", QUERY["doiInputs"])
async def test_doi_resolver_links_decode_once_and_bare_ids_stay_literal(query, doi, httpx_mock):
    httpx_mock.add_response(json={"message": {"DOI": doi, "title": ["Lens"]}})
    async with SouWen() as sdk:
        result = await sdk.search(query, match="doi", providers=["crossref"])
    url = httpx_mock.get_request().url
    assert url.path == "/works/" + doi and not url.query and not url.fragment
    assert result.items[0].id == "doi:" + doi.lower()


@pytest.mark.parametrize("query,doi,link", QUERY["doiRoundTrips"])
@pytest.mark.parametrize("provider", ["crossref", "openalex", "datacite"])
@pytest.mark.parametrize("entry", ["sdk", "cli", "http"])
def test_generated_doi_link_round_trip(query, doi, link, provider, entry, httpx_mock, http, capsys):
    payload = {
        "crossref": {"message": {"DOI": doi, "title": ["Lens"]}},
        "openalex": {"id": "https://openalex.org/W1", "doi": doi, "display_name": "Lens"},
        "datacite": {
            "data": {"id": doi, "attributes": {"doi": doi, "titles": [{"title": "Lens"}]}}
        },
    }[provider]
    httpx_mock.add_response(json=payload, is_reusable=True)
    options = {"match": "doi", "providers": [provider]}

    async def sdk_hit(value):
        async with SouWen() as sdk:
            return (await sdk.search(value, **options)).items[0].model_dump(mode="json")

    def lookup(value):
        if entry == "sdk":
            return asyncio.run(sdk_hit(value))
        if entry == "cli":
            return from_cli(capsys, "search", value, "--match", "doi", "--provider", provider)[
                "items"
            ][0]
        response = http.post("/search", json={"query": value, **options, "detailed": True})
        assert response.status_code == 200
        return response.json()["items"][0]

    first = lookup(query)
    again = lookup(first["url"])
    assert first["url"] == again["url"] == link
    assert first["id"] == again["id"]
    assert {"scheme": "doi", "value": doi} in again["identifiers"]
    original, replay = httpx_mock.get_requests()
    assert original.url == replay.url and replay.url.path.endswith("/" + doi)


async def test_doi_links_preserve_upstream_url_semantics(httpx_mock):
    landing = "https://example.org/papers/A%2FB?ref=1%23a#part"
    doi = "10.4321/id?x#y"
    link = "https://doi.org/10.4321/id%3Fx%23y"
    httpx_mock.add_response(
        json={"data": {"id": doi, "attributes": {"url": landing, "titles": [{"title": "Lens"}]}}}
    )
    httpx_mock.add_response(
        json={
            "id": "https://openalex.org/W1",
            "doi": link + "?ref=index#part",
            "display_name": "Lens",
        }
    )
    async with SouWen() as sdk:
        data = await sdk.search(doi, match="doi", providers=["datacite"])
        assert data.items[0].url == landing
        article = await sdk.search(doi, match="doi", providers=["openalex"])
        assert article.items[0].url == link


@pytest.mark.parametrize("query", QUERY["invalidDoiLinks"])
async def test_bad_doi_links_rejected_before_search(query, httpx_mock):
    async with SouWen() as sdk:
        with pytest.raises(SouWenError) as exc:
            await sdk.search(query, match="doi", providers=["crossref"])
    assert exc.value.code == "invalid_request"
    assert not httpx_mock.get_requests()


def test_exact_rfc_and_mismatch(http, httpx_mock, capsys):
    rfc = QUERY["rfc"]
    httpx_mock.add_response(json=rfc["response"])
    result = from_cli(capsys, "search", rfc["query"], "--match", "rfc")
    assert [r["id"] for r in result["items"]] == [rfc["id"]]
    assert httpx_mock.get_request().url.params["name"] == "rfc8200"
    httpx_mock.add_response(json=rfc["response"])
    res = http.post("/search", json={"query": "RFC 123", "match": "rfc", "detailed": True})
    assert res.status_code == 502 and res.json()["code"] == "invalid_upstream_response"


async def test_exact_doi_merges_verified_records(httpx_mock):
    case = QUERY["doi"]
    httpx_mock.add_response(
        url="https://api.crossref.org/works/10.1234/Optics", json=case["crossref"]
    )
    httpx_mock.add_response(
        url="https://api.openalex.org/works/https://doi.org/10.1234/Optics", json=case["openalex"]
    )
    httpx_mock.add_response(
        url=re.compile(r"https://api\.datacite\.org/dois/10.1234/Optics\?"), status_code=404
    )
    async with SouWen() as sdk:
        result = await sdk.search(case["query"], match="doi")
    assert not result.meta.failed
    assert result.stats.received == 2 and result.stats.duplicates == 1
    assert [r.id for r in result.items] == [case["id"]]
    assert result.items[0].sources == ("crossref", "openalex")
    assert result.items[0].field_sources["year"] == "openalex"


@pytest.mark.parametrize(
    "query,response_id,ok",
    [
        ("1706.03762", "1706.03762v2", True),
        ("arXiv:1706.03762v2", "1706.03762v2", True),
        ("1706.03762v1", "1706.03762v2", False),
        ("hep-th/9901001", "hep-th/9901001v2", True),
    ],
)
async def test_arxiv_exact_version(query, response_id, ok, httpx_mock):
    httpx_mock.add_response(
        text=f"""<feed xmlns="http://www.w3.org/2005/Atom">
        <entry><title>Optics</title><summary>Abstract</summary>
        <id>https://arxiv.org/abs/{response_id}</id>
        <published>2024-01-02T00:00:00Z</published></entry></feed>"""
    )
    async with SouWen() as sdk:
        if ok:
            result = await sdk.search(query, match="arxiv")
            assert result.items[0].id == f"arxiv:{response_id}"
        else:
            with pytest.raises(SouWenError) as exc:
                await sdk.search(query, match="arxiv")
            assert exc.value.code == "invalid_upstream_response"
    params = httpx_mock.get_request().url.params
    assert params["id_list"] == query.removeprefix("arXiv:") and "search_query" not in params


@pytest.mark.parametrize("entry", ["sdk", "cli", "http"])
def test_shared_detailed_result(entry, httpx_mock, http, capsys):
    case = json.loads(FIXTURE.read_text(encoding="utf-8"))
    for exchange in case["exchanges"]:
        request = exchange["request"]
        response = exchange["response"]
        httpx_mock.add_response(
            url=re.compile("^" + re.escape(request["origin"] + request["path"]) + r"\?"),
            headers=response["headers"],
            json=response["body"],
        )

    async def native():
        async with SouWen() as client:
            result = await client.search(**case["input"])
            assert isinstance(result, SearchResult)
            assert result.items[0].metadata.open_access is False
            return json.loads(result.model_dump_json())

    if entry == "sdk":
        data = asyncio.run(native())
    elif entry == "cli":
        data = from_cli(
            capsys, "search", "  optics  ", "--provider", "crossref,openalex", "--limit", "2"
        )
    else:
        response = http.post("/search", json={**case["input"], "detailed": True})
        assert response.status_code == 200
        data = response.json()
    assert stable(data) == case["expected"]
    actual = {r.url.host: dict(r.url.params) for r in httpx_mock.get_requests()}
    assert actual == {
        e["request"]["origin"].split("//")[1]: e["request"]["query"] for e in case["exchanges"]
    }
    assert len(httpx_mock.get_requests()) == 2


@pytest.mark.parametrize("entry", ["sdk", "cli", "http"])
def test_shared_detailed_fetch(entry, http, capsys, mock_public_dns, monkeypatch):
    from souwen.providers.runtime_clients.web.builtin import BuiltinFetcherClient

    case = json.loads((FIXTURE.parents[1] / "fetch/detailed.json").read_text(encoding="utf-8"))
    request = case["input"]
    calls = []

    async def receive(self, url, **kwargs):
        calls.append(url)
        return httpx.Response(
            200,
            request=httpx.Request("GET", url),
            headers={"Content-Type": case["response"]["content_type"]},
            content=case["response"]["body"].encode("utf-8"),
        )

    monkeypatch.setattr(BuiltinFetcherClient, "_fetch", receive)

    async def native():
        async with SouWen() as client:
            return (await client.fetch(**request)).model_dump(mode="json")

    if entry == "sdk":
        data = asyncio.run(native())
    elif entry == "cli":
        data = from_cli(
            capsys,
            "fetch",
            request["url"],
            "--provider",
            request["provider"],
            "--start",
            str(request["start"]),
            "--max-chars",
            str(request["max_chars"]),
        )
    else:
        response = http.post("/fetch", json={**request, "detailed": True})
        assert response.status_code == 200
        data = response.json()
    assert calls == [request["url"]]
    retrieved = data["meta"].pop("retrieved_at")
    assert datetime.fromisoformat(retrieved.replace("Z", "+00:00")).tzinfo is not None
    assert stable(data) == case["expected"]


@pytest.mark.parametrize(
    "case", CHARSETS, ids=lambda c: c.get("content_type") or c["charset"] + "-" + c["hex"][:4]
)
async def test_shared_plain_text_charsets(case, mock_public_dns, httpx_mock):
    media = case.get("content_type") or f"text/plain; charset={case['charset']}"
    httpx_mock.add_response(
        headers={"content-type": media},
        content=bytes.fromhex(case["hex"]),
    )
    async with SouWen() as client:
        first = await client.fetch(URL, provider="builtin-fetch", max_chars=3)
        assert first.meta.charset == (case["charset"].lower() if case["charset"] else None)
        assert first.content == case["text"][:3] and first.next_start == 3
        assert first.total_chars == len(case["text"])
        last = await client.fetch(URL, provider="builtin-fetch", start=first.next_start)
        assert first.content + last.content == case["text"]
        assert last.next_start is None and last.meta.cached


@pytest.mark.parametrize("entry", ["sdk", "cli", "json", "http", "compact-http"])
@pytest.mark.parametrize("case", LIMITED["cases"], ids=lambda c: str(c["header"]))
def test_shared_fetch_rate_limit(entry, case, monkeypatch, http, capsys, mock_public_dns):
    from souwen.common_runtime.provider_support.scraper import base

    now = datetime.fromisoformat(LIMITED["now"].replace("Z", "+00:00")).timestamp()
    monkeypatch.setattr(time, "time", lambda: now)
    headers = {} if case["header"] is None else {"Retry-After": case["header"]}
    send = AsyncMock(return_value=httpx.Response(429, headers=headers))
    monkeypatch.setattr(base.BaseScraper, "_do_resolved_request", send)
    monkeypatch.setattr(base.BaseScraper, "_polite_delay", AsyncMock())
    # 保留 Python 抓取器的重试路径，测试不实际休眠。
    monkeypatch.setattr(
        base, "asyncio", Mock(wraps=asyncio, sleep=AsyncMock(), TimeoutError=asyncio.TimeoutError)
    )
    request = LIMITED["input"]
    seconds = case["seconds"]

    async def native():
        async with SouWen() as client:
            with pytest.raises(SouWenError) as caught:
                await client.fetch(**request)
            return caught.value.info.model_dump(mode="json")

    if entry == "sdk":
        data = asyncio.run(native())
    elif entry in {"cli", "json"}:
        # 独立 CLI 默认没有根日志处理器。pytest 捕获日志时会掩盖 stderr 被污染的问题。
        logger = logging.getLogger("souwen")
        monkeypatch.setattr(logger, "handlers", [])
        monkeypatch.setattr(logger, "propagate", False)
        mode = "--json" if entry == "json" else "--detailed"
        assert cli.main(["fetch", request["url"], "--provider", request["provider"], mode]) == 1
        streams = capsys.readouterr()
        assert not streams.out
        assert not logger.handlers
        data = json.loads(streams.err)
    else:
        response = http.post("/fetch", json={**request, "detailed": entry == "http"})
        assert response.status_code == 429
        assert response.headers.get("retry-after") == (
            str(max(1, math.ceil(seconds))) if seconds is not None else None
        )
        data = response.json()
    if seconds is not None and seconds > 0:
        assert send.await_count == 1
    if entry == "compact-http":
        assert data["detail"] == "builtin-fetch: rate_limited"
        assert "provider" not in data and "retry_after_seconds" not in data
        return
    if entry != "sdk":
        assert data.pop("detail" if entry == "http" else "error")
    assert data == {**LIMITED["error"], "retry_after_seconds": seconds}


@pytest.mark.parametrize("entry", ["sdk", "cli", "http"])
@pytest.mark.parametrize("case", REJECTED["cases"], ids=lambda c: c["name"])
def test_shared_rejected_fetch_never_seeds_cache(
    entry, case, monkeypatch, http, capsys, mock_public_dns
):
    from souwen.common_runtime.provider_support.scraper import base

    request = REJECTED["input"]
    body = case.get("body", "X" * 256)
    headers = {"Content-Type": case.get("media", "text/plain"), **case.get("headers", {})}
    good = "Complete document. " * 40
    attempts = 2 if case["status"] >= 500 else 1
    bad = httpx.Response(case["status"], headers=headers, content=body.encode())
    ok = httpx.Response(200, headers={"Content-Type": "text/plain"}, text=good)
    send = AsyncMock(side_effect=[bad] * attempts + [ok])
    monkeypatch.setattr(base.BaseScraper, "_do_resolved_request", send)
    monkeypatch.setattr(base.BaseScraper, "_polite_delay", AsyncMock())
    monkeypatch.setattr(
        base, "asyncio", Mock(wraps=asyncio, sleep=AsyncMock(), TimeoutError=asyncio.TimeoutError)
    )

    async def native():
        async with SouWen() as client:
            with pytest.raises(SouWenError) as error:
                await client.fetch(**request)
            fresh = await client.fetch(**request)
            assert fresh.content.strip() == good.strip() and not fresh.meta.cached
            assert (await client.fetch(**request)).meta.cached
            return error.value.info.model_dump(mode="json")

    if entry == "sdk":
        result = asyncio.run(native())
    elif entry == "cli":
        assert (
            cli.main(["fetch", request["url"], "--provider", request["provider"], "--detailed"])
            == 1
        )
        streams = capsys.readouterr()
        assert not streams.out
        result = json.loads(streams.err)
    else:
        payload = {**request, "detailed": True}
        response = http.post("/fetch", json=payload)
        assert response.status_code == case["http"]
        result = response.json()
        fresh = http.post("/fetch", json=payload).json()
        assert fresh["content"].strip() == good.strip() and not fresh["meta"]["cached"]
        assert http.post("/fetch", json=payload).json()["meta"]["cached"]
    assert result["code"] == case["code"] and result["provider"] == "builtin-fetch"
    assert result["retryable"] is case.get("retryable", False)
    assert result["retry_after_seconds"] is None
    assert send.await_count == attempts + int(entry != "cli")


@pytest.mark.parametrize("status", [404, 206, 200])
@pytest.mark.parametrize(
    "render", ["browser_unavailable", "empty_content", "policy_blocked", "success"]
)
async def test_browser_fallback_after_invalid_static_response(
    status, render, mock_public_dns, monkeypatch
):
    from souwen.common_runtime.provider_support.scraper.base import BaseScraper
    from souwen.providers.runtime_clients import browser_executor

    headers = {"Content-Type": "text/plain"}
    if status == 200:
        headers["Content-Range"] = "bytes 0-255/2048"
    request = REJECTED["input"]
    static = AsyncMock(return_value=httpx.Response(status, headers=headers, text="x" * 256))
    browser = AsyncMock()
    if render == "success":
        browser.return_value = browser_fetch.BrowserPageOutcome(
            request["url"], "Article", "Y" * 2048, "text/html", "utf-8", False
        )
    else:
        browser.side_effect = browser_fetch.BrowserAcquisitionError(render)
    monkeypatch.setattr(BaseScraper, "_do_resolved_request", static)
    monkeypatch.setattr(browser_fetch, "chromium_available", lambda: True)
    monkeypatch.setattr(browser_executor, "fetch_page_content", browser)
    async with SouWen() as client:
        if render == "success":
            fresh = await client.fetch(**request)
            assert fresh.egress == "browser" and fresh.content == "Y" * 2048
            assert not fresh.meta.cached and (await client.fetch(**request)).meta.cached
        else:
            with pytest.raises(SouWenError) as caught:
                await client.fetch(**request)
            error = caught.value
            assert error.code == (
                "policy_blocked" if render == "policy_blocked" else "invalid_upstream_response"
            )
            assert not error.retryable and error.provider == "builtin-fetch"
    static.assert_awaited_once()
    browser.assert_awaited_once()


@pytest.mark.parametrize("provider", ["arxiv_fulltext", "wayback", "jina_reader"])
@pytest.mark.parametrize("status", [200, 206])
async def test_other_fetch_sources_do_not_cache_partial_content(
    provider, status, mock_public_dns, httpx_mock, monkeypatch
):
    from souwen.providers.fetch_sources.wayback.source import WaybackClient

    url = "https://arxiv.org/abs/2401.00001" if provider == "arxiv_fulltext" else URL
    body = "<html><body><article>" + ("Readable text. " * 50) + "</article></body></html>"
    headers = {"Content-Range": "bytes 100-355/2048"} if status == 200 else {}
    if provider == "wayback":
        closest = {"available": True, "url": f"https://web.archive.org/web/20250101/{url}"}
        httpx_mock.add_response(json={"archived_snapshots": {"closest": closest}})
        monkeypatch.setattr(
            WaybackClient,
            "_fetch",
            AsyncMock(
                return_value=httpx.Response(
                    status,
                    headers=headers,
                    text=body,
                )
            ),
        )
    elif provider == "jina_reader":
        httpx_mock.add_response(
            status_code=status, headers=headers, json={"data": {"content": body, "url": url}}
        )
    else:
        httpx_mock.add_response(status_code=status, headers=headers, text=body)
    async with SouWen() as client:
        with pytest.raises(SouWenError) as caught:
            await client.fetch(url, provider=provider)
        assert caught.value.provider == provider
        assert caught.value.code in {"invalid_upstream_response", "provider_unavailable"}


async def test_builtin_html_metadata_with_only_base_dependencies(monkeypatch, mock_public_dns):
    from souwen.providers.runtime_clients.web import builtin

    html = (
        '<html lang="zh"><head><title>Example</title><meta name="author" content="Ada">'
        '<meta property="og:site_name" content="Test">'
        '<meta property="article:published_time" content="2025-04-01">'
        '<meta name="private" content="hidden-field"></head><body><p>'
        + "这是模拟文章的正文。" * 60
        + "</p></body></html>"
    )

    async def receive(self, url, **kwargs):
        return httpx.Response(
            200,
            request=httpx.Request("GET", url),
            content=html.encode(),
            headers={"content-type": "text/html; charset=utf-8"},
        )

    monkeypatch.setattr(builtin.BuiltinFetcherClient, "_fetch", receive)
    monkeypatch.setattr(builtin, "_HAS_TRAFILATURA", False)
    monkeypatch.setattr(builtin, "_HAS_HTML2TEXT", False)
    async with SouWen() as client:
        page = await client.fetch(URL, provider="builtin-fetch", max_chars=2)
    assert page.title == "Example"
    assert (page.meta.language, page.meta.author, page.meta.site_name) == ("zh", "Ada", "Test")
    assert page.meta.published_date == "2025-04-01" and page.meta.quality == "high"
    assert "hidden-field" not in page.model_dump_json()


@pytest.mark.parametrize("entry", ["sdk", "cli", "http"])
def test_filters_reach_supported_provider(entry, httpx_mock, http, capsys):
    httpx_mock.add_response(json={"meta": {"count": 0}, "results": []})
    request = dict(
        query="  optics ",
        providers=["openalex"],
        year_from=2020,
        year_to=2025,
        open_access=False,
        language="EN",
        resource_type="article",
    )

    async def native():
        async with SouWen() as client:
            return (await client.search(**request)).model_dump(mode="json")

    if entry == "sdk":
        data = asyncio.run(native())
    elif entry == "cli":
        data = from_cli(
            capsys,
            "search",
            "  optics ",
            "--provider",
            "openalex",
            "--language",
            "EN",
            "--year-from",
            "2020",
            "--year-to",
            "2025",
            "--no-open-access",
            "--resource-type",
            "article",
        )
    else:
        data = http.post("/search", json={**request, "detailed": True}).json()
    assert data["meta"]["domain"] == "paper"
    assert data["counts"][0]["matched"] == 0 and data["stats"]["returned"] == 0
    assert [m["code"] for m in data["messages"]] == ["no_results"]
    assert dict(httpx_mock.get_request().url.params) == {
        "search": "optics",
        "page": "1",
        "per_page": "8",
        "filter": "from_publication_date:2020-01-01,to_publication_date:2025-12-31,language:en,is_oa:false,type:article",
    }


@pytest.mark.parametrize(
    "extra",
    [
        {"traceId": "host-only"},
        {"metadata": {"tenant": "host-only", "year_from": 1999}},
        {"requestId": "host-only", "traceId": "host-only"},
        {"detailed": False, "traceId": "host-only"},
        {"clientTag": "host-only", "context": {"open_access": True}},
    ],
)
def test_http_host_context_is_ignored_only_in_compact_mode(
    extra, http, httpx_mock, mock_public_dns
):
    search = {"query": "q", "providers": ["openalex"], "open_access": False, "year_from": 2020}
    page = {"url": URL, "provider": "builtin-fetch", "start": 1, "max_chars": 2}
    for action, payload in [("/search", search), ("/fetch", page)]:
        response = http.post(action, json={**payload, **extra, "detailed": True})
        assert response.status_code == 422
    assert not httpx_mock.get_requests()
    httpx_mock.add_response(json={"results": []})
    httpx_mock.add_response(content=b"abcd", headers={"content-type": "text/plain"})
    results = http.post("/search", json={**search, "limit": "2.0", "diagnostics": "yes", **extra})
    fetched = http.post("/fetch", json={**page, "start": "1", "max_chars": "2", **extra})
    assert results.status_code == fetched.status_code == 200
    assert results.json()["provider_outcomes"] == {"openalex": 0}
    assert fetched.json()["content"] == "bc" and fetched.json()["next_start"] == 3
    query, read = httpx_mock.get_requests()
    assert query.url.params["filter"] == "from_publication_date:2020-01-01,is_oa:false"
    for request, response in [(query, results), (read, fetched)]:
        assert "host-only" not in str(request.url) + str(request.headers) + response.text
        assert not (extra.keys() & response.json().keys())


@pytest.mark.parametrize(
    "diagnostics, enabled",
    [("true", True), ("false", False), ("YES", True), ("no", False), ("1", True), ("0", False)],
)
def test_compact_http_legacy_search_preserves_filters(http, httpx_mock, diagnostics, enabled):
    httpx_mock.add_response(json={"results": []})
    response = http.post(
        "/search",
        headers={"X-Request-ID": "header-id"},
        json={
            "query": "q",
            "providers": ["openalex"],
            "requestId": "body-id",
            "limit": "2.0",
            "diagnostics": diagnostics,
            "year_from": 2020,
            "open_access": False,
        },
    )
    assert response.status_code == 200 and response.headers["x-request-id"] == "header-id"
    assert ("provider_outcomes" in response.json()) == enabled
    request = httpx_mock.get_request()
    assert request.url.params["per_page"] == "2"
    assert request.url.params["filter"] == "from_publication_date:2020-01-01,is_oa:false"
    assert "body-id" not in str(request.url) + str(request.headers) + response.text


def test_compact_http_legacy_fetch_preserves_page(http, httpx_mock, mock_public_dns):
    httpx_mock.add_response(content=b"abcd", headers={"content-type": "text/plain"})
    response = http.post(
        "/fetch",
        json={
            "url": URL,
            "provider": "builtin-fetch",
            "requestId": "body-id",
            "detailed": False,
            "start": " 1 ",
            "max_chars": "+2",
        },
    )
    assert response.status_code == 200 and response.headers["x-request-id"] != "body-id"
    assert response.json()["content"] == "bc" and response.json()["next_start"] == 3
    assert "body-id" not in str(httpx_mock.get_request().headers) + response.text


@pytest.mark.parametrize(
    "path, base, invalid",
    [
        ("/search", {"query": "q"}, {"limit": "abc", "diagnostics": "maybe"}),
        ("/fetch", {"url": URL}, {"start": "oops", "max_chars": "oops"}),
    ],
)
def test_http_conversion_errors_identify_each_field(http, httpx_mock, path, base, invalid):
    for bad in [{key: value} for key, value in invalid.items()] + [invalid]:
        response = http.post(path, json={**base, **bad})
        assert response.status_code == 422
        assert {tuple(e["loc"]) for e in response.json()["detail"]} == {
            ("body", key) for key in bad
        }
    assert not httpx_mock.get_requests()


def test_invalid_inputs_rejected_before_execution(http, capsys, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("unexpected provider call")

    monkeypatch.setattr(ProviderManager, "execute", forbidden)
    for bad in (
        {"providers": ["openalex", "github"]},
        {"domain": "code", "providers": ["openalex"]},
        {"providers": ["missing"]},
        {"limit": 51},
        {"limit": True},
        {"limit": "8", "detailed": True},
        {"limit": "51"},
        {"limit": "1.5"},
        {"limit": 1.0},
        {"diagnostics": 1},
        {"diagnostics": "maybe"},
        {"diagnostics": "yes", "detailed": True},
        {"diagnostics": "false", "detailed": True},
        {"detailed": "false"},
        {"detailed": 0},
        {"detailed": True, "requestId": "ctx"},
        {"detaled": True, "requestId": "ctx"},
        {"providers": ["openalex"], "year_from": "2020", "limit": "2"},
        {"providers": ["openalex"], "open_access": "false", "requestId": "ctx"},
        {"providers": ["openalex"], "open_access": False, "year_form": 2020, "requestId": "ctx"},
        {"providers": ["openalex"], "openAccess": False},
        {"providers": ["openalex"], "year_from": 2025, "year_to": 2020},
        {"providers": ["openalex"], "resource_type": "article,is_oa:true"},
        {"language": "en"},
        {"language": "zh", "providers": ["openalex", "crossref"]},
        {"providers": ["openalex"], "language": "english"},
        {"detailed": True, "diagnostics": True},
        {"detailed": True, "unknown": 1},
        {"traceId": "ctx", "providers": ["openalex"], "yearFrom": 2020},
        {"metadata": {}, "providers": ["openalex"], "resourceType": "article"},
        {"metadata": {}, "providers": ["openalex"], "open-access": False},
        {"traceId": "ctx", "providers": ["openalex"], "filters": {"year_from": 2020}},
        {"provider": "crossref", "metadata": {}},
        {"cursor": "unimplemented"},
    ):
        assert http.post("/search", json={"query": "q", **bad}).status_code == 422
    for bad in (
        {"start": -1},
        {"start": "1", "detailed": True},
        {"max_chars": "2", "detailed": True},
        {"max_chars": "200001"},
        {"start": "9007199254740992"},
        {"detailed": "true"},
        {"detailed": True, "requestId": "ctx"},
        {"requestId": "ctx", "max_char": "2"},
        {"traceId": "ctx", "maxChars": 2},
        {"metadata": {}, "openAccess": False},
        {"open_access": False},
        {"max_chars": True},
        {"max_chars": 200001},
        {"language": "en"},
        {"provider": "crossref"},
        {"provider": "not-a-reader"},
    ):
        assert http.post("/fetch", json={"url": URL, **bad}).status_code == 422
    for args in (
        ["search", "q", "--language", "en", "--provider", "github"],
        ["search", "q", "--year-from", "2000", "--year-to", "1999", "--provider", "openalex"],
        ["search", "q", "--year-from", "abc"],
        ["fetch", URL, "--max-chars", "200001"],
    ):
        assert cli.main([*args, "--detailed"]) == 2
        streams = capsys.readouterr()
        assert not streams.out and json.loads(streams.err)["code"] == "invalid_request"


async def test_sdk_errors_and_option_discovery(monkeypatch):
    async def fail(*args):
        raise ProviderError(ProviderErrorCode.RATE_LIMITED, retry_after_seconds=15)

    monkeypatch.setattr(ProviderManager, "execute", fail)
    async with SouWen() as client:
        assert "language" in next(s.search_filters for s in client.sources() if s.id == "openalex")
        assert (await client.stats("baidu", query="example"))[0].status == "unsupported"
        for call in (
            client.search("q", limit=True),
            client.search("q", language="en"),
            client.search("q", providers="openalex"),
            client.search("q", domain="paper", providers={"openalex", "crossref"}),
            client.search("q", providers=[]),
            client.fetch(URL, start=-1),
            client.fetch(URL, provider="crossref"),
            client.stats(domain="typo"),
            client.stats(query="  "),
            client.stats(refresh=True, query="q"),
        ):
            with pytest.raises(SouWenError) as error:
                await call
            assert error.value.code == "invalid_request" and not error.value.retryable
        with pytest.raises(SouWenError) as error:
            await client.search("q", providers=["crossref"])
        assert error.value.provider == "crossref" and error.value.code == "rate_limited"
        assert error.value.retryable and error.value.retry_after_seconds == 15
    await client.aclose()
    with pytest.raises(RuntimeError, match="已关闭"):
        await client.search("q")


def test_internal_request_uses_the_same_query_and_filter_rules():
    request = AgentRuntime._search_request(
        "  test  ", "paper", 2, ("openalex",), SearchFilters(language="EN")
    )
    assert request.query == "test" and request.filters.language == "en"
    for providers in (None, ("crossref", "openalex")):
        with pytest.raises(ProviderError) as error:
            AgentRuntime._search_request(
                "test", "paper", 2, providers, SearchFilters(open_access=False)
            )
        assert error.value.code is ProviderErrorCode.INVALID_REQUEST
    with pytest.raises(SouWenError) as invalid:
        SouWen(config={})
    assert invalid.value.code == "invalid_config"


def test_detailed_failure_has_consistent_retry_information(http, capsys, monkeypatch):
    async def fail(*args):
        raise ProviderError(ProviderErrorCode.RATE_LIMITED, retry_after_seconds=4.5)

    monkeypatch.setattr(ProviderManager, "execute", fail)
    response = http.post(
        "/search", json={"query": "q", "providers": ["crossref"], "detailed": True}
    )
    assert response.status_code == 429 and response.headers["retry-after"] == "5"
    assert cli.main(["search", "q", "--provider", "crossref", "--detailed"]) == 1
    streams = capsys.readouterr()
    assert not streams.out
    for result in [response.json(), json.loads(streams.err)]:
        assert result["code"] == "rate_limited" and result["provider"] == "crossref"
        assert result["retryable"] is True and result["retry_after_seconds"] == 4.5


def test_schema_and_capabilities(http):
    spec = http.app.openapi()
    search = spec["components"]["schemas"]["SearchPayload"]
    assert "domain" not in search["required"]
    assert "default" not in search["properties"]["domain"]
    assert "web" in search["properties"]["domain"]["description"]
    for path, method in [("/search", "post"), ("/fetch", "post"), ("/sources", "get")]:
        responses = spec["paths"][path][method]["responses"]
        assert all("ErrorResponse" in str(responses[code]) for code in ("401", "422", "429"))
        assert "Retry-After" in responses["429"]["headers"]
    for action, result in [("search", "SearchResult"), ("fetch", "FetchResult")]:
        operation = spec["paths"]["/" + action]["post"]
        assert result in str(operation["responses"]["200"])
        assert "DetailedError" in str(operation["responses"]["429"])
        assert (
            spec["components"]["schemas"][action.title() + "Payload"]["additionalProperties"]
            is False
        )
    sources = http.get("/sources?detailed=true").json()
    assert sources["returned"] == len(sources["sources"])
    row = next(item for item in sources["sources"] if item["id"] == "openalex")
    assert "language" in row["search_filters"] and "query" in row["stats_modes"]
    assert "search_filters" not in http.get("/sources").json()["sources"][0]


def test_search_domain_is_inferred_only_when_omitted(http, httpx_mock):
    request = {"query": "q", "providers": ["crossref"], "detailed": True}
    httpx_mock.add_response(json={"message": {"items": [], "total-results": 0}})
    assert http.post("/search", json=request).json()["meta"]["domain"] == "paper"
    assert http.post("/search", json={**request, "domain": "web"}).status_code == 422
    assert len(httpx_mock.get_requests()) == 1
    from souwen.inputs import SearchInput

    assert SearchInput(query="q").domain == "web"


def test_application_validation_preserves_auth_and_redacts_unknown_fields(monkeypatch):
    monkeypatch.setenv("SOUWEN_USER_PASSWORD", "synthetic-test-only")
    from souwen.server.app import app

    # 单独调用路由和全局异常处理器，避免启动常驻服务和出口管理。
    client = TestClient(app)
    try:
        body = {"detailed": True, "query": "q", "ignore-this-field": "hidden-input"}
        assert client.post("/search", json=body).status_code == 401
        client.headers["authorization"] = "Bearer synthetic-test-only"
        assert client.get("/sources?detailed=true").status_code == 200
        invalid = client.get("/sources?detailed=maybe")
        assert invalid.status_code == 422 and invalid.json()["error"] == "validation_error"
        for path, payload in (
            ("/search", body),
            ("/fetch", {"detailed": True, "url": URL, "max_chars": -1}),
        ):
            response = client.post(path, json=payload)
            assert response.status_code == 422
            assert "ignore-this-field" not in response.text and "hidden-input" not in response.text
            problem = response.json()
            assert problem["code"] == "invalid_request" and not problem["retryable"]
            assert problem["failed"] == [] and problem["detail"]
        legacy = client.post("/search", json={"query": ""}).json()
        assert legacy["error"] == "validation_error" and "code" not in legacy
    finally:
        client.close()


async def test_sdk_config_isolation_and_close_during_concurrent_calls(monkeypatch):
    class Pool:
        closed = 0

        async def close(self):
            self.closed += 1

    ready = asyncio.Event()
    release = asyncio.Event()
    observed = {}
    default = get_config()
    monkeypatch.setattr(browser_pool, "PlaywrightBrowserPool", Pool)

    async def execute(self, adapter, request, ctx, execution):
        key = request.query
        observed[key] = (get_config().timeout, browser_fetch._shared_pool())
        if len(observed) == 2:
            ready.set()
        await release.wait()
        assert observed[key] == (get_config().timeout, browser_fetch._shared_pool())
        return _page("crossref", ctx)

    monkeypatch.setattr(ProviderManager, "execute", execute)
    cfg = SouWenConfig(timeout=12)
    first = SouWen(cfg)
    cfg.timeout = 18
    second = SouWen(cfg)
    async with first, second:
        running = [
            asyncio.create_task(client.search(key, providers=["crossref"]))
            for client, key in ((first, "a"), (second, "b"))
        ]
        try:
            await asyncio.wait_for(ready.wait(), 2)
            assert get_config() is default
            (a, pool_a), (b, pool_b) = observed["a"], observed["b"]
            assert (a, b) == (12, 18) and pool_a is not pool_b
            closing = asyncio.create_task(first.aclose())
            await asyncio.sleep(0)
            assert not closing.done() and pool_a.closed == 0
            with pytest.raises(RuntimeError, match="已关闭"):
                first.sources()
            closing.cancel()
            with pytest.raises(asyncio.CancelledError):
                await closing
        finally:
            release.set()
            await asyncio.gather(*running)
        await asyncio.gather(first.aclose(), first.aclose())
        assert pool_a.closed == 1 and pool_b.closed == 0
        assert second.sources()
    assert pool_a.closed == pool_b.closed == 1
    assert get_config() is default


async def test_repository_metadata_is_explicit_and_separate_from_natural_language(httpx_mock):
    repo = {
        "full_name": "a/b",
        "html_url": "https://example.org/a/b",
        "description": "Example",
        "stargazers_count": 0,
        "language": "Python",
        "archived": False,
        "forks_count": 7,
        "topics": ["sample"],
        "license": {"spdx_id": "MIT", "note": "private-field"},
        "extra": "private-field",
    }
    httpx_mock.add_response(json={"items": [{}, repo, repo], "incomplete_results": True})
    async with SouWen() as client:
        data = await client.search("test", providers=["github"], limit=1)
    assert data.meta.domain == "code" and data.counts[0].matched is None
    assert [message.code for message in data.messages] == ["incomplete_results", "records_dropped"]
    assert "1 条" in data.messages[1].message
    info = data.items[0].metadata
    assert info.language is None
    assert info.repository.model_dump(mode="json") == {
        "programming_language": "Python",
        "stars": 0,
        "forks": 7,
        "topics": ["sample"],
        "license": "MIT",
        "updated_at": None,
        "archived": False,
    }
    assert "private-field" not in data.model_dump_json()


@pytest.mark.parametrize("entry", ["sdk", "cli", "http", "json"])
@pytest.mark.parametrize(
    "case_name",
    ["P07-mixed-failures-normalize-invalid-response", "P07-error-objects-with-http-200"],
)
def test_all_failed_sources_keep_their_errors(entry, case_name, httpx_mock, http, capsys):
    samples = json.loads((FIXTURE.parent / "multi-cases.json").read_text(encoding="utf-8"))
    case = next(c for c in samples if c["case"] == case_name)
    for exchange in case["exchanges"]:
        reply = exchange["response"]
        httpx_mock.add_response(
            url=re.compile("^" + re.escape(exchange["request"]["origin"]) + "/"),
            status_code=reply["status"],
            headers=reply["headers"],
            json=reply["body"],
        )

    async def native():
        async with SouWen() as client:
            with pytest.raises(SouWenError) as caught:
                await client.search(**case["input"])
            return caught.value.info.model_dump(mode="json")

    if entry == "sdk":
        error = asyncio.run(native())
    elif entry == "http":
        resp = http.post("/search", json={**case["input"], "detailed": True})
        assert resp.status_code == 502 and "retry-after" not in resp.headers
        error = resp.json()
    else:
        mode = "--json" if entry == "json" else "--detailed"
        assert (
            cli.main(["search", "mixed", "--provider", "crossref,openalex", "--limit", "2", mode])
            == 1
        )
        error = json.loads(capsys.readouterr().err)
    assert error["code"] == case["expectedError"] and error["retry_after_seconds"] is None
    expected = case["expectedFailures"]
    if entry != "json" and expected[1]["code"] == "rate_limited":
        expected[1]["retry_after_seconds"] = 25
    assert error["failed"] == expected


@pytest.mark.parametrize("entry", ["sdk", "cli", "http"])
@pytest.mark.parametrize("malformed", [None, "crossref", "openalex"])
def test_search_collections_distinguish_empty_and_partial(
    entry, malformed, httpx_mock, http, capsys
):
    responses = {
        "crossref": {"message": {"items": [], "total-results": 0}},
        "openalex": {"results": []},
    }
    if malformed == "crossref":
        responses["crossref"] = {"error": "not available"}
        responses["openalex"] = {"results": [{"id": "https://openalex.org/W1", "title": "Kept"}]}
    elif malformed == "openalex":
        responses["openalex"] = {"results": {}}
        responses["crossref"] = {"message": {"items": [{"DOI": "10.1234/kept", "title": ["Kept"]}]}}
    for provider, body in responses.items():
        httpx_mock.add_response(url=re.compile(rf"https://api\.{provider}\.org/"), json=body)
    request = {"query": "mixed", "providers": list(responses)}

    async def native():
        async with SouWen() as client:
            return (await client.search(**request)).model_dump(mode="json")

    if entry == "sdk":
        data = asyncio.run(native())
    elif entry == "cli":
        data = from_cli(capsys, "search", "mixed", "--provider", "crossref,openalex")
    else:
        response = http.post("/search", json={**request, "detailed": True})
        assert response.status_code == 200
        data = response.json()
    succeeded = [key for key in responses if key != malformed]
    assert data["meta"]["succeeded"] == [c["provider"] for c in data["counts"]] == succeeded
    assert data["meta"]["partial"] is (malformed is not None)
    assert data["stats"]["received"] == data["stats"]["returned"] == len(data["items"])
    if malformed:
        assert [hit["title"] for hit in data["items"]] == ["Kept"]
        assert data["items"][0]["sources"] == succeeded
        assert [f["provider"] for f in data["meta"]["failed"]] == [malformed]
        assert [m["code"] for m in data["messages"]] == ["partial_results"]
    else:
        assert not data["meta"]["failed"] and not data["items"]
        assert [c["matched"] for c in data["counts"]] == [0, None]
        assert [m["code"] for m in data["messages"]] == ["no_results"]


@pytest.mark.parametrize("entry", ["sdk", "cli", "http"])
@pytest.mark.parametrize(
    "provider,code",
    [
        ("github", "incomplete_results"),
        ("github", "records_dropped"),
        ("crossref", "records_dropped"),
    ],
)
def test_detailed_results_signal_incomplete_pages_without_claiming_empty(
    entry, provider, code, httpx_mock, http, capsys
):
    if code == "incomplete_results":
        payload = {"items": [], "total_count": 12, "incomplete_results": True}
    elif provider == "github":
        payload = {
            "items": [{"full_name": "invalid", "html_url": "relative"}],
            "total_count": 1,
            "incomplete_results": False,
        }
    else:
        payload = {
            "message": {
                "total-results": 1,
                "items": [{"title": ["Bad"], "DOI": "10.1234/b", "author": None}],
            }
        }
    httpx_mock.add_response(json=payload)

    async def native():
        async with SouWen() as client:
            return (await client.search("study", providers=[provider])).model_dump(mode="json")

    if entry == "sdk":
        data = asyncio.run(native())
    elif entry == "cli":
        data = from_cli(capsys, "search", "study", "--provider", provider)
    else:
        data = http.post(
            "/search", json={"query": "study", "providers": [provider], "detailed": True}
        ).json()
    assert not data["meta"]["partial"] and not data["meta"]["failed"]
    assert data["stats"]["returned"] == 0
    assert [m["code"] for m in data["messages"]] == [code]
    assert data["messages"][0]["level"] == "warning" and provider in data["messages"][0]["message"]


def test_crossref_creation_only_remains_a_compact_display_fallback(http, httpx_mock):
    raw = {
        "DOI": "10.1234/abc",
        "title": ["Paper"],
        "issued": None,
        "created": {"date-parts": [[2026]]},
    }
    request = {"query": "study", "domain": "paper", "providers": ["crossref"]}
    for _ in range(2):
        httpx_mock.add_response(json={"message": {"items": [raw]}})
    assert http.post("/search", json=request).json()["results"][0]["year"] == 2026
    hit = http.post("/search", json={**request, "detailed": True}).json()["items"][0]
    assert hit["year"] is None and hit["metadata"]["published_date"] is None
    assert "legacy_year" not in hit


@pytest.mark.parametrize("own_date", [None, "2019-10"])
async def test_conflicting_dates_do_not_override_primary_publication_year(httpx_mock, own_date):
    httpx_mock.add_response(
        url=re.compile(r"https://api\.openalex\.org/"),
        json={
            "results": [
                {
                    "doi": "10.1234/abc",
                    "id": "https://openalex.org/W1",
                    "title": "First",
                    "publication_year": 2018,
                    "publication_date": own_date,
                }
            ]
        },
    )
    httpx_mock.add_response(
        url=re.compile(r"https://api\.crossref\.org/"),
        json={
            "message": {
                "items": [
                    {
                        "DOI": "10.1234/abc",
                        "title": ["Second"],
                        "published": {"date-parts": [[2019, 10]]},
                    }
                ]
            }
        },
    )
    async with SouWen() as client:
        result = await client.search("study", providers=["openalex", "crossref"])
    hit = result.items[0]
    assert hit.year == 2018 and hit.metadata.published_date is None
    assert "published_date" not in hit.field_sources


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("with_year", [False, True])
async def test_record_creation_does_not_override_publication_year(httpx_mock, reverse, with_year):
    first = {"DOI": "10.1234/test", "title": ["Study"], "created": {"date-parts": [[2026]]}}
    other = {
        "doi": "10.1234/test",
        "title": "Same record",
        "id": "https://openalex.org/W1",
        "publication_date": "2019-10",
    }
    if with_year:
        other["publication_year"] = 2019
    httpx_mock.add_response(
        url=re.compile(r"https://api\.crossref\.org/"), json={"message": {"items": [first]}}
    )
    httpx_mock.add_response(
        url=re.compile(r"https://api\.openalex\.org/"), json={"results": [other]}
    )
    order = ["openalex", "crossref"] if reverse else ["crossref", "openalex"]
    async with SouWen() as client:
        result = await client.search("study", providers=order)
    assert result.stats.duplicates == 1
    hit = result.items[0]
    assert (hit.year, hit.metadata.published_date) == (2019, "2019-10")
    assert hit.field_sources == (
        {} if reverse else {"year": "openalex", "published_date": "openalex"}
    )


async def test_publication_dates_preserve_precision_and_exclude_created_dates(httpx_mock):
    httpx_mock.add_response(
        url=re.compile(r"https://api\.crossref\.org/works\?"),
        json={
            "message": {
                "items": [
                    {
                        "DOI": "10.1234/a",
                        "title": ["Created"],
                        "created": {"date-parts": [[2000, 5]]},
                    },
                    {
                        "DOI": "10.1234/b",
                        "title": ["Invalid"],
                        "published-print": {"date-parts": [[2025, 2, 29]]},
                    },
                    {
                        "DOI": "10.1234/c",
                        "title": ["Year"],
                        "published-online": {"date-parts": [[2023]]},
                    },
                    {
                        "DOI": "10.1234/d",
                        "title": ["Published"],
                        "published": {"date-parts": [[2019, 10]]},
                        "issued": {"date-parts": [[2020]]},
                        "created": {"date-parts": [[2026]]},
                    },
                    {
                        "DOI": "10.1234/e",
                        "title": ["Issued"],
                        "published": None,
                        "issued": {"date-parts": [[2018, 3, 7]]},
                    },
                    {
                        "DOI": "10.1234/f",
                        "title": ["Recovered"],
                        "published-print": {"date-parts": [[2025, 2, 29]]},
                        "published-online": {"date-parts": [[2025, 2, 28]]},
                    },
                    {"DOI": "10.1234/g", "title": ["Undated"], "issued": None},
                ]
            }
        },
    )
    httpx_mock.add_response(
        url=re.compile(r"https://api\.openalex\.org/works\?"),
        json={
            "results": [
                {"id": "https://openalex.org/W99", "title": "Month", "publication_date": "2025-07"},
            ]
        },
    )
    async with SouWen() as client:
        data = await client.search("test", providers=["crossref", "openalex"])
    assert {hit.title: hit.metadata.published_date for hit in data.items} == {
        "Created": None,
        "Invalid": None,
        "Year": "2023",
        "Month": "2025-07",
        "Published": "2019-10",
        "Issued": "2018-03-07",
        "Recovered": "2025-02-28",
        "Undated": None,
    }
    assert {
        h.title: h.year
        for h in data.items
        if h.title in {"Created", "Issued", "Published", "Undated"}
    } == {
        "Created": None,
        "Issued": 2018,
        "Published": 2019,
        "Undated": None,
    }
    assert all(row.matched is None and row.status == "unknown" for row in data.counts)
    assert not data.messages


@pytest.mark.parametrize("entry", ["sdk", "cli", "http"])
def test_research_metadata_from_list_responses(entry, httpx_mock, http, capsys):
    sources = ["openaire", "datacite", "figshare"]
    product = {
        "id": "repo::ABC",
        "mainTitle": "OpenAIRE",
        "pids": [{"scheme": "doi", "value": "10.1234/Original"}],
    }
    httpx_mock.add_response(
        url=re.compile(r"https://api\.openaire\.eu/graph/v4/research-products\?"),
        json={"results": [product, {}]},
    )
    record = {
        "titles": [{"title": "DataCite"}],
        "publicationYear": 2020,
        "dates": [
            {"dateType": "Created", "date": "2026-03-02"},
            {"dateType": "Issued", "date": "2020-03"},
        ],
        "descriptions": [
            {"descriptionType": "Methods", "description": "method-only"},
            {"descriptionType": "Abstract", "description": "<p>DataCite abstract</p>"},
        ],
        "contentUrl": ["https://example.org/private-file"],
    }
    httpx_mock.add_response(
        url=re.compile(r"https://api\.datacite\.org/dois\?"),
        json={"data": [{"id": "10.1234/d", "attributes": record}, {}]},
    )
    article = {
        "id": 12345,
        "title": "Figshare",
        "published_date": "2023-06-13T03:04:05Z",
        "description": "<p>Figshare abstract</p><script>unwanted()</script>",
        "created_date": "2022-01-01",
        "modified_date": "2026-01-01",
    }
    httpx_mock.add_response(
        method="POST", url="https://api.figshare.com/v2/articles/search", json=[article, {}]
    )

    async def native():
        async with SouWen() as client:
            return (await client.search("study", providers=sources)).model_dump(mode="json")

    if entry == "sdk":
        data = asyncio.run(native())
    elif entry == "cli":
        data = from_cli(capsys, "search", "study", "--provider", ",".join(sources))
    else:
        response = http.post(
            "/search", json={"query": "study", "providers": sources, "detailed": True}
        )
        assert response.status_code == 200
        data = response.json()
    assert not data["meta"]["failed"] and len(httpx_mock.get_requests()) == 3
    assert data["stats"]["received"] == data["stats"]["returned"] == 3
    assert [message["code"] for message in data["messages"]] == ["records_dropped"] * 3
    for source in sources:
        assert any(source in message["message"] for message in data["messages"])
    hits = {hit["title"]: hit for hit in data["items"]}
    assert hits["OpenAIRE"]["id"] == "doi:10.1234/original"
    assert hits["OpenAIRE"]["identifiers"] == [
        {"scheme": "doi", "value": "10.1234/Original"},
        {"scheme": "openaire", "value": "repo::ABC"},
    ]
    for title, date in [("DataCite", "2020-03"), ("Figshare", "2023-06-13")]:
        hit = hits[title]
        assert hit["year"] == int(date[:4]) and hit["metadata"]["published_date"] == date
        assert hit["snippet"] == title + " abstract"
    assert "private-file" not in json.dumps(data)


@pytest.mark.parametrize("prefix", ["doi:", "https://doi.org/", "https://other.example/"])
@pytest.mark.parametrize("sources", [("openaire", "crossref"), ("crossref", "openaire")])
async def test_openaire_prefixed_doi_uses_shared_matching_rules(httpx_mock, prefix, sources):
    product = {
        "id": "repo::AbC",
        "mainTitle": "Archive",
        "pids": [{"scheme": "doi", "value": prefix + "10.1234/TEST"}],
    }
    httpx_mock.add_response(
        url=re.compile(r"https://api\.openaire\.eu/"), json={"results": [product]}
    )
    httpx_mock.add_response(
        url=re.compile(r"https://api\.crossref\.org/"),
        json={"message": {"items": [{"title": ["Study"], "DOI": "10.1234/test"}]}},
    )
    async with SouWen() as client:
        data = await client.search("study", providers=sources)
    match = prefix != "https://other.example/"
    assert data.stats.received == 2 and data.stats.duplicates == int(match)
    hit = next(i for i in data.items if "openaire" in i.sources)
    assert SearchIdentifier(scheme="openaire", value="repo::AbC") in hit.identifiers
    if match:
        assert hit.id == "doi:10.1234/test" and hit.sources == sources
        assert {i.value for i in hit.identifiers if i.scheme == "doi"} == {
            "10.1234/TEST",
            "10.1234/test",
        }
    else:
        assert hit.id == "openaire:repo::AbC" and not any(
            i.scheme == "doi" for i in hit.identifiers
        )


def paper_response(provider, title, doi):
    fields = {"title": title, "doi": doi, "publication_date": "2024-03"}
    if provider == "zenodo":
        return "zenodo.org", {"hits": {"total": 1, "hits": [{"id": 12345, "metadata": fields}]}}
    if provider == "osti":
        return "www.osti.gov", [{"osti_id": "12345", **fields}]
    if provider == "hal":
        doc = {
            "halId_s": "hal-12345",
            "title_s": title,
            "doiId_s": [doi],
            "producedDateY_i": 2024,
            "submittedDate_s": "2025-06-04T10:00:00",
        }
        return "api.archives-ouvertes.fr", {"response": {"numFound": 1, "docs": [doc]}}
    if provider == "doaj":
        bib = {
            "title": title,
            "year": "2024",
            "month": "3",
            "identifier": [{"type": "doi", "id": doi}],
        }
        return "doaj.org", {"total": 1, "results": [{"id": "12345", "bibjson": bib}]}
    assert provider == "europepmc"
    record = {
        "id": "12345",
        "pmid": "12345",
        "source": "MED",
        "title": title,
        "doi": doi,
        "firstPublicationDate": "2024-03",
        "pubYear": "2024",
    }
    return "www.ebi.ac.uk", {"hitCount": 1, "resultList": {"result": [record]}}


@pytest.mark.parametrize("provider", ["zenodo", "osti", "hal", "doaj", "europepmc"])
@pytest.mark.parametrize("same_doi", [True, False])
@pytest.mark.parametrize("crossref_first", [True, False])
async def test_paper_doi_controls_deduplication_and_keeps_native_id(
    httpx_mock, provider, same_doi, crossref_first
):
    crossref = {
        "DOI": "10.1234/abc",
        "title": ["Study"],
        "published-online": {"date-parts": [[2024]]},
    }
    httpx_mock.add_response(
        url=re.compile(r"https://api\.crossref\.org/works\?"),
        json={"message": {"total-results": 1, "items": [crossref]}},
    )
    host, payload = paper_response(
        provider,
        "Study, translated" if same_doi else "Study",
        "https://doi.org/10.1234/ABC" if same_doi else "10.1234/other",
    )
    httpx_mock.add_response(
        url=re.compile("^https://" + re.escape(host) + "/"),
        json=payload,
        headers={"x-total-count": "1"},
    )
    order = ["crossref", provider] if crossref_first else [provider, "crossref"]
    async with SouWen() as client:
        data = await client.search("study", providers=order)
    assert data.meta.failed == ()
    assert data.stats.received == 2 and data.stats.duplicates == int(same_doi)
    assert data.stats.unique == data.stats.returned == (1 if same_doi else 2)
    hit = next(hit for hit in data.items if provider in hit.sources)
    assert hit.sources == (tuple(order) if same_doi else (provider,))
    native = "hal-12345" if provider == "hal" else "12345"
    assert SearchIdentifier(scheme=provider, value=native) in hit.identifiers
    assert hit.id == ("doi:10.1234/abc" if same_doi and crossref_first else f"{provider}:{native}")
    variants = ["10.1234/abc", "10.1234/ABC"]
    if not crossref_first:
        variants.reverse()
    assert [i.value for i in hit.identifiers if i.scheme == "doi"] == (
        variants if same_doi else ["10.1234/other"]
    )
    # HAL 的提交日不能作为发表日。合并时允许使用 Crossref 给出的年。
    if same_doi and (crossref_first or provider == "hal"):
        assert hit.metadata.published_date == "2024"
    else:
        assert hit.metadata.published_date == (None if provider == "hal" else "2024-03")


async def test_europepmc_distinguishes_unknown_access_from_explicit_no(httpx_mock):
    records = [
        {"id": str(i), "source": "MED", "title": title, **flags}
        for i, (title, flags) in enumerate(
            [("Unknown", {}), ("Closed", {"isOpenAccess": "N"}), ("Open", {"isOpenAccess": "Y"})],
            start=12345,
        )
    ]
    httpx_mock.add_response(
        url=re.compile(r"https://www\.ebi\.ac\.uk/"),
        json={"hitCount": len(records), "resultList": {"result": records}},
    )
    async with SouWen() as client:
        data = await client.search("study", providers=["europepmc"])
    assert {hit.title: hit.metadata.open_access for hit in data.items} == {
        "Unknown": None,
        "Closed": False,
        "Open": True,
    }


async def test_partial_dates_and_invalid_optional_dois_do_not_drop_papers(httpx_mock):
    dates = ["2024", "2024-02", "2024-02-29T10:00:00Z", "2025-02-29", "2024-13"]
    httpx_mock.add_response(
        url=re.compile(r"https://api\.openaire\.eu/graph/v4/research-products\?"),
        json={
            "results": [
                {"mainTitle": f"Product {i}", "publicationDate": value, "id": f"openaire:record{i}"}
                for i, value in enumerate(dates)
            ]
        },
    )
    httpx_mock.add_response(
        url=re.compile(r"https://www\.osti\.gov/"),
        json=[
            {
                "osti_id": str(12345 + i),
                "title": f"Study {i}",
                "publication_date": value,
                "doi": doi,
            }
            for i, (value, doi) in enumerate(
                zip(
                    dates,
                    [None, "not a DOI", "10.1000/" + "x" * 513, "doi:10.1234/valid", "10.1/no"],
                    strict=True,
                )
            )
        ],
    )
    async with SouWen() as client:
        data = await client.search("test", providers=["osti", "openaire"], limit=10)
    assert not data.meta.failed and len(data.items) == 10
    for hit in data.items:
        i = int(hit.title.split()[-1])
        assert hit.metadata.published_date == ["2024", "2024-02", "2024-02-29", None, None][i]
        assert [v.value for v in hit.identifiers if v.scheme == "doi"] == (
            ["10.1234/valid"] if hit.title == "Study 3" else []
        )


@pytest.mark.parametrize("entry", ["sdk", "cli", "http"])
def test_pubmed_mixed_abstracts_and_date_precision(entry, httpx_mock, http, capsys):
    rows = [
        (
            "123",
            "<Month>Feb</Month><Day>29</Day>",
            "<Abstract><AbstractText>Text</AbstractText></Abstract>",
        ),
        ("124", "<Month>3</Month>", ""),
        ("125", "", "<Abstract><AbstractText>  </AbstractText></Abstract>"),
    ]
    ids = "".join(f"<Id>{pmid}</Id>" for pmid, *_ in rows)
    articles = "".join(
        f"<PubmedArticle><MedlineCitation><PMID>{pmid}</PMID><Article>"
        f"<Journal><JournalIssue><PubDate><Year>2024</Year>{date}</PubDate></JournalIssue></Journal>"
        f"<ArticleTitle>Study {pmid}</ArticleTitle>{abstract}</Article></MedlineCitation>"
        f'<PubmedData><ArticleIdList><ArticleId IdType="doi">10.1234/{pmid}</ArticleId>'
        "</ArticleIdList></PubmedData></PubmedArticle>"
        for pmid, date, abstract in rows
    )
    for step, xml in [
        ("esearch", f"<eSearchResult><Count>3</Count><IdList>{ids}</IdList></eSearchResult>"),
        ("efetch", f"<PubmedArticleSet>{articles}</PubmedArticleSet>"),
    ]:
        httpx_mock.add_response(
            url=re.compile(
                r"https://eutils\.ncbi\.nlm\.nih\.gov/entrez/eutils/" + step + r"\.fcgi\?"
            ),
            text=xml,
            headers={"Content-Type": "application/xml"},
        )
    request = {"query": "study", "providers": ["pubmed"]}

    async def native():
        async with SouWen() as client:
            return (await client.search(**request)).model_dump(mode="json")

    if entry == "sdk":
        data = asyncio.run(native())
    elif entry == "cli":
        data = from_cli(capsys, "search", "study", "--provider", "pubmed")
    else:
        response = http.post("/search", json={**request, "detailed": True})
        assert response.status_code == 200
        data = response.json()
    assert data["stats"]["returned"] == data["counts"][0]["matched"] == 3
    assert [(r["id"], r["snippet"], r["metadata"]["published_date"]) for r in data["items"]] == [
        ("pmid:123", "Text", "2024-02-29"),
        ("pmid:124", None, "2024-03"),
        ("pmid:125", None, "2024"),
    ]


def test_news_metadata_survives_projection():
    from souwen.platform.provider_spec import web_search_projection
    from souwen.platform.provider_spi import RequestContext
    from souwen.providers.runtime_clients.models import WebSearchResponse
    from souwen.providers.runtime_clients.web.news_rss import parse_feed
    from souwen.results import SearchHit

    body = b"""<rss><channel><item><title>Story</title><link>https://example.org/article</link>
        <source>Local News</source><pubDate>Wed, 01 Jan 2025 15:00:00 GMT</pubDate>
        </item></channel></rss>"""
    source = "bing_news"
    response = WebSearchResponse(
        source=source, query="q", results=parse_feed(body, 1, source), total_results=1
    )
    page = web_search_projection(source, strict_page=False)(
        response, 1, RequestContext(request_id="news")
    )
    info = SearchHit.from_item(page.items[0], 1).metadata
    assert info.publisher == "Local News" and info.published_date == "2025-01-01"


def test_detailed_file_output_keeps_metadata_and_never_overwrites(monkeypatch, capsys, tmp_path):
    from souwen.modules.fetch.application.reader import FetchPage

    async def fetch(self, url, **kwargs):
        return FetchPage("Example", url, "甲😀", 3, 0, 2, "direct", ("builtin-fetch",))

    monkeypatch.setattr(AgentRuntime, "fetch", fetch)
    target = tmp_path / "page.txt"
    args = ["fetch", URL, "--output", str(target)]
    data = from_cli(capsys, *args)
    assert target.read_text(encoding="utf-8") == "甲😀" and "content" not in data
    assert data["stats"]["returned_chars"] == data["written_chars"] == 2
    assert data["messages"][0]["code"] == "more_content"
    assert cli.main([*args, "--detailed"]) == 2
    failure = capsys.readouterr()
    assert not failure.out and json.loads(failure.err)["code"] == "file_exists"
    assert target.read_text(encoding="utf-8") == "甲😀"


def _page(name, ctx, *, snippet=None, authors=(), year=None, oa=None, citations=None):
    item = SearchItem(
        id=name,
        title="Example",
        snippet=snippet,
        provenance=(Provenance(provider=name, outcome="success"),),
        attributes=SearchAttributes(
            year=year,
            authors=authors,
            open_access=oa,
            citation_count=citations,
            identifiers=(SearchIdentifier(scheme="doi", value="10.1234/example"),),
        ),
    )
    return SearchPage(
        items=(item,), page=PageInfo(limit=1, total=5), meta=SearchMeta(), context=ctx
    )


async def test_enrichment_in_both_orders_and_retry_cooldown(monkeypatch):
    async def execute(self, adapter, request, ctx, execution):
        if adapter == "arxiv-search":
            raise ProviderError(ProviderErrorCode.RATE_LIMITED, retry_after_seconds=60)
        if adapter == "crossref-search":
            return _page("crossref", ctx)
        return _page(
            "openalex", ctx, year=2025, authors=("Ada",), snippet="Abstract", oa=False, citations=23
        )

    monkeypatch.setattr(ProviderManager, "execute", execute)
    async with SouWen() as client:
        for i, sources in enumerate([["crossref", "openalex"], ["openalex", "crossref"]]):
            result = await client.search("q", providers=[*sources, "arxiv"])
            (hit,) = result.items
            assert (hit.snippet, hit.authors, hit.year) == ("Abstract", ("Ada",), 2025)
            assert hit.metadata.citation_count == 23 and hit.metadata.open_access is False
            assert hit.citation_counts == {"openalex": 23}
            assert result.meta.partial and result.meta.failed[0].code == "rate_limited"
            assert result.meta.failed[0].retry_after_seconds > 0
            assert ("arxiv" in result.meta.attempted) is (i == 0)
            assert [m.code for m in result.messages] == ["partial_results", "more_matches"]
            assert hit.field_sources.get("citation_count") == ("openalex" if not i else None)


async def test_early_stop_is_distinct_from_failure(monkeypatch):
    async def execute(self, adapter, request, ctx, execution):
        if adapter == "crossref-search":
            await asyncio.Event().wait()
        return _page(adapter.removesuffix("-search"), ctx)

    monkeypatch.setattr(ProviderManager, "execute", execute)
    async with SouWen() as client:
        result = await client.search("q", domain="paper", limit=1)
    assert not result.meta.partial and not result.meta.failed
    assert result.meta.attempted == result.meta.requested[:3]
    assert result.meta.cancelled == ("crossref",)
    assert result.meta.skipped == result.meta.requested[3:]
    assert [item.code for item in result.messages] == ["early_stop", "more_matches"]


def test_fetch_metadata_survives_cache_and_pagination(http, capsys, monkeypatch):
    calls = []
    retrieved = datetime(2026, 1, 1, tzinfo=timezone.utc)

    async def fetch(self, request, context, execution):
        calls.append(request)
        page = ProviderFetchResult(
            target=URL,
            final_url=URL,
            title="Example",
            status="success",
            content="甲😀乙",
            content_metadata=ContentMetadata(
                media_type="text/html",
                charset="utf-8",
                language="zh",
                author="Ada",
                site_name="Example",
                retrieved_at=retrieved,
                archived=True,
                archived_at=datetime(2025, 1, 1, tzinfo=timezone.utc),
                archive_url=f"https://web.archive.org/web/20250101000000/{URL}",
                quality="low",
                truncated=True,
            ),
            provenance=(
                Provenance(provider="builtin-fetch", outcome="failed"),
                Provenance(provider="wayback", outcome="success"),
            ),
        )
        return FetchBatch(items=(page,), meta=FetchMeta(partial=True), context=context)

    monkeypatch.setattr(FetchModuleService, "fetch", fetch)

    async def native():
        async with SouWen() as client:
            first = await client.fetch(URL, max_chars=2)
            assert isinstance(first, FetchResult)
            last = await client.fetch(URL, start=first.next_start)
            assert last.content == "乙" and last.next_start is None and last.truncated
            assert not first.meta.cached and last.meta.cached and last.stats.returned_chars == 1
            assert last.meta == first.meta.model_copy(update={"cached": True})
            assert "more_content" not in {m.code for m in last.messages}
            return first.model_dump(mode="json")

    data = stable(asyncio.run(native()))
    assert len(calls) == 1
    assert data["stats"]["returned_chars"] == data["next_start"] == 2
    assert data["meta"]["attempted"] == ["builtin-fetch", "wayback"]
    assert data["meta"]["archived_at"].startswith("2025-01-01") and data["meta"]["partial"]
    assert data["meta"]["author"] == "Ada" and data["meta"]["language"] == "zh"
    assert [m["code"] for m in data["messages"]] == [
        "archive_snapshot",
        "low_quality",
        "source_truncated",
        "more_content",
    ]
    assert stable(from_cli(capsys, "fetch", URL, "--max-chars", "2")) == data
    body = {"url": URL, "max_chars": 2}
    assert stable(http.post("/fetch", json={**body, "detailed": True}).json()) == data
    assert "meta" not in http.post("/fetch", json=body).json()
    assert len(calls) == 3
