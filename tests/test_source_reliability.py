"""来源不可用和多语言代码查询的确定性回归。"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from souwen.agent import AgentRuntime
from souwen.common_runtime.transport import AuthError, RateLimitError
from souwen.config import SouWenConfig
from souwen.providers.information_sources.github.source import GitHubClient
from souwen.providers.information_sources.stackoverflow.source import (
    StackOverflowClient,
    _english_query,
)
from souwen.runtime import build_target_runtime


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("Java 线程池 超时", "Java thread pool timeout"),
        ("C++ 泛型", "C++ generics"),
        ("Python装饰器 原理", "Python decorator internals"),
        ("Vue3 组合式 API", "Vue3 composition API"),
        ("SQL 索引 优化", "SQL index optimization"),
        ("WebSocket 实战", "WebSocket example"),
        ("Rust 入门", "Rust beginner"),
        ("Java 并发 生产环境", "Java 并发 生产环境"),
        ('"Python 装饰器"', '"Python 装饰器"'),
        ("[python] 异步", "[python] 异步"),
        ("site:example.org Rust 缓存", "site:example.org Rust 缓存"),
        ("纯中文查询", "纯中文查询"),
        ("Python async def", "Python async def"),
    ],
)
def test_translation_retains_technical_names_and_unknown_constraints(query, expected):
    assert _english_query(query) == expected


async def test_stackoverflow_uses_one_request_keeps_user_input_and_honors_backoff(monkeypatch):
    response = httpx.Response(200, json={"items": [], "backoff": 30})
    async with StackOverflowClient(api_key="") as client:
        get = AsyncMock(return_value=response)
        monkeypatch.setattr(client, "get", get)
        result = await client.search("Redis 分布式锁", max_results=4)
        assert result.query == "Redis 分布式锁"
        assert get.await_args.kwargs["params"]["q"] == "Redis distributed lock"
        with pytest.raises(RateLimitError) as caught:
            await client.search("a different topic")
        assert 0 < caught.value.retry_after <= 30
        assert get.await_count == 1


async def test_other_stackexchange_sites_keep_the_original_query(monkeypatch):
    async with StackOverflowClient(api_key="") as client:
        get = AsyncMock(return_value=httpx.Response(200, json={"items": []}))
        monkeypatch.setattr(client, "get", get)
        await client.search("Go 并发", site="chinese")
        assert get.await_args.kwargs["params"]["q"] == "Go 并发"


@pytest.mark.parametrize("status", [403, 429])
def test_github_limits_respect_retry_after_even_without_exhaustion_header(status):
    with pytest.raises(RateLimitError) as caught:
        GitHubClient._check_response(httpx.Response(status, headers={"Retry-After": "12"}))
    assert caught.value.retry_after == 12
    with pytest.raises(AuthError):
        GitHubClient._check_response(httpx.Response(403))


async def test_default_code_search_survives_anonymous_quota_exhaustion(monkeypatch):
    """通过实际适配器和合并逻辑，只替换最底层的外部调用。"""
    github = AsyncMock(side_effect=RateLimitError("fixture", retry_after=120))
    stack = AsyncMock(
        return_value=httpx.Response(
            200,
            json={
                "items": [
                    {
                        "title": f"Concurrency example {i}",
                        "link": f"https://stackoverflow.com/questions/{i}/example",
                    }
                    for i in range(100, 104)
                ]
            },
        )
    )
    monkeypatch.setattr(GitHubClient, "get", github)
    monkeypatch.setattr(StackOverflowClient, "get", stack)
    cfg = SouWenConfig()
    agent = AgentRuntime(build_target_runtime(cfg), cfg)
    try:
        for query in ("Go 并发", "Java 线程池"):
            result = await agent.search_detailed(query, domain="code", limit=4)
            assert len(result.page.items) == 4
            assert result.page.meta.partial
            assert [(e.provider, e.code) for e in result.page.meta.failed] == [
                ("github", "rate_limited")
            ]
            assert result.page.meta.succeeded == ("stackoverflow",)
            assert result.counts[0].matched is None
        assert github.await_count == 1
        assert [c.kwargs["params"]["q"] for c in stack.await_args_list] == [
            "Go concurrency",
            "Java thread pool",
        ]
    finally:
        await agent.close()


def test_europepmc_retains_good_items_when_another_record_is_incomplete():
    from souwen.providers.information_sources.europepmc.source import _project
    from souwen.platform.provider_spi import RequestContext

    item = SimpleNamespace(
        source="europepmc",
        title="Working article",
        raw={"id": "123"},
        source_url="https://europepmc.org/article/MED/123",
        abstract=None,
        year=2026,
        authors=[SimpleNamespace(name="Ada"), SimpleNamespace(name="Ada ")],
        citation_count=3,
    )
    page = _project(
        SimpleNamespace(
            source="europepmc",
            page=1,
            per_page=2,
            total_results=40,
            results=[SimpleNamespace(source_url=""), item],
        ),
        2,
        RequestContext(request_id="validity"),
    )
    assert len(page.items) == 1 and page.items[0].rank == 1
    assert page.items[0].attributes.authors == ("Ada",)
    assert page.page.total == 40


async def test_yahoo_remains_explicitly_selectable_without_slowing_default_selection():
    from souwen.platform.provider_spi import ProviderRef, SearchRequest

    cfg = SouWenConfig()
    runtime = build_target_runtime(cfg)
    try:
        selector = runtime.services.search._selector
        defaults = selector.select_default(SearchRequest(query="fixture", domains=("web",)))
        assert "yahoo" not in [s.provider.id for s in defaults]
        (yahoo,) = selector.select_explicit((ProviderRef(id="yahoo", kind="search"),))
        assert yahoo.provider.id == "yahoo"
    finally:
        await runtime.close()
