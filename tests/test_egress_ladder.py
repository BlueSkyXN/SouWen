"""Deterministic tests for the egress ladder (SPEC 5.1-5.3, 5.5)."""

from __future__ import annotations

import asyncio

import pytest

from souwen.common_runtime.egress import (
    EgressLevel,
    EgressMemory,
    EgressPlanner,
    egress_bounds_for,
)
from souwen.common_runtime.provider_support.exceptions import (
    RateLimitError,
    SourceUnavailableError,
)


@pytest.fixture(autouse=True)
def _registered_manifest_bounds():
    """把内置 manifest 的 min/max_egress 声明注入注册表（agent 门面启动前）。"""

    from souwen.providers.catalog import register_manifest_egress_bounds

    register_manifest_egress_bounds()


def test_bounds_default_and_browser_capable() -> None:
    # manifest 声明驱动（SPEC 5.2）：arxiv 声明 max=impersonate（proxy_supported=False
    # 的源诚实化——它们从未被解析出代理）；baidu 声明 max=browser。
    default = egress_bounds_for("arxiv")
    assert default.min_level is EgressLevel.IMPERSONATE
    assert default.max_level is EgressLevel.IMPERSONATE

    browser = egress_bounds_for("baidu")
    assert browser.max_level is EgressLevel.BROWSER

    # 未声明/内部 id 回退默认边界（min=impersonate, max=proxy）
    fallback = egress_bounds_for("not-a-source")
    assert fallback.max_level is EgressLevel.PROXY


def test_memory_starts_at_min_and_climbs_after_failure() -> None:
    memory = EgressMemory(clock=lambda: 0.0)
    bounds = egress_bounds_for("baidu")

    assert memory.next_level("example.com", bounds) is EgressLevel.IMPERSONATE
    memory.remember_failure("example.com", EgressLevel.IMPERSONATE)
    assert memory.next_level("example.com", bounds) is EgressLevel.PROXY
    # PROXY 成功后成为记忆中的起点
    memory.remember_success("example.com", EgressLevel.PROXY)
    assert memory.next_level("example.com", bounds) is EgressLevel.PROXY
    # PROXY 新失败 → 跳过一次，升到 BROWSER
    memory.remember_failure("example.com", EgressLevel.PROXY)
    assert memory.next_level("example.com", bounds) is EgressLevel.BROWSER


def test_planner_skips_unavailable_levels() -> None:
    memory = EgressMemory(clock=lambda: 0.0)
    bounds = egress_bounds_for("duckduckgo")
    memory.remember_failure("example.com", EgressLevel.IMPERSONATE)
    memory.remember_failure("example.com", EgressLevel.PROXY)
    planner = EgressPlanner(
        memory,
        proxy_provider=lambda: None,
        browser_available=lambda: False,
    )

    decision = planner.plan("example.com", bounds)

    # SPEC 5.5：浏览器缺失时阶梯在前三级内工作；无代理时 PROXY 不可执行，
    # 有效天花板是 IMPERSONATE，不假称使用了更高级别。
    assert decision.level is EgressLevel.IMPERSONATE
    assert decision.reason == "remembered-or-min"


def test_planner_uses_proxy_when_configured() -> None:
    memory = EgressMemory(clock=lambda: 0.0)
    bounds = egress_bounds_for("yahoo")  # proxy_supported=True → max=proxy
    memory.remember_failure("api.example.org", EgressLevel.IMPERSONATE)
    planner = EgressPlanner(
        memory,
        proxy_provider=lambda: "socks5://localhost:1080",
        browser_available=lambda: False,
    )

    decision = planner.plan("api.example.org", bounds)

    assert decision.level is EgressLevel.PROXY
    assert decision.proxy == "socks5://localhost:1080"


def test_planner_ceiling_respects_max_level() -> None:
    memory = EgressMemory(clock=lambda: 0.0)
    bounds = egress_bounds_for("yahoo")  # max = PROXY
    memory.remember_failure("api.example.org", EgressLevel.IMPERSONATE)
    planner = EgressPlanner(
        memory,
        proxy_provider=lambda: None,
        browser_available=lambda: True,
    )

    decision = planner.plan("api.example.org", bounds)

    # SPEC 5.5：无代理时 PROXY 不可执行，有效天花板降到 IMPERSONATE
    assert decision.level is EgressLevel.IMPERSONATE
    assert planner.effective_bounds(bounds).max_level is EgressLevel.IMPERSONATE


@pytest.mark.parametrize(
    ("source", "global_proxy", "policy", "expected"),
    [
        *[
            (name, "http://global.test:8000", "none", [None])
            for name in (
                "so360",
                "yahoo_japan",
                "baidu",
                "brave",
                "yahoo",
                "google_news",
                "bing_news",
                "coolapk",
            )
        ],
        (
            "so360",
            "http://global.test:8000",
            "http://source.test:8001",
            [None, "http://source.test:8001"],
        ),
        ("so360", None, "http://source.test:8001", [None, "http://source.test:8001"]),
        ("so360", "http://global.test:8000", "inherit", [None, "http://global.test:8000"]),
    ],
)
async def test_runtime_proxy_policy_reaches_transport_on_403(
    monkeypatch, source, global_proxy, policy, expected
):
    from unittest.mock import AsyncMock

    from souwen.agent import AgentRuntime
    from souwen.common_runtime.egress import planner
    from souwen.common_runtime.provider_support.scraper.base import BaseScraper
    from souwen.config import SouWenConfig
    from souwen.platform.provider_spi import ProviderError
    from souwen.server.v2_runtime import build_target_runtime, search_domains_by_provider

    calls = []
    cfg = SouWenConfig(proxy=global_proxy, sources={source: {"proxy": policy}})
    shared = EgressPlanner(
        EgressMemory(), proxy_provider=cfg.get_proxy, browser_available=lambda: False
    )
    monkeypatch.setattr(planner, "_planner", shared)

    def session(self, *, proxy):
        calls.append(proxy)
        return AsyncMock(request=AsyncMock(return_value=_FakeResponse(403)))

    monkeypatch.setattr(BaseScraper, "_lazy_curl", session)
    monkeypatch.setattr(BaseScraper, "_polite_delay", AsyncMock())
    runtime = AgentRuntime(build_target_runtime(cfg), cfg)
    try:
        domain = search_domains_by_provider()[source]
        for _ in range(2):
            calls.clear()
            try:
                result = await runtime.search("query", domain=domain, providers=(source,))
            except ProviderError:
                pass
            else:
                assert not result.results
            assert calls == expected
            # 再次请求可能直接从上次失败后的最高级别开始。
            expected = expected[-1:]
    finally:
        await runtime.close()


def test_effective_bounds_lower_ceiling_without_browser() -> None:
    memory = EgressMemory(clock=lambda: 0.0)
    bounds = egress_bounds_for("duckduckgo")  # max = BROWSER
    planner = EgressPlanner(
        memory,
        proxy_provider=lambda: "socks5://localhost:1080",
        browser_available=lambda: False,
    )

    # Chromium 缺失：browser 级不参与，天花板回到 PROXY
    assert planner.effective_bounds(bounds).max_level is EgressLevel.PROXY


def test_warp_reload_applies_to_inherited_proxy_only(monkeypatch):
    from souwen.config import SouWenConfig
    from souwen.providers.information_sources.so360.source import MANIFEST
    from souwen import runtime as v2_runtime

    for policy in ("inherit", "none", "http://source.test:8001"):
        config = SouWenConfig(warp_enabled=True, sources={"so360": {"proxy": policy}})
        current = config
        monkeypatch.setattr(v2_runtime, "get_config", lambda: current)
        resolve = v2_runtime._proxy_resolver(config, MANIFEST)
        current = config.model_copy(update={"proxy": "socks5://localhost:1080"})
        assert resolve() == current.resolve_proxy("so360")


async def test_explicit_wait_on_later_page_preserves_results_and_pauses_the_source(monkeypatch):
    from unittest.mock import AsyncMock

    import httpx

    from souwen.providers.information_sources.duckduckgo_news.source import DuckDuckGoNewsClient

    first = httpx.Response(200, json={"results": [{"title": "One"}], "next": "/news.js?s=5"})
    limited = httpx.Response(429, headers={"Retry-After": "30"})
    async with DuckDuckGoNewsClient() as client:
        request = AsyncMock(side_effect=[first, limited])
        monkeypatch.setattr(client, "_do_request", request)
        monkeypatch.setattr(client, "_polite_delay", AsyncMock())
        assert await client._paginated_search("sample", {}, 5) == [{"title": "One"}]
        with pytest.raises(RateLimitError) as caught:
            await client._get_vqd("next")
        assert 0 < caught.value.retry_after <= 30
        assert request.await_count == 2


class _FakeResponse:
    def __init__(self, status_code: int = 200, text: str = "ok") -> None:
        self.status_code = status_code
        self.text = text
        self.headers: dict[str, str] = {}
        self.extensions: dict[str, str] = {}


@pytest.mark.parametrize("ladder", [True, False])
async def test_429_backoff_counts_time_already_spent_waiting(monkeypatch, ladder):
    from types import SimpleNamespace

    from souwen.common_runtime.provider_support.scraper import base
    from souwen.providers.fetch_sources.wayback.source import WaybackClient

    now = 0.0
    attempts = []

    async def delay(seconds):
        nonlocal now
        now += seconds

    async def send(*args, **kwargs):
        attempts.append(now)
        return _FakeResponse(429 if len(attempts) <= 2 else 200)

    monkeypatch.setattr(base, "time", SimpleNamespace(monotonic=lambda: now))
    monkeypatch.setattr(
        base, "asyncio", SimpleNamespace(sleep=delay, TimeoutError=asyncio.TimeoutError)
    )
    async with WaybackClient() as client:
        client._egress_enabled = ladder
        client.min_delay = client.max_delay = 1.0
        client._backoff_multiplier = 4.0
        monkeypatch.setattr(client, "_do_request", send)
        await client._fetch("https://web.archive.org/web/one")
        # 每个间隔已覆盖指数重试和自适应等待两者，不能再把它们相加。
        assert attempts == [4.0, 12.0, 28.0]
        now += 20.0
        await client._fetch("https://web.archive.org/web/two")
        # 前一个请求已结束 20 秒，仍保留普通请求的最小间隔。
        assert attempts[-1] == 49.0


class _ScraperHarness:
    """Drive BaseScraper._fetch with a fake _do_request per level."""

    def __init__(self, monkeypatch, engine_name: str, behavior: dict) -> None:
        from souwen.common_runtime.provider_support.scraper.base import BaseScraper
        from souwen.common_runtime.egress import EgressMemory

        self.calls: list[str] = []
        self.memory = EgressMemory(clock=lambda: 0.0)

        class _Scraper(BaseScraper):
            ENGINE_NAME = engine_name

        scraper = _Scraper(min_delay=0, max_delay=0, max_retries=1, follow_redirects=False)
        scraper._egress_planner = EgressPlanner(
            self.memory,
            proxy_provider=lambda: behavior.get("proxy_url"),
            browser_available=lambda: False,
        )
        self.behavior = behavior
        self.scraper = scraper

        async def fake_do_request(method, url, params, headers, data=None, *, egress_level=None):
            label = getattr(egress_level, "label", "legacy")
            self.calls.append(label)
            outcome = behavior.get(label)
            if outcome == "fail":
                raise SourceUnavailableError(f"simulated failure at {label}")
            if outcome == "rate":
                raise RateLimitError("simulated rate limit")
            return _FakeResponse()

        monkeypatch.setattr(scraper, "_do_request", fake_do_request)

    def fetch(self, url: str = "https://example.com/search?q=x"):
        return asyncio.run(self.scraper._fetch(url))


def test_scraper_fetch_climbs_on_failure_and_tags_success(monkeypatch) -> None:
    harness = _ScraperHarness(
        monkeypatch,
        "baidu",
        {"impersonate": "fail", "proxy": "ok", "proxy_url": "socks5://localhost:1080"},
    )

    resp = harness.fetch()

    assert harness.calls == ["impersonate", "proxy"]
    assert resp.extensions["souwen_egress"] == "proxy"
    assert harness.memory.status("example.com")["best_level"] == "proxy"


def test_scraper_fetch_succeeds_without_climbing(monkeypatch) -> None:
    harness = _ScraperHarness(monkeypatch, "arxiv", {"impersonate": "ok"})

    resp = harness.fetch()

    assert harness.calls == ["impersonate"]
    assert resp.extensions["souwen_egress"] == "impersonate"


def test_scraper_fetch_raises_after_exhausting_climbs(monkeypatch) -> None:
    harness = _ScraperHarness(
        monkeypatch,
        "yahoo",
        {"impersonate": "fail", "proxy": "fail", "proxy_url": "socks5://localhost:1080"},
    )

    with pytest.raises(SourceUnavailableError):
        harness.fetch()

    assert harness.calls == ["impersonate", "proxy"]


def test_scraper_fetch_rate_limit_eligible_for_climb(monkeypatch) -> None:
    harness = _ScraperHarness(
        monkeypatch,
        "yahoo",
        {"impersonate": "rate", "proxy": "ok", "proxy_url": "socks5://localhost:1080"},
    )

    resp = harness.fetch()

    assert harness.calls == ["impersonate", "proxy"]
    assert resp.extensions["souwen_egress"] == "proxy"


def test_scraper_fetch_403_response_counts_as_failure(monkeypatch) -> None:
    from souwen.common_runtime.provider_support.scraper.base import BaseScraper
    from souwen.common_runtime.egress import EgressMemory

    memory = EgressMemory(clock=lambda: 0.0)
    calls: list[str] = []

    class _Scraper(BaseScraper):
        ENGINE_NAME = "bing"

    scraper = _Scraper(min_delay=0, max_delay=0, max_retries=1, follow_redirects=False)
    scraper._egress_planner = EgressPlanner(
        memory,
        proxy_provider=lambda: "socks5://localhost:1080",
        browser_available=lambda: False,
    )

    async def fake_do_request(method, url, params, headers, data=None, *, egress_level=None):
        label = getattr(egress_level, "label", "legacy")
        calls.append(label)
        if label == "impersonate":
            return _FakeResponse(status_code=403)
        return _FakeResponse()

    scraper._do_request = fake_do_request  # type: ignore[method-assign]

    resp = asyncio.run(scraper._fetch("https://www.bing.com/search?q=x"))

    assert calls == ["impersonate", "proxy"]
    assert resp.extensions["souwen_egress"] == "proxy"


def test_resolved_target_climbs_direct_to_proxy_via_override(monkeypatch) -> None:
    """解析请求（IP-pin 路径）接入阶梯：直连被拒后经 proxy_override 用代理重试。

    builtin 正文抓取走 _fetch(_resolved_target=...)；此前该路径完全绕过
    planner，直连失败不会升级（复核 20261114 3.2 指出）。
    """

    from souwen.common_runtime.provider_support.scraper.base import BaseScraper
    from souwen.common_runtime.egress import EgressMemory
    from souwen.common_runtime.security import ResolvedFetchTarget

    memory = EgressMemory(clock=lambda: 0.0)
    seen_overrides: list[str | None] = []

    class _Scraper(BaseScraper):
        ENGINE_NAME = "bing"

    scraper = _Scraper(min_delay=0, max_delay=0, max_retries=1, follow_redirects=False)
    scraper._proxy = "socks5://localhost:1080"
    scraper._egress_planner = EgressPlanner(
        memory,
        proxy_provider=lambda: "socks5://localhost:1080",
        browser_available=lambda: False,
    )

    async def fake_resolved(
        method, target, params, headers, data=None, *, proxy_override=None, _max_response_bytes=None
    ):  # noqa: E501
        seen_overrides.append(proxy_override)
        # 第一跳（IMPERSRONATE 探测，显式直连 ""）被拒；PROXY 级带代理成功
        if proxy_override == "":
            return _FakeResponse(status_code=403)
        return _FakeResponse()

    scraper._do_resolved_request = fake_resolved  # type: ignore[method-assign]

    target = ResolvedFetchTarget(
        original_url="https://www.bing.com/page",
        connect_url="https://1.1.1.1/page",
        host_header="www.bing.com",
        sni_hostname="www.bing.com",
    )

    resp = asyncio.run(scraper._fetch("https://www.bing.com/page", _resolved_target=target))

    # 第一跳直连（显式空串覆盖默认代理），失败后升级 PROXY 用真代理
    assert seen_overrides == ["", "socks5://localhost:1080"]
    assert resp.extensions["souwen_egress"] == "proxy"


def test_resolved_target_without_proxy_falls_back_to_legacy_retry(monkeypatch) -> None:
    """无代理时解析请求起步级即天花板：保持 legacy 重试语义（不进阶梯）。"""

    from souwen.common_runtime.provider_support.scraper.base import BaseScraper
    from souwen.common_runtime.egress import EgressMemory
    from souwen.common_runtime.security import ResolvedFetchTarget

    memory = EgressMemory(clock=lambda: 0.0)
    calls: list[str | None] = []

    class _Scraper(BaseScraper):
        ENGINE_NAME = "arxiv"

    scraper = _Scraper(min_delay=0, max_delay=0, max_retries=2, follow_redirects=False)
    scraper._proxy = None
    scraper._egress_planner = EgressPlanner(
        memory,
        proxy_provider=lambda: None,
        browser_available=lambda: False,
    )

    async def fake_resolved(
        method, target, params, headers, data=None, *, proxy_override=None, _max_response_bytes=None
    ):  # noqa: E501
        calls.append(proxy_override)
        if len(calls) == 1:
            return _FakeResponse(status_code=500)
        return _FakeResponse()

    scraper._do_resolved_request = fake_resolved  # type: ignore[method-assign]

    async def no_delay() -> None:
        return None

    scraper._polite_delay = no_delay  # type: ignore[method-assign]

    import souwen.common_runtime.provider_support.scraper.base as base_module

    real_sleep = base_module.asyncio.sleep

    async def fast_sleep(_delay: float) -> None:
        return None

    base_module.asyncio.sleep = fast_sleep
    try:
        target = ResolvedFetchTarget(
            original_url="https://arxiv.org/abs/1",
            connect_url="https://1.1.1.1/abs/1",
            host_header="arxiv.org",
            sni_hostname="arxiv.org",
        )
        resp = asyncio.run(scraper._fetch("https://arxiv.org/abs/1", _resolved_target=target))
    finally:
        base_module.asyncio.sleep = real_sleep

    # legacy 循环：默认 proxy_override（None → self._proxy），500 重试后成功
    assert calls == [None, None]
    assert resp.status_code == 200


def test_manifest_declared_egress_bounds() -> None:
    """SPEC 5.2：min/max_egress 由源 manifest 声明，不再有中心源 id 清单。"""

    for sid in ("baidu", "brave", "duckduckgo_news", "coolapk"):
        bounds = egress_bounds_for(sid)
        assert bounds.max_level is EgressLevel.BROWSER, sid

    # proxy_supported=True 的源声明 max=proxy
    assert egress_bounds_for("yahoo").max_level is EgressLevel.PROXY
    # proxy_supported=False 的源诚实化 max=impersonate（从不解析代理）
    assert egress_bounds_for("arxiv").max_level is EgressLevel.IMPERSONATE
    # 内部/未知 id 回退默认
    assert egress_bounds_for("").max_level is EgressLevel.PROXY
    assert egress_bounds_for("not-a-source").max_level is EgressLevel.PROXY


def test_network_declaration_rejects_inverted_bounds() -> None:
    from pydantic import ValidationError

    from souwen.platform.manifest_registry.models import NetworkDeclaration

    with pytest.raises(ValidationError):
        NetworkDeclaration(
            egress_hosts=(),
            min_egress="proxy",
            max_egress="impersonate",
            proxy_supported=True,
            browser_required=False,
        )
