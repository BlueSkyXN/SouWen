"""v2 public import surface tests."""

import importlib
import pytest


def test_new_public_import_surface():
    """包根同时支持原文本入口和原生结构化客户端。"""
    import souwen

    from souwen.common_runtime.provider_support.http_client import SouWenHttpClient
    from souwen.common_runtime.provider_support.scraper.base import BaseScraper
    from souwen.providers.runtime_clients.local_catalog import LocalCatalog
    from souwen.providers.runtime_clients.web.fetch import validate_fetch_url
    from souwen.providers.fetch_sources.wayback.source import WaybackClient

    assert set(souwen.__all__) == {
        "__version__",
        "fetch",
        "get_agent_runtime",
        "search",
        "SouWen",
        "SouWenError",
        "SouWenConfig",
        "SearchResult",
        "SearchPlan",
        "FetchResult",
        "SearchHit",
        "Message",
        "SourceStat",
        "AgentSourceStatus",
    }
    assert all(getattr(souwen, name) is not None for name in souwen.__all__)
    assert callable(souwen.search)
    assert callable(souwen.fetch)
    assert callable(validate_fetch_url)
    assert SouWenHttpClient.__name__ == "SouWenHttpClient"
    assert BaseScraper.__name__ == "BaseScraper"
    assert WaybackClient.__name__ == "WaybackClient"
    assert LocalCatalog.__name__ == "LocalCatalog"


@pytest.mark.parametrize(
    "name",
    [
        "souwen.registry",
        "souwen.core",
        "souwen.paper",
        "souwen.patent",
        "souwen.web",
        "souwen.book",
        "souwen.research_output",
        "souwen.local_catalog",
        "souwen.llm",
        "souwen.search",
        "souwen.models",
        "souwen.citations",
        "souwen.doctor",
        "souwen.provenance",
        "souwen.wikisource",
        "souwen.facade",
        "souwen.source_registry",
        "souwen.exceptions",
        "souwen.http_client",
        "souwen.rate_limiter",
        "souwen._parsing",
        "souwen.retry",
        "souwen.fingerprint",
        "souwen.session_cache",
        "souwen.scraper",
        "souwen.scraper.base",
        "souwen.fetch",
        "souwen.fetch.providers",
        "souwen.cn_tech",
        "souwen.social",
        "souwen.video",
        "souwen.developer",
        "souwen.knowledge",
        "souwen.office",
        "souwen.archive",
        "souwen.providers.runtime_clients.web.engines",
        "souwen.providers.runtime_clients.web.api",
        "souwen.providers.runtime_clients.web.self_hosted",
    ],
)
def test_removed_import_surface(name):
    """V1 兼容路径在 V2 中必须不可 import。"""
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module(name)
