from souwen.platform.provider_spec import validate_spec_manifest
from souwen.providers.fetch_sources.wayback import (
    WAYBACK_FETCH_PROVIDER_SPEC,
    WAYBACK_PROVIDER_MANIFEST,
)


def test_wayback_manifest_spec():
    assert (
        validate_spec_manifest(WAYBACK_FETCH_PROVIDER_SPEC, WAYBACK_PROVIDER_MANIFEST)
        is WAYBACK_FETCH_PROVIDER_SPEC
    )
    assert WAYBACK_FETCH_PROVIDER_SPEC.hosts == ("archive.org", "web.archive.org")
    assert set(WAYBACK_PROVIDER_MANIFEST.network.egress_hosts) == {
        "archive.org",
        "web.archive.org",
    }
    assert WAYBACK_FETCH_PROVIDER_SPEC.transport.operations[0].endpoint == "/wayback/available"
    assert (
        WAYBACK_FETCH_PROVIDER_SPEC.additional_transports[0].operations[0].endpoint
        == "/web/:snapshot/:target"
    )


def test_wayback_uses_transport_egress_and_honors_content_limit(mock_public_dns):
    from types import SimpleNamespace
    from souwen.platform.provider_spi import FetchContentOptions, FetchTargetRequest, RequestContext
    from souwen.providers.fetch_sources.wayback.source import _project

    url = "https://example.org/story"
    receipt = SimpleNamespace(
        source="wayback",
        content="archive text " * 100,
        final_url=url,
        raw={"egress": "impersonate"},
    )
    request = FetchTargetRequest(target=url, content=FetchContentOptions(max_code_points=250))
    result = _project(receipt, request, RequestContext(request_id="archived"))
    assert len(result.content) == 250
    assert result.content_metadata.truncated
    assert result.content_metadata.egress == "impersonate"


def test_wayback_snapshot_time_and_article_date_are_independent(mock_public_dns):
    from datetime import datetime, timezone
    from types import SimpleNamespace

    from souwen.platform.provider_spi import FetchTargetRequest, RequestContext
    from souwen.providers.fetch_sources.wayback.source import _project

    url = "https://example.org/story"
    archive = f"https://web.archive.org/web/20250101123000/{url}"
    receipt = SimpleNamespace(
        source="wayback",
        content="archive text " * 40,
        final_url=url,
        published_date="2025-01-01",
        raw={"timestamp": "20250101123000", "archive_url": archive},
    )
    request = FetchTargetRequest(target=url)
    ctx = RequestContext(request_id="archive")
    metadata = _project(receipt, request, ctx).content_metadata
    assert metadata.archived and metadata.archive_url == archive
    assert metadata.archived_at == datetime(2025, 1, 1, 12, 30, tzinfo=timezone.utc)
    assert metadata.published_date is None
    receipt.raw.update(
        archive_url=archive + "-unrelated",
        article_date="2024-05-02",
        language="es",
        sitename="News",
    )
    metadata = _project(receipt, request, ctx).content_metadata
    assert metadata.archive_url is None and metadata.published_date == "2024-05-02"
    assert (metadata.language, metadata.site_name) == ("es", "News")
    receipt.raw.update(timestamp="20251301250000")
    assert _project(receipt, request, ctx).content_metadata.archived_at is None
