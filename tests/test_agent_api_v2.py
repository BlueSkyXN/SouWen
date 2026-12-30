"""Agent HTTP/MCP surface, auth, limiter, and runtime composition tests."""

from __future__ import annotations

from dataclasses import dataclass

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from souwen.config import SouWenConfig
from souwen.modules.fetch.application.reader import FetchPage
from souwen.modules.search.application.projection import (
    CompactSearchItem,
    CompactSearchSummary,
    format_search_summary,
)
from souwen.platform.provider_spi import ProviderError, ProviderErrorCode, SearchRequest
from souwen.server.agent_api import create_agent_api_router
from souwen.server.auth import check_target_user_auth
from souwen.server.limiter import rate_limit_target_data
from souwen.server.v2_runtime import (
    RuntimeMetadata,
    TargetRuntime,
    build_target_runtime,
)


class _FakeAgentRuntime:
    """Deterministic agent runtime double shared by all entry-point tests."""

    def __init__(
        self,
        summary: CompactSearchSummary | None = None,
        page: FetchPage | None = None,
        search_error: ProviderError | None = None,
    ) -> None:
        self.summary = summary or CompactSearchSummary(
            results=(
                CompactSearchItem(
                    title="Attention Is All You Need",
                    url="https://arxiv.org/abs/1706.03762",
                    snippet="We propose the Transformer.",
                    year=2017,
                    authors=("Vaswani", "Shazeer"),
                ),
            ),
            sources=("openalex",),
        )
        self.page = page or FetchPage(
            title="Example",
            url="https://example.com/a",
            content="body",
            total_chars=4,
            start=0,
            next_start=None,
            egress="direct",
            sources=("builtin-fetch",),
        )
        self.search_error = search_error
        self.search_calls: list[dict] = []

    async def search(self, query, *, domain="web", limit=8, providers=None):
        self.search_calls.append({"query": query, "domain": domain, "limit": limit})
        if self.search_error is not None:
            raise self.search_error
        return self.summary

    async def fetch(self, url, *, max_chars=20000, start=0, provider=None):
        return self.page

    def sources(self):
        return (
            _SourceStatus(
                id="openalex",
                kind="search",
                domain="paper",
                availability="available",
                reason="available",
            ),
        )


@dataclass(frozen=True)
class _SourceStatus:
    id: str
    kind: str
    domain: str | None
    availability: str
    reason: str


def _app(
    runtime: _FakeAgentRuntime | None = None,
    *,
    require_user=lambda: None,
    rate_limit=lambda: None,
) -> TestClient:
    app = FastAPI()
    app.include_router(
        create_agent_api_router(
            runtime or _FakeAgentRuntime(),
            require_user=require_user,
            rate_limit=rate_limit,
        )
    )
    return TestClient(app, raise_server_exceptions=False)


def test_search_route_returns_flat_results_and_sources() -> None:
    client = _app()

    response = client.post("/search", json={"query": "transformer", "domain": "paper", "limit": 8})

    assert response.status_code == 200
    payload = response.json()
    assert payload["sources"] == ["openalex"]
    assert payload["partial"] is False
    result = payload["results"][0]
    assert result["title"] == "Attention Is All You Need"
    assert result["url"] == "https://arxiv.org/abs/1706.03762"
    assert result["year"] == 2017
    assert result["authors"] == ["Vaswani", "Shazeer"]
    assert "provenance" not in result
    assert "context" not in payload


def test_fetch_route_returns_pagination_fields() -> None:
    runtime = _FakeAgentRuntime(
        page=FetchPage(
            title="Long page",
            url="https://example.com/long",
            content="0123456789",
            total_chars=100,
            start=10,
            next_start=20,
            egress="direct",
            sources=("builtin-fetch",),
        )
    )
    client = _app(runtime)

    response = client.post(
        "/fetch", json={"url": "https://example.com/long", "max_chars": 10, "start": 10}
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["title"] == "Long page"
    assert payload["content"] == "0123456789"
    assert payload["total_chars"] == 100
    assert payload["start"] == 10
    assert payload["next_start"] == 20
    assert payload["egress"] == "direct"


def test_sources_route_lists_domain_and_availability() -> None:
    client = _app()

    response = client.get("/sources")

    assert response.status_code == 200
    entry = response.json()["sources"][0]
    assert entry == {
        "id": "openalex",
        "kind": "search",
        "domain": "paper",
        "availability": "available",
        "reason": "available",
    }


@pytest.mark.parametrize(
    ("error_code", "expected_status"),
    (
        (ProviderErrorCode.INVALID_REQUEST, 400),
        (ProviderErrorCode.RATE_LIMITED, 429),
        (ProviderErrorCode.DEADLINE_EXCEEDED, 504),
        (ProviderErrorCode.POLICY_BLOCKED, 403),
        (ProviderErrorCode.PROVIDER_UNAVAILABLE, 502),
    ),
)
def test_provider_errors_map_to_http_statuses(error_code, expected_status) -> None:
    runtime = _FakeAgentRuntime(search_error=ProviderError(error_code, provider_id="openalex"))
    client = _app(runtime)

    response = client.post("/search", json={"query": "q"})

    assert response.status_code == expected_status
    assert "openalex" in response.json()["detail"]


@pytest.mark.parametrize(
    ("config_password", "headers", "expected"),
    (
        ("user-token", {}, 401),
        ("user-token", {"Authorization": "Bearer wrong"}, 401),
        ("user-token", {"Authorization": "Bearer user-token"}, 200),
        ("user-token", {"X-SouWen-Token": "user-token"}, 200),
        ("user-token", {"Authorization": "Bearer wrong", "X-SouWen-Token": "user-token"}, 200),
        ("", {}, 200),
        ("", {"Authorization": "Bearer anything"}, 401),
    ),
)
def test_agent_auth_is_fail_closed_and_custom_header_is_authoritative(
    monkeypatch, config_password, headers, expected
) -> None:
    from types import SimpleNamespace

    config = SimpleNamespace(
        user_password=config_password,
        effective_user_password=config_password,
    )
    monkeypatch.setattr("souwen.server.auth.get_config", lambda: config)
    client = _app(require_user=check_target_user_auth)

    response = client.get("/sources", headers=headers)

    assert response.status_code == expected


def test_rate_limit_uses_credential_digest_and_custom_header_precedence(monkeypatch) -> None:
    identities: list[str] = []
    monkeypatch.setattr("souwen.server.limiter._target_data_limiter.check", identities.append)
    client = _app(rate_limit=rate_limit_target_data)

    client.get("/sources", headers={"Authorization": "Bearer user-token"})
    client.get(
        "/sources",
        headers={"Authorization": "Bearer ignored", "X-SouWen-Token": "user-token"},
    )

    assert identities[0] == identities[1]
    assert identities[0].startswith("credential:")
    assert "user-token" not in identities[0]


def test_limiter_error_keeps_headers() -> None:
    def limited() -> None:
        raise HTTPException(
            status_code=429,
            headers={
                "Retry-After": "5",
                "X-RateLimit-Limit": "60",
                "X-RateLimit-Remaining": "0",
                "X-RateLimit-Reset": "123456",
            },
        )

    response = _app(rate_limit=limited).get("/sources")

    assert response.status_code == 429
    assert response.headers["retry-after"] == "5"
    assert response.headers["x-ratelimit-limit"] == "60"
    assert response.headers["x-ratelimit-remaining"] == "0"
    assert response.headers["x-ratelimit-reset"] == "123456"


def test_search_validation_rejects_unknown_domain_and_bad_limit() -> None:
    client = _app()

    assert client.post("/search", json={"query": "q", "domain": "nope"}).status_code == 422
    assert client.post("/search", json={"query": "q", "limit": 0}).status_code == 422
    assert client.post("/search", json={"query": ""}).status_code == 422


# --- 三入口一致性（SPEC 2.5）：同一假 runtime，MCP、HTTP、Python 内容一致 ---


@pytest.mark.asyncio
async def test_mcp_exposes_exactly_search_and_fetch(monkeypatch) -> None:
    from souwen.server.mcp_server import build_mcp_server

    server = build_mcp_server(_FakeAgentRuntime())

    tools = await server.list_tools()

    assert [tool.name for tool in tools] == ["search", "fetch"]


@pytest.mark.asyncio
async def test_mcp_streamable_app_reverse_proxy_host_policy(monkeypatch) -> None:
    """反代部署（HF Space 等）下 /mcp 的 Host/Origin 校验必须是精确放行。

    背景：mcp>=1.30 在 FastMCP 默认 host=127.0.0.1 时自动开 DNS-rebinding 防护
    （allowed_hosts 仅 localhost），HF 边缘转发的 Host 是部署域名，线上曾全 421。
    修法不是整体关防护（那会放行任意 Host/Origin），而是合成允许列表：
    loopback + SPACE_HOST（平台注入）或显式配置。

    真实协议链：生产 build_mcp_server 的 streamable app + 真实 initialize 请求，
    断言具体状态码与 serverInfo，不用「不等于 421」当判据。200 响应是 SSE
    长流，用流式请求拿到状态行即关闭，不消费 body（否则测试会等会话超时）。
    """

    import httpx
    from httpx import ASGITransport, AsyncClient

    from souwen.config.models import SouWenConfig
    from souwen.server.mcp_server import build_mcp_server

    config = SouWenConfig(
        mcp_allowed_hosts=["proxy.example.com", "proxy.example.com:*"],
        mcp_allowed_origins=["https://proxy.example.com"],
    )
    app = build_mcp_server(_FakeAgentRuntime(), config).streamable_http_app()
    initialize = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "proxy-host-probe", "version": "0"},
        },
    }

    async def post(client: AsyncClient, host: str, origin: str | None = None):
        headers = {"Accept": "application/json, text/event-stream", "Host": host}
        if origin:
            headers["Origin"] = origin
        request = client.build_request(
            "POST", "http://testserver/mcp", json=initialize, headers=headers
        )
        response = await client.send(request, stream=True)
        # 200 是 SSE 长流：initialize 响应分多块到达，读前 4KB 足够覆盖
        # serverInfo；拒绝响应（421/403）则读全文。
        body = b""
        try:
            async for chunk in response.aiter_bytes():
                body += chunk
                if response.status_code == 200 and len(body) >= 4096:
                    break
        except httpx.StreamClosed:  # pragma: no cover - defensive
            pass
        await response.aclose()
        return response.status_code, body.decode("utf-8", "replace")

    transport = ASGITransport(app=app)
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            # 允许的 Host → 200 且握手返回 serverInfo
            status, body = await post(client, "proxy.example.com")
            assert status == 200, f"allowed host got {status}"
            assert "serverInfo" in body
            # 通配端口的允许 Host → 200
            status, _ = await post(client, "proxy.example.com:8443")
            assert status == 200
            # 未允许 Host → 421（Host 校验拒绝，先于协议与鉴权）
            status, _ = await post(client, "blueskyxn-souwen.hf.space")
            assert status == 421, f"unlisted host should be rejected with 421, got {status}"
            # 允许 Host + 未允许 Origin → 403（Origin 校验拒绝）
            status, _ = await post(
                client, "proxy.example.com:8443", origin="https://evil.example.com"
            )
            assert status == 403, f"unlisted origin should be rejected with 403, got {status}"
            # 允许 Host + 允许 Origin → 200
            status, _ = await post(
                client, "proxy.example.com:8443", origin="https://proxy.example.com"
            )
            assert status == 200


@pytest.mark.asyncio
async def test_mcp_transport_security_settings_default_and_space_host(monkeypatch) -> None:
    """默认允许表 = loopback 任意端口；HF Spaces 注入 SPACE_HOST 时精确追加该主机。

    SPACE_HOST 是 HF 官方运行时变量（裸主机名，如 ``<space>.hf.space``），值由
    平台控制而非请求头。非法形态（带 scheme/path/通配）必须被忽略，防止把任意
    环境值放大成放行项。
    """

    from souwen.config.models import SouWenConfig
    from souwen.server.mcp_server import _resolve_transport_security

    monkeypatch.delenv("SPACE_HOST", raising=False)
    default = _resolve_transport_security(SouWenConfig())
    assert default.enable_dns_rebinding_protection is True
    # 裸主机与端口通配都在：SDK 的 host:* 不匹配无端口 Host，正常默认端口可省略
    assert sorted(default.allowed_hosts) == [
        "127.0.0.1",
        "127.0.0.1:*",
        "[::1]",
        "[::1]:*",
        "localhost",
        "localhost:*",
    ]
    assert default.allowed_origins == []

    monkeypatch.setenv("SPACE_HOST", "demo-example.hf.space")
    with_space = _resolve_transport_security(SouWenConfig())
    assert "demo-example.hf.space" in with_space.allowed_hosts
    # 通配 HF 域名不行：SPACE_HOST 是具体主机，不是后缀匹配
    assert "other.hf.space" not in with_space.allowed_hosts

    for bad in ("https://evil.example.com/path", "*.hf.space", "no-dot-host", "a b.hf.space"):
        monkeypatch.setenv("SPACE_HOST", bad)
        assert bad not in _resolve_transport_security(SouWenConfig()).allowed_hosts, bad


@pytest.mark.asyncio
async def test_mcp_default_allowlist_accepts_bare_loopback_hosts(monkeypatch) -> None:
    """默认允许表下，六种 loopback Host 形态的 initialize 必须全部成功。

    修前反例（f6bffcd）：SDK 的 ``host:*`` 通配不匹配无端口 Host，裸
    ``localhost`` / ``127.0.0.1`` / ``[::1]`` 曾被 421。正常默认端口可省略，
    不能要求客户端补 ``:80`` 绕过。未允许 Host 仍必须 421。
    """

    from httpx import ASGITransport, AsyncClient

    from souwen.config.models import SouWenConfig
    from souwen.server.mcp_server import build_mcp_server

    monkeypatch.delenv("SPACE_HOST", raising=False)
    app = build_mcp_server(_FakeAgentRuntime(), SouWenConfig()).streamable_http_app()
    initialize = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "loopback-probe", "version": "0"},
        },
    }

    async def post(client: AsyncClient, host: str):
        request = client.build_request(
            "POST",
            "http://testserver/mcp",
            json=initialize,
            headers={"Host": host, "Accept": "application/json, text/event-stream"},
        )
        response = await client.send(request, stream=True)
        body = b""
        if response.status_code == 200:
            async for chunk in response.aiter_bytes():
                body += chunk
                if len(body) >= 4096:
                    break
        else:
            body = await response.aread()
        await response.aclose()
        return response.status_code, body.decode("utf-8", "replace")

    transport = ASGITransport(app=app)
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            for host in (
                "localhost",
                "localhost:80",
                "127.0.0.1",
                "127.0.0.1:80",
                "[::1]",
                "[::1]:80",
            ):
                status, body = await post(client, host)
                assert status == 200, f"Host={host} should pass, got {status}"
                assert "serverInfo" in body, f"Host={host} handshake body missing serverInfo"
            status, _ = await post(client, "evil.example.com")
            assert status == 421, "unlisted host must stay rejected"


def _mcp_stack(
    monkeypatch,
    *,
    config: SouWenConfig,
    runtime: _FakeAgentRuntime | None = None,
):
    """生产形态的 /mcp 栈：FastMCP streamable app 外包真实 McpAuthMiddleware。

    鉴权中间件读 ``souwen.server.auth.get_config()``，与生产挂载
    （``app.add_middleware(McpAuthMiddleware)`` 后 mount）同一语义。
    """

    from souwen.server.auth import McpAuthMiddleware
    from souwen.server.mcp_server import build_mcp_server

    monkeypatch.setattr("souwen.server.auth.get_config", lambda: config)
    app = build_mcp_server(runtime or _FakeAgentRuntime(), config).streamable_http_app()
    return McpAuthMiddleware(app)


@pytest.mark.asyncio
async def test_mcp_full_tool_calls_behind_reverse_proxy_with_auth_matrix(monkeypatch) -> None:
    """反代 Host + 真实鉴权中间件下的完整 MCP 协议链与凭据组合。

    完整链：initialize → tools/list（恰好 search/fetch）→ search tools/call →
    fetch tools/call，以收到对应 JSON-RPC 结果为完成条件（不是状态码或
    单个字段名）。覆盖 SPACE_HOST 自动放行路径。凭据组合按 auth.py 语义：
    X-SouWen-Token 显式存在时权威（错误自定义 token 不回退 Bearer）。
    """

    from httpx import ASGITransport, AsyncClient

    from souwen.config.models import SouWenConfig

    monkeypatch.setenv("SPACE_HOST", "demo-example.hf.space")
    password = "probe-pass-1"
    config = SouWenConfig(user_password=password)
    stack = _mcp_stack(monkeypatch, config=config)

    async def rpc(client: AsyncClient, headers: dict, payload: dict) -> tuple[int, str, str | None]:
        request = client.build_request(
            "POST",
            "http://demo-example.hf.space/mcp",
            json=payload,
            headers={
                "Host": "demo-example.hf.space",
                "Accept": "application/json, text/event-stream",
                **headers,
            },
        )
        response = await client.send(request, stream=True)
        body = b""
        if response.status_code == 200:
            async for chunk in response.aiter_bytes():
                body += chunk
                if len(body) >= 16384:
                    break
        else:
            body = await response.aread()
        session = response.headers.get("mcp-session-id")
        await response.aclose()
        return response.status_code, body.decode("utf-8", "replace"), session

    def with_session(headers: dict, session: str | None) -> dict:
        # 会话建立后的请求必须带 mcp-session-id（真实客户端行为）
        return {**headers, "mcp-session-id": session} if session else headers

    initialize = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "stack-probe", "version": "0"},
        },
    }

    good = {"Authorization": f"Bearer {password}"}

    transport = ASGITransport(app=stack)
    async with stack.app.router.lifespan_context(stack.app):
        async with AsyncClient(
            transport=transport, base_url="http://demo-example.hf.space"
        ) as client:
            # --- 拒绝矩阵（允许 Host 前提下）---
            status, _, _ = await rpc(client, {}, initialize)
            assert status == 401, f"no credential on password-protected /mcp: {status}"
            status, _, _ = await rpc(client, {"Authorization": "Bearer wrong"}, initialize)
            assert status == 401
            # X-SouWen-Token 显式存在即权威：正确 Bearer + 错误自定义 token 仍 401
            status, _, _ = await rpc(
                client,
                {"Authorization": f"Bearer {password}", "X-SouWen-Token": "wrong"},
                initialize,
            )
            assert status == 401, "wrong custom token must override a valid Bearer"
            # X-SouWen-Token 正确 → 可用
            status, body, _ = await rpc(client, {"X-SouWen-Token": password}, initialize)
            assert status == 200 and "serverInfo" in body
            # 未允许 Host（凭据正确）→ 421，先于鉴权
            request = client.build_request(
                "POST",
                "http://demo-example.hf.space/mcp",
                json=initialize,
                headers={
                    "Host": "host-not-allowed.example.com",
                    "Accept": "application/json, text/event-stream",
                    **good,
                },
            )
            response = await client.send(request, stream=True)
            assert response.status_code == 421
            await response.aclose()
            # 允许 Host + 未允许 Origin（凭据正确）→ 403
            request = client.build_request(
                "POST",
                "http://demo-example.hf.space/mcp",
                json=initialize,
                headers={
                    "Host": "demo-example.hf.space",
                    "Origin": "https://evil.example.com",
                    "Accept": "application/json, text/event-stream",
                    **good,
                },
            )
            response = await client.send(request, stream=True)
            assert response.status_code == 403
            await response.aclose()

            # --- 完整协议链（正确 Bearer，无 Origin）---
            status, body, session = await rpc(client, good, initialize)
            assert status == 200 and "serverInfo" in body
            assert session, "initialize must return an mcp-session-id"
            status, body, _ = await rpc(
                client,
                with_session(good, session),
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            )
            assert status == 200 and '"search"' in body and '"fetch"' in body, body[:200]

            status, body, _ = await rpc(
                client,
                with_session(good, session),
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {
                        "name": "search",
                        "arguments": {"query": "transformer", "domain": "paper", "limit": 3},
                    },
                },
            )
            assert status == 200, f"search tools/call failed: {body[:200]}"
            # SSE data 行里 text 是 JSON 字符串（内层引号被转义），断言裸文本与
            # 结构化字段，并确认 isError=false（isError=true 不算成功）。
            assert "Attention Is All You Need" in body, "search result content missing"
            assert "arxiv.org/abs/1706.03762" in body
            assert "results from: openalex" in body
            assert '"isError":false' in body, f"search tool reported an error: {body[:300]}"

            status, body, _ = await rpc(
                client,
                with_session(good, session),
                {
                    "jsonrpc": "2.0",
                    "id": 4,
                    "method": "tools/call",
                    "params": {
                        "name": "fetch",
                        "arguments": {"url": "https://example.com/a", "max_chars": 2000},
                    },
                },
            )
            assert status == 200, f"fetch tools/call failed: {body[:200]}"
            # fetch 工具输出是分页元信息行 + 正文：检查 title/chars/egress 与正文
            assert "title: Example" in body, "fetch header line missing"
            assert "chars: 1-4 of 4" in body, "fetch pagination info missing"
            assert "egress: direct" in body
            assert '"isError":false' in body, f"fetch tool reported an error: {body[:300]}"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "password,headers,expected",
    (
        # 口令 None：fail closed，任何凭据都 401
        (None, {}, 401),
        (None, {"Authorization": "Bearer anything"}, 401),
        (None, {"X-SouWen-Token": "anything"}, 401),
        # 显式空口令：开放，无凭据可 initialize 成功
        ("", {}, 200),
        # 非空口令：正确自定义头可用
        ("pw", {"X-SouWen-Token": "pw"}, 200),
    ),
)
async def test_mcp_auth_modes_behind_allowed_host(monkeypatch, password, headers, expected) -> None:
    """允许 Host 下三种口令模式与两种凭据头的组合（auth.py 语义不变）。"""

    from httpx import ASGITransport, AsyncClient

    from souwen.config.models import SouWenConfig

    monkeypatch.setenv("SPACE_HOST", "demo-example.hf.space")
    config = SouWenConfig(user_password=password)
    stack = _mcp_stack(monkeypatch, config=config)
    initialize = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "mode-probe", "version": "0"},
        },
    }

    transport = ASGITransport(app=stack)
    async with stack.app.router.lifespan_context(stack.app):
        async with AsyncClient(
            transport=transport, base_url="http://demo-example.hf.space"
        ) as client:
            request = client.build_request(
                "POST",
                "http://demo-example.hf.space/mcp",
                json=initialize,
                headers={
                    "Host": "demo-example.hf.space",
                    "Accept": "application/json, text/event-stream",
                    **headers,
                },
            )
            response = await client.send(request, stream=True)
            body = b""
            if response.status_code == 200:
                async for chunk in response.aiter_bytes():
                    body += chunk
                    if len(body) >= 4096:
                        break
            await response.aclose()
            assert response.status_code == expected, (
                f"password={password!r} headers={headers} -> {response.status_code}, want {expected}"
            )
            if expected == 200:
                assert "serverInfo" in body.decode("utf-8", "replace")


@pytest.mark.asyncio
async def test_three_entries_agree_on_the_same_underlying_result(monkeypatch) -> None:
    import souwen.agent as agent_module
    from souwen.server.mcp_server import build_mcp_server

    fake = _FakeAgentRuntime()
    monkeypatch.setattr(agent_module, "get_agent_runtime", lambda: fake)

    python_text = await agent_module.search("transformer", domain="paper", limit=8)

    server = build_mcp_server(fake)
    content_blocks, _structured = await server.call_tool(
        "search", {"query": "transformer", "domain": "paper"}
    )
    mcp_text = content_blocks[0].text

    http_payload = (
        _app(fake)
        .post("/search", json={"query": "transformer", "domain": "paper", "limit": 8})
        .json()
    )

    expected = format_search_summary(fake.summary)
    assert python_text == expected
    assert mcp_text == expected
    assert http_payload["results"][0]["title"] == fake.summary.results[0].title
    assert http_payload["sources"] == list(fake.summary.sources)


# --- 保留的 runtime 组合测试（原 delivery 合同测试中仍有效的部分） ---


def test_target_runtime_has_one_default_provider_for_every_public_search_domain(
    monkeypatch,
) -> None:
    monkeypatch.delenv("SOUWEN_BROWSER_WORKER_TOKEN", raising=False)
    runtime = build_target_runtime(SouWenConfig())
    selector = runtime.services.search._selector

    expected = {
        "paper": "huggingface",
        "book": "library_of_congress",
        "web": "yahoo_japan",
        "news": "google_news",
        "code": "stackoverflow",
        "community": "juejin",
        "wiki": "wikipedia",
    }

    selected = {
        domain: selector.select_default(SearchRequest(query="default", domains=(domain,)))[
            0
        ].provider.id
        for domain in expected
    }

    assert selected == expected
    for domain in ("patent", "videos"):
        with pytest.raises(ProviderError) as empty_domain:
            selector.select_default(SearchRequest(query="default", domains=(domain,)))
        assert empty_domain.value.code is ProviderErrorCode.PROVIDER_UNAVAILABLE


@pytest.mark.asyncio
async def test_runtime_close_attempts_browser_after_provider_close_failure() -> None:
    class _Manager:
        async def close_all(self) -> None:
            raise RuntimeError("provider close failed")

    class _Worker:
        closed = False

        async def close(self) -> None:
            self.closed = True

    class _Services:
        pass

    worker = _Worker()
    runtime = TargetRuntime(
        services=_Services(),
        metadata=RuntimeMetadata(version="2.0.0rc6", source_sha="a" * 40),
        manager=_Manager(),
        browser_client=worker,
    )

    with pytest.raises(RuntimeError, match="provider close failed"):
        await runtime.close()

    assert worker.closed is True


# --- limit 截断经真实共享搜索层到达三个入口（NEXT-SEARCH-LIMIT） ---


class _LimitSearchModule:
    """Stand-in for the search module that runs the real orchestration service."""

    def __init__(self, service) -> None:
        self._service = service

    async def search(self, request, context, execution):
        return await self._service.search(request, context, execution)


def _real_agent_runtime(search_module) -> object:
    """AgentRuntime over a TargetRuntime whose search is the real shared service."""
    from souwen.agent import AgentRuntime
    from souwen.server.v2_runtime import (
        RuntimeMetadata,
        TargetDeliveryServices,
        TargetRuntime,
    )

    services = TargetDeliveryServices(
        search=search_module,
        fetch=None,
        provider_items=(),
        readiness=None,
    )
    runtime = TargetRuntime(
        services=services,
        metadata=RuntimeMetadata(version="test", source_sha=None),
        manager=_NoopManager(),
        browser_client=None,
    )
    return AgentRuntime(runtime, SouWenConfig())


class _NoopManager:
    async def close_all(self) -> None:
        return None


def _limit_service(context, selections, outcomes):
    from souwen.modules.search.api import SearchModuleService

    manager = _LimitManager(outcomes)
    selector = _LimitSelector(selections)
    return SearchModuleService(manager, selector), manager


class _LimitManager:
    def __init__(self, outcomes) -> None:
        self.outcomes = outcomes
        self.calls: list[str] = []

    async def execute(self, adapter_id, request, context, execution):  # noqa: ANN001
        self.calls.append(adapter_id)
        outcome = self.outcomes[adapter_id]
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


class _LimitSelector:
    def __init__(self, selections) -> None:
        self.selections = selections

    def select_default(self, request):  # noqa: ANN001
        return self.selections

    def select_explicit(self, providers):  # noqa: ANN001
        return self.selections


def _search_fixtures(limit: int):
    """Three providers, three distinct results each; request limit is 3."""
    from souwen.modules.search.application import SearchProviderSelection
    from souwen.platform.provider_spi import (
        PageInfo,
        Provenance,
        ProviderRef,
        RequestContext,
        SearchAttributes,
        SearchItem,
        SearchMeta,
        SearchPage,
    )

    context = RequestContext(request_id="limit-entries")
    selections = tuple(
        SearchProviderSelection(
            provider=ProviderRef(id=f"p{index}", kind="search"),
            adapter_id=f"p{index}-adapter",
            yaml_priority=index,
        )
        for index in range(1, 4)
    )

    def item(provider: str, rank: int) -> SearchItem:
        return SearchItem(
            id=f"{provider}:{rank}",
            title=f"{provider} result {rank}",
            rank=rank,
            url=f"https://example.com/{provider}/{rank}",
            provenance=(Provenance(provider=provider, outcome="success"),),
            attributes=SearchAttributes(),
        )

    outcomes = {
        selection.adapter_id: SearchPage(
            items=tuple(item(selection.provider.id, rank) for rank in (1, 2, 3)),
            page=PageInfo(limit=10),
            meta=SearchMeta(),
            context=context,
        )
        for selection in selections
    }
    return context, selections, outcomes


@pytest.mark.asyncio
async def test_limit_truncation_is_identical_across_http_mcp_and_python() -> None:
    from souwen.server.mcp_server import build_mcp_server

    context, selections, outcomes = _search_fixtures(limit=3)
    service, manager = _limit_service(context, selections, outcomes)
    runtime = _real_agent_runtime(_LimitSearchModule(service))

    python_summary = await runtime.search("query", domain="web", limit=3)
    python_calls = list(manager.calls)
    manager.calls.clear()

    server = build_mcp_server(runtime)
    content_blocks, _structured = await server.call_tool(
        "search", {"query": "query", "domain": "web", "limit": 3}
    )
    mcp_text = content_blocks[0].text
    mcp_calls = list(manager.calls)
    manager.calls.clear()

    http_payload = (
        _app(runtime).post("/search", json={"query": "query", "domain": "web", "limit": 3}).json()
    )
    http_calls = list(manager.calls)

    # 三入口都是真实共享搜索层的同一结果：恰好 3 条，顺序一致。
    assert len(python_summary.results) == 3
    assert [r.url for r in python_summary.results] == [
        "https://example.com/p1/1",
        "https://example.com/p2/1",
        "https://example.com/p3/1",
    ]
    assert len(http_payload["results"]) == 3
    assert [r["url"] for r in http_payload["results"]] == [r.url for r in python_summary.results]
    assert mcp_text == format_search_summary(python_summary)
    assert mcp_text.count("\n") >= 2
    # 每个入口都走真实服务，各自只扇出一次这三个源。
    expected_calls = ["p1-adapter", "p2-adapter", "p3-adapter"]
    assert python_calls == expected_calls
    assert mcp_calls == expected_calls
    assert http_calls == expected_calls


@pytest.mark.asyncio
async def test_limit_truncation_reaches_entries_when_the_first_batch_deduplicates() -> None:
    """第一批去重后不足，后续批次补齐；三入口看到同样的 3 条。"""
    from souwen.server.mcp_server import build_mcp_server
    from souwen.modules.search.application import SearchProviderSelection
    from souwen.platform.provider_spi import (
        PageInfo,
        Provenance,
        ProviderRef,
        RequestContext,
        SearchAttributes,
        SearchItem,
        SearchMeta,
        SearchPage,
    )

    context = RequestContext(request_id="limit-dedup-entries")
    selections = tuple(
        SearchProviderSelection(
            provider=ProviderRef(id=f"p{index}", kind="search"),
            adapter_id=f"p{index}-adapter",
            yaml_priority=index,
        )
        for index in range(1, 5)
    )
    shared = "https://example.com/same"

    def page(*items: SearchItem) -> SearchPage:
        return SearchPage(items=items, page=PageInfo(limit=10), meta=SearchMeta(), context=context)

    def item(item_id: str, provider: str, url: str, rank: int = 1) -> SearchItem:
        return SearchItem(
            id=item_id,
            title=item_id,
            rank=rank,
            url=url,
            provenance=(Provenance(provider=provider, outcome="success"),),
            attributes=SearchAttributes(),
        )

    outcomes = {
        selection.adapter_id: page(
            item(f"{selection.provider.id}:dup", selection.provider.id, shared)
        )
        for selection in selections[:3]
    }
    outcomes[selections[3].adapter_id] = page(
        item("p4:a", "p4", "https://example.com/a"),
        item("p4:b", "p4", "https://example.com/b", rank=2),
    )
    service, manager = _limit_service(context, selections, outcomes)
    runtime = _real_agent_runtime(_LimitSearchModule(service))

    python_summary = await runtime.search("query", domain="web", limit=3)
    python_calls = list(manager.calls)
    manager.calls.clear()

    server = build_mcp_server(runtime)
    content_blocks, _structured = await server.call_tool(
        "search", {"query": "query", "domain": "web", "limit": 3}
    )
    mcp_calls = list(manager.calls)
    manager.calls.clear()

    http_payload = (
        _app(runtime).post("/search", json={"query": "query", "domain": "web", "limit": 3}).json()
    )
    http_calls = list(manager.calls)

    expected_calls = [f"p{index}-adapter" for index in range(1, 5)]
    assert python_calls == expected_calls
    assert mcp_calls == expected_calls
    assert http_calls == expected_calls
    assert len(python_summary.results) == 3
    assert len(http_payload["results"]) == 3
    assert content_blocks[0].text == format_search_summary(python_summary)
    assert [r["url"] for r in http_payload["results"]] == [r.url for r in python_summary.results]


@pytest.mark.parametrize(
    ("route", "payload"),
    [
        ("search", {"query": "  "}),
        ("search", {"query": "q", "providers": ["github", "github"]}),
        ("search", {"query": "q", "providers": ["invalid name"]}),
        ("search", {"query": "q", "domain": "images"}),
        ("fetch", {"url": "this is not a URL"}),
        ("fetch", {"url": "https://example.com/", "provider": "bad id"}),
    ],
)
def test_invalid_agent_input_is_a_client_error(route, payload):
    assert _app().post("/" + route, json=payload).status_code == 422


async def test_empty_paper_defaults_and_inprocess_browser_shutdown(monkeypatch):
    from souwen.server.browser_executor import InProcessBrowserFetchExecutor
    from souwen import runtime as v2_runtime

    monkeypatch.setattr(v2_runtime, "_browser_client", InProcessBrowserFetchExecutor)
    config = SouWenConfig(search_defaults={**SouWenConfig().search_defaults, "paper": []})
    runtime = build_target_runtime(config)
    assert runtime.services.search._selector.select_default(
        SearchRequest(query="ok", domains=("web",))
    )
    await runtime.close()


def test_http_only_adds_truncation_flag_when_upstream_limited():
    from dataclasses import replace

    runtime = _FakeAgentRuntime()
    runtime.page = replace(runtime.page, truncated=True)
    assert (
        _app(runtime).post("/fetch", json={"url": "https://example.com/a"}).json()["truncated"]
        is True
    )


@pytest.mark.parametrize("provider", [None, "builtin-fetch"])
async def test_disabled_builtin_never_launches_browser_or_implicit_archive(monkeypatch, provider):
    from unittest.mock import AsyncMock

    from souwen.agent import AgentRuntime
    from souwen.common_runtime.provider_support import browser_fetch

    monkeypatch.setattr(browser_fetch, "chromium_available", lambda: True)
    cfg = SouWenConfig(sources={"builtin-fetch": {"enabled": False}})
    target = build_target_runtime(cfg)
    browser = AsyncMock()
    manager = AsyncMock()
    monkeypatch.setattr(target.manager, "execute", manager)
    monkeypatch.setattr(target.browser_client, "fetch", browser)
    runtime = AgentRuntime(target, cfg)
    try:
        with pytest.raises(ProviderError) as caught:
            await runtime.fetch("https://example.org/a", provider=provider)
        assert caught.value.code is ProviderErrorCode.PROVIDER_UNAVAILABLE
        manager.assert_not_awaited()
        browser.assert_not_awaited()
    finally:
        await runtime.close()


@pytest.mark.parametrize("policy", ["none", "socks5://source.test:9000"])
async def test_builtin_static_and_browser_share_reviewed_proxy(monkeypatch, policy):
    from souwen.agent import AgentRuntime
    from souwen.common_runtime.provider_support import browser_fetch
    from souwen.providers.runtime_clients.web.builtin import BuiltinFetcherClient
    from souwen.providers.runtime_clients import browser_executor

    seen = []

    async def static(self, *args, **kwargs):
        seen.append(self._proxy)
        raise ProviderError(ProviderErrorCode.PROVIDER_UNAVAILABLE)

    async def rendered(url, *, proxy, **kwargs):
        seen.append(proxy)
        return browser_fetch.BrowserPageOutcome(
            url, "Title", "content " * 100, "text/html", None, False
        )

    monkeypatch.setattr(browser_fetch, "chromium_available", lambda: True)
    monkeypatch.setattr(BuiltinFetcherClient, "fetch", static)
    monkeypatch.setattr(browser_executor, "fetch_page_content", rendered)
    cfg = SouWenConfig(
        proxy="http://global.test:8000", sources={"builtin-fetch": {"proxy": policy}}
    )
    runtime = AgentRuntime(build_target_runtime(cfg), cfg)
    try:
        page = await runtime.fetch("https://example.org/a", provider="builtin-fetch")
        assert page.egress == "browser"
        assert seen == [cfg.resolve_proxy("builtin-fetch")] * 2
    finally:
        await runtime.close()


@pytest.mark.parametrize(
    ("provider", "retries", "proxy"),
    [
        ("so360", 3, None),
        ("so360", 1, None),
        ("yahoo_japan", 3, "http://proxy.test:8080"),
        ("google_news", 0, None),
        ("bing_news", 0, None),
        ("duckduckgo_news", 3, None),
        ("juejin", 3, None),
        ("coolapk", 3, None),
    ],
)
def test_upstream_retry_after_reaches_http_and_suppresses_second_request(
    monkeypatch, provider, retries, proxy
):
    import asyncio
    from unittest.mock import AsyncMock

    import httpx

    from souwen.agent import AgentRuntime
    from souwen.common_runtime.egress import planner
    from souwen.common_runtime.provider_support.scraper.base import BaseScraper
    from souwen.server.v2_runtime import search_domains_by_provider

    monkeypatch.setattr(
        planner,
        "_planner",
        planner.EgressPlanner(memory=planner.EgressMemory(), browser_available=lambda: False),
    )
    request = AsyncMock(return_value=httpx.Response(429, headers={"Retry-After": "30"}))
    monkeypatch.setattr(BaseScraper, "_polite_delay", AsyncMock())
    monkeypatch.setattr(BaseScraper, "_do_request", request)
    cfg = SouWenConfig(max_retries=retries, proxy=proxy)
    runtime = AgentRuntime(build_target_runtime(cfg), cfg)
    payload = {
        "query": "sample",
        "providers": [provider],
        "domain": search_domains_by_provider()[provider],
    }
    try:
        with _app(runtime) as client:
            for _ in range(2):
                response = client.post("/search", json=payload)
                assert response.status_code == 429
                assert 0 < int(response.headers["Retry-After"]) <= 30
        request.assert_awaited_once()
    finally:
        asyncio.run(runtime.close())


@pytest.mark.parametrize("stage", ["builtin", "availability", "snapshot"])
def test_fetch_retry_after_survives_client_mapping(monkeypatch, mock_public_dns, httpx_mock, stage):
    import asyncio
    from unittest.mock import AsyncMock

    import httpx

    from souwen.agent import AgentRuntime
    from souwen.common_runtime.provider_support import browser_fetch
    from souwen.common_runtime.provider_support.scraper.base import BaseScraper

    limited = httpx.Response(429, headers={"Retry-After": "31"})
    pinned = AsyncMock(return_value=limited)
    snapshot = AsyncMock(return_value=limited)
    monkeypatch.setattr(BaseScraper, "_do_resolved_request", pinned)
    monkeypatch.setattr(BaseScraper, "_do_request", snapshot)
    monkeypatch.setattr(BaseScraper, "_polite_delay", AsyncMock())
    monkeypatch.setattr(browser_fetch, "chromium_available", lambda: True)
    if stage == "availability":
        httpx_mock.add_response(status_code=429, headers={"Retry-After": "31"})
    elif stage == "snapshot":
        match = {
            "available": True,
            "url": "https://web.archive.org/web/20250101/https://example.org/",
        }
        httpx_mock.add_response(json={"archived_snapshots": {"closest": match}})
    provider = "builtin-fetch" if stage == "builtin" else "wayback"
    cfg = SouWenConfig()
    target = build_target_runtime(cfg)
    browser = AsyncMock(side_effect=ProviderError(ProviderErrorCode.PROVIDER_UNAVAILABLE))
    monkeypatch.setattr(target.browser_client, "fetch", browser)
    runtime = AgentRuntime(target, cfg)
    try:
        with _app(runtime) as client:
            response = client.post(
                "/fetch", json={"url": "https://example.org/", "provider": provider}
            )
        assert response.status_code == 429
        assert response.headers["Retry-After"] == "31"
        browser.assert_not_awaited()
        assert pinned.await_count == int(stage == "builtin")
        assert snapshot.await_count == int(stage == "snapshot")
    finally:
        asyncio.run(runtime.close())


@pytest.mark.parametrize(
    "status,render,provider,archive,final,marker",
    [
        (401, None, None, None, 403, "403_policy_blocked_static401_browser0_archive0"),
        (403, None, None, None, 403, "403_policy_blocked_static403_browser0_archive0"),
        (403, None, "builtin-fetch", None, 403, "403_policy_blocked_static403_browser0_archive0"),
        (429, None, "builtin-fetch", None, 429, "429_rate_limited_static429_browser0_archive0"),
        (404, 403, None, None, 403, "403_policy_blocked_static404_browser403_archive0"),
        (
            404,
            404,
            "builtin-fetch",
            None,
            502,
            "502_invalid_upstream_response_static404_browser404_archive0",
        ),
        (404, 404, None, False, 502, "502_provider_unavailable_static404_browser404_archive1"),
        (404, 404, None, True, 200, None),
        (200, None, None, None, 200, None),
    ],
)
def test_fetch_probe_observes_failures_without_changing_fallback(
    status, render, provider, archive, final, marker, monkeypatch, mock_public_dns, caplog
):
    import asyncio
    from hashlib import sha256
    from unittest.mock import AsyncMock, MagicMock

    import httpx
    from souwen.agent import AgentRuntime
    from souwen.common_runtime.provider_support import browser_fetch, browser_pinning_proxy
    from souwen.common_runtime.provider_support.scraper.base import BaseScraper
    from souwen.common_runtime.transport import SourceUnavailableError
    from souwen.providers.fetch_sources.wayback.source import WaybackClient

    url = "https://sample.invalid/doc?topic=privateCanary"
    body = "bodyCanary " * 80
    headers = {"Retry-After": "15"} if status == 429 else {}
    send = AsyncMock(return_value=httpx.Response(status, headers=headers, text=body))
    monkeypatch.setattr(BaseScraper, "_do_resolved_request", send)
    monkeypatch.setattr(BaseScraper, "_polite_delay", AsyncMock())
    proxy = MagicMock(start=AsyncMock(), close=AsyncMock())
    pool = MagicMock()
    page = pool.page.return_value.__aenter__.return_value
    page.route = AsyncMock()
    page.goto = AsyncMock(return_value=MagicMock(status=render))
    monkeypatch.setattr(browser_pinning_proxy, "PinnedLoopbackProxy", lambda **kw: proxy)
    monkeypatch.setattr(browser_fetch, "_shared_pool", lambda: pool)
    monkeypatch.setattr(browser_fetch, "chromium_available", lambda: True)
    match = {"available": True, "url": f"https://web.archive.org/web/20250101/{url}"}
    lookup = AsyncMock(return_value={"archived_snapshots": {"closest": match}})
    snapshot = AsyncMock(return_value=httpx.Response(200, text=f"<article>{body}</article>"))
    if archive is False:
        snapshot.side_effect = SourceUnavailableError("secretCanary")
    monkeypatch.setattr(WaybackClient, "_check_availability", lookup)
    monkeypatch.setattr(WaybackClient, "_fetch", snapshot)
    caplog.set_level("INFO")
    cfg = SouWenConfig()
    runtime = AgentRuntime(build_target_runtime(cfg), cfg)
    try:
        with _app(runtime) as client:
            payload = {"url": url, "max_chars": 200_000}
            if provider:
                payload["provider"] = provider
            reply = client.post("/fetch", json=payload, headers={"User-Agent": "SouWen-Census/1"})
            assert reply.status_code == final
            if final == 200:
                assert reply.json()["sources"] == (["wayback"] if archive else ["builtin-fetch"])
            if final == 429:
                assert reply.headers["retry-after"] == "15"
            send.assert_awaited_once()
            assert page.goto.await_count == int(render is not None)
            assert lookup.await_count == snapshot.await_count == int(archive is not None)
            if status == 401:
                assert client.post("/fetch", json=payload).status_code == final
    finally:
        asyncio.run(runtime.close())
    events = [r.getMessage() for r in caplog.records if " stage=fetch " in r.getMessage()]
    assert len(events) == int(marker is not None)
    if marker:
        key = sha256(url.encode()).hexdigest()[:12]
        assert events[0].startswith(f"archive_fetch key={key} stage=fetch result={marker} ms=")
        assert url not in events[0] and "Canary" not in events[0]


@pytest.mark.parametrize(
    "fields,reason,cause",
    [
        ({"content": " "}, "invalid_upstream_response", "empty"),
        ({"content_format": "badCanary"}, "provider_unavailable", "response"),
        ({"title": "T" * 2049}, "invalid_upstream_response", "projection"),
        ({"title": "Just a moment..."}, "invalid_upstream_response", "interstitial"),
        ({"content": "Verify you are human " * 60}, "invalid_upstream_response", "interstitial"),
        ({"title": "T" * 2048}, "", ""),
    ],
)
def test_archive_rejection_is_bound_to_the_census_failure(
    fields, reason, cause, monkeypatch, mock_public_dns, caplog
):
    import asyncio
    from unittest.mock import AsyncMock

    import httpx
    from souwen.agent import AgentRuntime
    from souwen.providers.fetch_sources.wayback import source

    url = "https://sample.invalid/targetCanary"
    match = {"available": True, "url": f"https://web.archive.org/web/20250101/{url}"}
    lookup = AsyncMock(return_value={"archived_snapshots": {"closest": match}})
    snapshot = AsyncMock(return_value=httpx.Response(200, text="<article>bodyCanary</article>"))
    monkeypatch.setattr(source.WaybackClient, "_check_availability", lookup)
    monkeypatch.setattr(source.WaybackClient, "_fetch", snapshot)
    extracted = {"title": "titleCanary", "content": "bodyCanary " * 80, **fields}
    monkeypatch.setattr(source, "with_page_metadata", lambda *_: extracted)
    cfg = SouWenConfig()
    runtime = AgentRuntime(build_target_runtime(cfg), cfg)
    caplog.set_level("INFO")
    try:
        with _app(runtime) as client:
            payload = {"url": url, "provider": "wayback"}
            reply = client.post("/fetch", json=payload, headers={"User-Agent": "SouWen-Census/1"})
            normal = client.post("/fetch", json=payload)
    finally:
        asyncio.run(runtime.close())
    assert reply.status_code == normal.status_code == (502 if cause else 200)
    assert reply.json() == normal.json()
    assert lookup.await_count == snapshot.await_count == (2 if cause else 1)
    records = [
        r.getMessage() for r in caplog.records if r.getMessage().startswith("archive_fetch ")
    ]
    assert all("Canary" not in row and url not in row for row in records)
    terminal = [row for row in records if " stage=fetch " in row]
    assert len(terminal) == int(bool(cause))
    if cause:
        assert f"result=502_{reason}_static0_browser0_archive1_{cause} ms=" in terminal[0]


async def test_concurrent_fetch_diagnostics_keep_each_requests_own_evidence(caplog):
    import asyncio

    import httpx
    from souwen.common_runtime.observability.request_context import (
        fetch_stages,
        observe_archive_rejection,
        observe_fetch,
    )

    class Runtime:
        async def fetch(self, url, **kwargs):
            if url.endswith("/timeout"):
                observe_fetch("static", 503)
                observe_fetch("archive", 1)
                await asyncio.sleep(0)
                raise ProviderError(ProviderErrorCode.DEADLINE_EXCEEDED)
            if url.endswith("/fallback"):
                observe_fetch("archive", 1)
                observe_archive_rejection("wayback", "projection")
                await asyncio.sleep(0)
                raise ProviderError(
                    ProviderErrorCode.INVALID_UPSTREAM_RESPONSE, provider_id="later"
                )
            await asyncio.sleep(0)
            raise ProviderError(ProviderErrorCode.POLICY_BLOCKED)

    app = FastAPI()
    app.include_router(
        create_agent_api_router(Runtime(), require_user=lambda: None, rate_limit=lambda: None)
    )
    caplog.set_level("INFO")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
        headers={"User-Agent": "SouWen-Census/1"},
    ) as client:

        async def run(path):
            reply = await client.post("/fetch", json={"url": f"https://sample.invalid/{path}"})
            assert fetch_stages.get() is None
            return reply.status_code

        assert await asyncio.gather(run("timeout"), run("policy"), run("fallback")) == [
            504,
            403,
            502,
        ]
    assert "504_deadline_exceeded_static503_browser0_archive1" in caplog.text
    assert "403_policy_blocked_static0_browser0_archive0" in caplog.text
    assert "502_invalid_upstream_response_static0_browser0_archive1 ms=" in caplog.text


def test_search_probe_opt_in_shows_counts_and_failure_codes_without_changing_default():
    from unittest.mock import AsyncMock

    from souwen.modules.search.application.orchestration import ProviderCount, SearchRun
    from souwen.platform.provider_spi import (
        PageInfo,
        ProviderFailure,
        RequestContext,
        SearchMeta,
        SearchPage,
    )

    runtime = _FakeAgentRuntime()
    runtime.search_detailed = AsyncMock(
        return_value=SearchRun(
            SearchPage(
                items=(),
                page=PageInfo(limit=5),
                context=RequestContext(request_id="test"),
                meta=SearchMeta(
                    requested=("github", "stackoverflow"),
                    succeeded=("stackoverflow",),
                    partial=True,
                    failed=(ProviderFailure(provider="github", code="rate_limited"),),
                ),
            ),
            (ProviderCount("stackoverflow", 0, None, "unsupported"),),
        )
    )
    app = _app(runtime)
    query = {"query": "example", "domain": "code", "limit": 5}
    assert set(app.post("/search", json=query).json()) == {"sources", "results", "partial"}
    probe = app.post("/search", json={**query, "diagnostics": True})
    assert probe.status_code == 200
    assert probe.json()["provider_outcomes"] == {"stackoverflow": 0, "github": "rate_limited"}
    assert probe.json()["partial"] is True and len(runtime.search_calls) == 1
    assert runtime.search_detailed.await_count == 1
    runtime.search_detailed.side_effect = ProviderError(
        ProviderErrorCode.RATE_LIMITED, provider_id="github", retry_after_seconds=21
    )
    unavailable = app.post("/search", json={**query, "diagnostics": True})
    assert unavailable.status_code == 429 and unavailable.headers["retry-after"] == "21"
    assert unavailable.json() == {
        "error": "rate_limited",
        "provider_outcomes": {"github": "rate_limited"},
    }
