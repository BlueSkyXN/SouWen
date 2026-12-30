"""CLI 到 AgentRuntime 的适配。一次性命令在同一事件循环中使用和关闭资源。"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
from collections import Counter
from dataclasses import asdict
from importlib.util import find_spec

from souwen import __version__, config, runtime
from souwen.agent import AgentRuntime
from souwen.common_runtime.egress.network import NetworkOptions
from souwen.cli_output import emit, error, search_output, stat_line
from souwen.config.loader import ConfigurationError, config_path, load_config
from souwen.inputs import FetchInput, InputError, SearchInput, parse_input
from souwen.modules.fetch.application.reader import format_fetch_error, format_fetch_page
from souwen.modules.search.application.projection import format_search_error
from souwen.platform.provider_spi import ProviderError, ProviderErrorCode
from souwen.results import (
    ErrorInfo,
    PageContent,
    fetch_page,
    fetch_result,
    search_result,
    search_run,
)
from souwen.stats import SourceStat


def _auth_status(cfg: config.SouWenConfig) -> str:
    if cfg.effective_user_password:
        return "set"
    return "open" if cfg.user_password == "" else "unset (access denied)"


def _check_binding(cfg: config.SouWenConfig) -> None:
    try:
        NetworkOptions.from_config(cfg).check_binding()
    except (OSError, OverflowError):
        raise ConfigurationError(
            "无法绑定指定出口，请检查网卡名称或索引、权限、本机源 IP 和 DNS 地址族"
        ) from None


def _configuration(args: argparse.Namespace) -> int:
    path = config_path().absolute()
    if args.action == "path":
        emit({"path": str(path), "exists": path.is_file()}, str(path), args.json)
        return 0
    if args.action == "init":
        exists = path.is_file()
        if config.ensure_config_file() is None:
            raise OSError("init")
        action = "保留已有配置" if exists else "已创建配置"
        emit({"path": str(path), "created": not exists}, f"{action}  {path}", args.json)
        return 0
    cfg = load_config(strict=True)
    from souwen.providers.catalog import source_modules

    known = source_modules()
    if set(cfg.sources) - known.keys():
        raise ConfigurationError("sources 中有未知的源，请用 souwen sources 核对 ID")
    backends = {cfg.default_http_backend, *cfg.http_backend.values()}
    backends.update(channel.http_backend for channel in cfg.sources.values())
    if backends - {"auto", "curl_cffi", "httpx"}:
        raise ConfigurationError("HTTP 后端可选 auto、curl_cffi 或 httpx")
    if cfg.timeout <= 0 or cfg.max_retries < 0:
        raise ConfigurationError("timeout 应为正数，max_retries 应为非负数")
    for key in cfg.sources:
        cfg.resolve_proxy(key)
    runtime._build_search_selector(cfg)
    if args.action == "check":
        _check_binding(cfg)
        emit({"ok": True, "file_loaded": path.is_file()}, "配置检查通过", args.json)
        return 0
    # 只显示允许公开的字段和状态，任意自定义请求头、地址、路径与键值均不回显。
    safe = {
        "file_loaded": path.is_file(),
        "user_auth": _auth_status(cfg),
        "interface_configured": bool(cfg.interface),
        "egress_ip_configured": bool(cfg.egress_ip),
        "dns_server_count": len(cfg.dns_servers),
        "hosts_count": len(cfg.hosts),
        "proxy_configured": bool(cfg.proxy or cfg.proxy_pool),
        "warp_enabled": cfg.warp_enabled,
        "default_http_backend": cfg.default_http_backend,
        "timeout": cfg.timeout,
        "max_retries": cfg.max_retries,
        "search_provider_timeout": cfg.search_provider_timeout,
        "search_request_budget": cfg.search_request_budget,
        "search_defaults": cfg.search_defaults,
        "source_overrides": sorted(cfg.sources),
    }
    emit(safe, "\n".join(f"{key}  {value}" for key, value in safe.items()), args.json)
    return 0


def _doctor_live(args: argparse.Namespace) -> int:
    from souwen.server.doctor import print_live_reports, run_live_census

    levels = (
        ["direct", "impersonate", "proxy", "browser"]
        if args.level in (None, "all")
        else [args.level]
    )
    only = {key.strip() for key in args.only.split(",")} if args.only is not None else None
    _check_binding(config.get_config())
    try:
        reports = run_live_census(levels, only=only)
    except FileNotFoundError:
        raise ConfigurationError("缺少联网体检样本，请检查安装或 SOUWEN_CENSUS_QUERIES") from None
    except ValueError:
        raise ConfigurationError("请用 souwen sources 核对 --only 的源 ID") from None
    print_live_reports(reports, json_file=args.json_file, json_stdout=args.json)
    return 0


def _doctor(agent: AgentRuntime, cfg: config.SouWenConfig, as_json: bool) -> int:
    items = agent.sources()
    by_reason = Counter(item.reason for item in items)
    available = by_reason["available"]
    unavailable = len(items) - available
    auth = _auth_status(cfg)
    warp = "enabled" if cfg.warp_enabled else "disabled"
    optional = {
        package: find_spec(package) is not None
        for package in ("curl_cffi", "trafilatura", "playwright", "mcp", "fastapi", "uvicorn")
    }
    installed = ", ".join(key for key, present in optional.items() if present) or "none"
    lines = [
        f"souwen doctor: runtime built, providers available={available} unavailable={unavailable}",
        *(f"  {key}: {count}" for key, count in sorted(by_reason.items())),
        f"  optional packages: {installed}",
        f"  warp: {warp}; user auth: {auth}",
    ]
    emit(
        {
            "version": __version__,
            "available": available,
            "unavailable": unavailable,
            "by_reason": dict(by_reason),
            "warp": warp,
            "user_auth": auth,
            "optional_packages": optional,
        },
        "\n".join(lines),
        as_json,
    )
    return 0


async def _search(agent: AgentRuntime, args: argparse.Namespace) -> int:
    request = parse_input(
        SearchInput,
        query=args.query,
        match=args.match,
        limit=args.limit,
        providers=tuple(key.strip() for group in args.provider or [] for key in group.split(","))
        or None,
        language=args.language,
        year_from=args.year_from,
        year_to=args.year_to,
        open_access=args.open_access,
        resource_type=args.resource_type,
        **({"domain": args.domain} if args.domain is not None else {}),
    )
    if args.explain:
        if args.detailed or args.stats:
            raise InputError("--explain 只预览计划，请去掉 --detailed 或 --stats")
        print(agent.explain(request).model_dump_json(indent=None if args.json else 2))
    elif args.detailed:
        emit((await search_result(agent, request)).model_dump(mode="json"), "", True)
    else:
        run = await search_run(agent, request)
        search_output(run, domain=request.domain, stats=args.stats, as_json=args.json)
    return 0


async def _fetch(agent: AgentRuntime, args: argparse.Namespace) -> int:
    request = parse_input(
        FetchInput, url=args.url, start=args.start, max_chars=args.max_chars, provider=args.provider
    )
    if args.output and args.output.exists():
        raise FileExistsError
    if args.detailed:
        page = await fetch_result(agent, request)
        payload = page.model_dump(mode="json")
    else:
        page = await fetch_page(agent, request)
        payload = PageContent.from_page(page).model_dump(mode="json")
    if not args.output:
        emit(payload, "" if args.json else format_fetch_page(page), args.json)
        return 0
    with args.output.open("x", encoding="utf-8", newline="") as stream:
        stream.write(page.content)
    payload.pop("content")
    payload.update(output=str(args.output), written_chars=len(page.content))
    message = f"已写入 {len(page.content)} 个字符到 {args.output}"
    if page.next_start is not None:
        message += f"\n继续读取请使用 --start {page.next_start}"
    if page.truncated:
        message += "\n原站响应已被截断"
    emit(payload, message, args.json)
    return 0


async def _sources(agent: AgentRuntime, args: argparse.Namespace) -> int:
    items = [
        item
        for item in agent.sources()
        if (args.id is None or args.id == item.id)
        and (args.domain is None or args.domain == item.domain)
    ]
    if args.id is not None and not items:
        raise ConfigurationError("没有符合条件的源，请用 souwen sources 核对 ID 和领域")
    if args.command == "stats":
        stats = await agent.stats(
            args.id, domain=args.domain, query=args.query, refresh=args.refresh
        )
        kind = "corpus_count" if args.query is None else "matched"
        header = "原站收录量" if args.query is None else "关键词命中量"
        lines = [f"{header}（按来源分别报告）"]
        for stat in stats:
            for row in (stat, *stat.breakdown):
                lines.append(stat_line(row))
                if row.source_url:
                    lines.append(f"  {row.source_url}")
        if not stats:
            lines.append("该领域暂无提供统计的源")
        emit(
            {
                "metric": kind,
                "stats": [asdict(stat) for stat in stats],
                "partial": not stats
                or any(
                    row.status != "reported" for stat in stats for row in (stat, *stat.breakdown)
                ),
            },
            "\n".join(lines),
            args.json,
        )
        return (
            0
            if any(
                row.status in {"reported", "stale"}
                for stat in stats
                for row in (stat, *stat.breakdown)
            )
            else 1
        )
    if args.refresh and not args.stats:
        raise ConfigurationError("sources --refresh 需要同时指定 --stats")
    counts = {}
    if args.stats:
        counts = {
            stat.provider: stat
            for stat in await agent.stats(args.id, domain=args.domain, refresh=args.refresh)
        }
    rows, lines = [], []
    for item in items:
        row = asdict(item)
        line = f"{item.id:<22} {item.kind:<7} {item.domain or '-':<11} {item.reason}"
        if item.missing_fields:
            line += f"  需配置 {', '.join(item.missing_fields)}"
        if args.stats:
            stat = counts.get(item.id) or SourceStat(item.id, "unsupported")
            row["stats"] = asdict(stat)
            count = f"{stat.corpus_count:,}" if stat.corpus_count is not None else "—"
            line += f"  {count} ({stat.status})"
        elif item.supports_stats:
            line += "  支持" + "、".join(
                "收录量" if mode == "corpus" else "命中量" for mode in item.stats_modes
            )
        if item.search_filters:
            line += "  可筛选 " + " ".join(
                "--" + key.replace("_", "-") for key in item.search_filters
            )
        if item.search_matches:
            line += "  精确查询 " + " ".join(item.search_matches)
        rows.append(row)
        lines.append(line)
    emit({"sources": rows, "returned": len(rows)}, "\n".join(lines), args.json)
    return 0


async def _local(args: argparse.Namespace, cfg: config.SouWenConfig) -> int:
    from souwen.common_runtime.provider_support.browser_fetch import close_shared_pools

    agent = AgentRuntime(runtime.build_target_runtime(cfg), cfg)
    try:
        if args.command == "doctor":
            return _doctor(agent, cfg, args.json)
        if args.command == "search":
            return await _search(agent, args)
        if args.command == "fetch":
            return await _fetch(agent, args)
        if args.command == "mcp":
            from souwen.server.mcp_server import build_mcp_server

            await build_mcp_server(agent).run_stdio_async()
            return 0
        return await _sources(agent, args)
    finally:
        try:
            await agent.close()
        finally:
            await close_shared_pools()


def run(args: argparse.Namespace) -> int:
    # 独立命令未配置日志时，避免 logging.lastResort 把重试警告写进 JSON 错误流。
    sink = logging.NullHandler() if args.json else None
    if sink is not None:
        logging.getLogger("souwen").addHandler(sink)
    try:
        if args.command == "config":
            return _configuration(args)
        if (
            args.command in {"sources", "stats"}
            and args.domain is not None
            and args.domain not in config.SEARCH_DOMAINS
        ):
            raise ConfigurationError("可选领域为 " + ", ".join(config.SEARCH_DOMAINS))
        if args.command == "doctor":
            if args.live:
                return _doctor_live(args)
            if any(value is not None for value in (args.only, args.level, args.json_file)):
                raise ConfigurationError("--only、--level 和 --json-file 需要同时指定 --live")
        cfg = config.get_config()
        if not getattr(args, "explain", False) and (args.command != "sources" or args.stats):
            _check_binding(cfg)
        if args.command == "serve":
            import uvicorn

            port = args.port if args.port is not None else int(os.environ.get("PORT", "8000"))
            uvicorn.run(
                "souwen.server.app:app",
                host=args.host,
                port=port,
                workers=1,
                log_level="info",
                timeout_keep_alive=120,
            )
            return 0
        return asyncio.run(_local(args, cfg))
    except ConfigurationError as exc:
        return error(str(exc), 2, args.json, code="invalid_config")
    except InputError as exc:
        return error(str(exc), 2, args.json, code="invalid_request")
    except ProviderError as exc:
        formatter = format_fetch_error if args.command == "fetch" else format_search_error
        status = (
            2
            if exc.code in {ProviderErrorCode.INVALID_REQUEST, ProviderErrorCode.INVALID_CONFIG}
            else 1
        )
        message = formatter(exc)
        if (
            args.command == "search"
            and (args.domain or ("web" if not args.provider else None)) in {"web", "news"}
            and exc.code
            in {ProviderErrorCode.PROVIDER_UNAVAILABLE, ProviderErrorCode.DEADLINE_EXCEEDED}
            and find_spec("curl_cffi") is None
        ):
            message += " 当前环境缺少可选的 TLS 客户端，网页搜索可尝试安装同版本的 [tls] 选项。"
        return error(
            message,
            status,
            args.json,
            **ErrorInfo.from_error(exc).model_dump(
                mode="json",
                exclude=None
                if getattr(args, "detailed", False)
                else {"failed": {"__all__": {"retry_after_seconds"}}},
            ),
        )
    except (ValueError, RuntimeError):
        return error(
            "配置或运行时无效，请核对配置文件、环境变量和源 ID", 2, args.json, code="invalid_config"
        )
    finally:
        if sink is not None:
            logging.getLogger("souwen").removeHandler(sink)
