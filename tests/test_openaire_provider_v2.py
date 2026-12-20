from __future__ import annotations

import pytest

from souwen.providers.runtime_clients.models import SearchResponse
from souwen.providers.information_sources.openaire.source import OpenAireClient
from souwen.platform.provider_spi import ExecutionContext, RequestContext, SearchRequest
from souwen.providers.information_sources.openaire import (
    OPENAIRE_PROVIDER_MANIFEST,
    OPENAIRE_PROVIDER_SPEC,
    OpenAireSearchProvider,
)


class _Client:
    def __init__(self, response: SearchResponse) -> None:
        self.response = response

    async def search(self, *_args, **_kwargs) -> SearchResponse:
        return self.response


def test_openaire_provider_v2_declares_optional_bearer_secret() -> None:
    assert OPENAIRE_PROVIDER_SPEC.auth.reference == "OPENAIRE_API_KEY"
    assert OPENAIRE_PROVIDER_SPEC.auth.required is False
    assert OPENAIRE_PROVIDER_MANIFEST.secrets.optional_references == ("OPENAIRE_API_KEY",)


@pytest.mark.asyncio
async def test_openaire_pdf_result_without_doi_keeps_stable_openaire_identity() -> None:
    paper = OpenAireClient._parse_result(
        {
            "header": {"dri:objIdentifier": "openaire:stable-b2"},
            "metadata": {
                "oaf:entity": {
                    "oaf:result": {
                        "title": {"$": "Repository result", "@classid": "main title"},
                        "children": {
                            "instance": [
                                {
                                    "webresource": [
                                        {"url": {"$": "https://repository.example/paper.pdf"}}
                                    ]
                                }
                            ]
                        },
                    }
                }
            },
        }
    )
    assert paper.source_url == "https://repository.example/paper.pdf"
    assert paper.raw["openaire_id"] == "openaire:stable-b2"

    page = await OpenAireSearchProvider(
        _Client(
            SearchResponse(
                query="repository",
                source="openaire",
                total_results=1,
                page=1,
                per_page=10,
                results=[paper],
            )
        )
    ).search(
        SearchRequest(query="repository", domains=("paper",)),
        RequestContext(request_id="openaire-pdf"),
        ExecutionContext.with_timeout(5),
    )

    assert page.items[0].id == "openaire:openaire:stable-b2"
    assert str(page.items[0].url) == (
        "https://explore.openaire.eu/search/publication?pid=openaire:stable-b2"
    )


async def test_graph_v4_uses_fulltext_and_preserves_valid_rows(httpx_mock):
    from souwen.platform.provider_spi import SearchPageRequest

    httpx_mock.add_response(
        json={
            "header": {"numFound": 42, "page": 1, "pageSize": 5},
            "results": [
                {"id": "bad-no-title"},
                {"mainTitle": "Missing identifier"},
                {
                    "mainTitle": "Graph methods",
                    "id": "doi_dedup___::abc",
                    "publicationDate": "2025-01-20",
                    "authors": [
                        {"fullName": "Lee A."},
                        {"fullName": "Lee A."},
                        {"fullName": "Lee B."},
                    ],
                    "language": {"code": "eng"},
                    "type": "publication",
                    "descriptions": ["Example abstract"],
                    "pids": [{"scheme": "doi", "value": "10.1234/GRAPH"}],
                },
                {"id": "archive_____::123", "mainTitle": "Dataset", "pids": [], "type": "dataset"},
            ],
        }
    )
    async with OpenAireClient() as client:
        result = await OpenAireSearchProvider(client).search(
            SearchRequest(
                query="graph methods", domains=("paper",), page=SearchPageRequest(limit=5)
            ),
            RequestContext(request_id="openaire-graph"),
            ExecutionContext.with_timeout(5),
        )
    (req,) = httpx_mock.get_requests()
    assert (
        req.url.path
        == OPENAIRE_PROVIDER_SPEC.transport.operations[0].endpoint
        == "/graph/v4/research-products"
    )
    assert dict(req.url.params) == {"search": "graph methods", "page": "1", "page_size": "5"}
    assert result.page.total == 42
    first, second = result.items
    assert first.id == "doi:10.1234/graph" and first.attributes.year == 2025
    assert first.attributes.authors == ("Lee A.", "Lee B.")
    assert first.snippet == "Example abstract" and first.attributes.language == "eng"
    assert second.id == "openaire:archive_____::123"


@pytest.mark.parametrize("payload", [{"message": "no endpoint"}, {"results": [{}]}])
async def test_invalid_graph_response_is_not_an_empty_search(httpx_mock, payload):
    from souwen.common_runtime.provider_support.exceptions import ParseError

    httpx_mock.add_response(json=payload)
    async with OpenAireClient() as client:
        with pytest.raises(ParseError):
            await client.search("query")
