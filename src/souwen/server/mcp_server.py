"""MCP server exposing exactly the ``search`` and ``fetch`` tools (SPEC 2.1).

Source status travels as the ``souwen://sources`` resource, not as a tool.
Built on the official ``mcp`` SDK's FastMCP; stdio via ``souwen mcp``, and
streamable HTTP by mounting :meth:`build_mcp_server` result under the FastAPI
app (see ``server/app.py``; the session manager must run in the app lifespan).
"""

from __future__ import annotations

import os

from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import Field, StrictBool, ValidationError

from souwen.agent import AgentRuntime
from souwen.inputs import SearchInput
from souwen.results import search_run
from souwen.config.loader import get_config
from souwen.config.models import SouWenConfig
from souwen.modules.fetch.application.reader import (
    DEFAULT_MAX_CHARS,
    format_fetch_error,
    format_fetch_page,
)
from souwen.modules.search.application.projection import (
    project_search_page,
    format_search_error,
    format_search_summary,
)
from souwen.platform.provider_spi import ProviderError

_SEARCH_TOOL_DESCRIPTION = """Search free web sources for a query.

Pick the domain that matches the question:
- web: general web pages (default)
- news: current events
- paper: academic papers, preprints, datasets (adds year/authors)
- patent: patent documents (requires a configured provider)
- book: books and book catalogs
- code: code and developer Q&A
- community: forum and community discussions (mostly Chinese)
- wiki: encyclopedia articles
- videos: video search (requires a configured provider)

Leave providers unset for automatic selection or specify sources from one domain.
Use match for a single DOI, RFC or arXiv ID. Set explain to preview without searching.
"""

_FETCH_TOOL_DESCRIPTION = """Fetch one URL and return its main content as text.

For long pages the last line names the ``start`` value to pass on
the next call when more text is available. A source truncation notice means the original page may be longer. Repeated
reads of the same URL reuse a short-lived cache, so continuation is cheap.
"""

_MCP_INSTRUCTIONS = (
    "SouWen gives agents two actions over free sources: search and fetch. "
    "Search first, then fetch the promising URLs. When a fetch is truncated, "
    "continue with the reported start value instead of refetching."
)


def _resolve_transport_security(config: SouWenConfig) -> TransportSecuritySettings:
    """合成 /mcp 的 Host/Origin 允许列表（保持 SDK 的 DNS-rebinding 防护开启）。

    默认放行两类主机：

    - loopback（``127.0.0.1`` / ``localhost`` / ``::1``，任意端口）：本地 HTTP
      客户端与容器内探针的默认用法；
    - 平台注入的 ``SPACE_HOST``（裸主机名，如 ``<space>.hf.space``）：HF Spaces
      官方运行时变量，只在 Space 里存在，值由平台控制，不来自请求头。

    显式配置 ``mcp_allowed_hosts`` / ``mcp_allowed_origins`` 时完全取代默认
    hosts（loopback 也不例外，测试里用显式 ``testserver`` 就是这种情况）；
    origins 默认为空列表——Origin 缺失的请求本来就放行，带 Origin 的浏览器
    场景需要显式列出。禁止从请求的 Host/Origin/forwarded 头动态扩充。
    """

    hosts: list[str]
    if config.mcp_allowed_hosts:
        hosts = list(config.mcp_allowed_hosts)
    else:
        # 裸主机与端口通配都要有：SDK 的 `host:*` 只匹配带端口的 Host，正常默认
        # 端口可以省略（Host: localhost），不能要求客户端补 :80 来通过校验。
        hosts = [
            "127.0.0.1",
            "localhost",
            "[::1]",
            "127.0.0.1:*",
            "localhost:*",
            "[::1]:*",
        ]
        space_host = os.environ.get("SPACE_HOST", "").strip()
        # 只接受形如裸主机名的值（无 scheme、无路径、非通配）；逐字符校验
        # 而不是正则，避免把任意输入放进来。
        if (
            space_host
            and all(ch.isalnum() or ch in "-._" for ch in space_host)
            and "." in space_host
        ):
            hosts.append(space_host)

    return TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=hosts,
        allowed_origins=list(config.mcp_allowed_origins),
    )


class _SearchArguments(SearchInput):
    # 保留 MCP 原有 limit 的整数转换，筛选字段沿用共享模型的严格类型。
    limit: int = Field(8, ge=1, le=50)
    explain: StrictBool = False


class _SouWenMCP(FastMCP):
    """对外保持平铺参数，在 FastMCP 丢弃额外键或转换字段类型前校验原始搜索请求。"""

    async def list_tools(self):
        tools = await super().list_tools()
        for tool in tools:
            if tool.name == "search":
                tool.inputSchema = _SearchArguments.model_json_schema()
        return tools

    async def call_tool(self, name, arguments):
        if name == "search":
            values = dict(arguments)
            if values.get("domain") is None:
                values.pop("domain", None)
            try:
                arguments = {"request": _SearchArguments.model_validate(values)}
            except ValidationError as exc:
                issue = exc.errors(include_input=False, include_context=False)[0]
                field = ".".join(map(str, issue["loc"])) or "request"
                raise ToolError(f"Invalid search: {field}: {issue['msg']}") from None
        return await super().call_tool(name, arguments)


def build_mcp_server(runtime: AgentRuntime, config: SouWenConfig | None = None) -> FastMCP:
    # FastMCP 默认 host="127.0.0.1"，mcp>=1.30 据此自动开启 DNS-rebinding 防护并把
    # allowed_hosts 限定为 localhost。反代后 Host 是部署域名（如 *.hf.space），POST /mcp
    # 曾拿到 421 Invalid Host header。这里不整体关闭防护（那会放行任意 Host/Origin），
    # 而是按配置合成精确的允许列表：loopback + SPACE_HOST（HF 平台变量）或用户显式
    # 配置。鉴权仍由 McpAuthMiddleware（fail-closed）独立承担，三层语义互不替代。
    mcp = _SouWenMCP(
        "souwen",
        instructions=_MCP_INSTRUCTIONS,
        transport_security=_resolve_transport_security(
            config if config is not None else get_config()
        ),
    )

    @mcp.tool(description=_SEARCH_TOOL_DESCRIPTION)
    async def search(request: _SearchArguments) -> str:
        """按领域检索，返回编号结果或候选计划。"""
        try:
            if request.explain:
                return runtime.explain(request).model_dump_json()
            if request.providers or request.filters or request.match != "text":
                run = await search_run(runtime, request)
                return format_search_summary(
                    project_search_page(run.page), exclusions=run.exclusions
                )
            summary = await runtime.search(
                request.query, domain=request.domain, limit=request.limit
            )
        except ProviderError as exc:
            return format_search_error(exc)
        except Exception as exc:
            return f"Search failed ({type(exc).__name__}). To proceed: retry or narrow the query."
        return format_search_summary(summary)

    @mcp.tool(description=_FETCH_TOOL_DESCRIPTION)
    async def fetch(url: str, max_chars: int = DEFAULT_MAX_CHARS, start: int = 0) -> str:
        """Fetch one URL; returns a metadata line, the content slice, and how to continue."""
        try:
            page = await runtime.fetch(url, max_chars=max_chars, start=start)
        except ProviderError as exc:
            return format_fetch_error(exc)
        except Exception as exc:
            return f"Fetch failed ({type(exc).__name__}). To proceed: retry or try another URL."
        return format_fetch_page(page)

    @mcp.resource("souwen://sources")
    def sources() -> str:
        """Source list with domain and availability."""
        lines = [
            f"{item.id}: kind={item.kind} domain={item.domain or '-'} "
            f"availability={item.availability} reason={item.reason}"
            + (f" matches={','.join(item.search_matches)}" if item.search_matches else "")
            + (f" filters={','.join(item.search_filters)}" if item.search_filters else "")
            for item in runtime.sources()
        ]
        return "\n".join(lines)

    return mcp


__all__ = ["build_mcp_server"]
