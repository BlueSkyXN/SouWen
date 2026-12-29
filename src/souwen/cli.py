"""SouWen CLI。帮助、版本和 Skill 安装只用标准库。"""

from __future__ import annotations

import argparse
import json
import os
import sys
from contextlib import contextmanager
from pathlib import Path

from souwen import __version__


class _UsageError(Exception):
    """由 main 统一渲染命令行解析错误。"""


class _Parser(argparse.ArgumentParser):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, allow_abbrev=False, **kwargs)

    def error(self, message: str) -> None:
        raise _UsageError(f"{self.prog}: {message}")


def _options(parser: argparse.ArgumentParser, *, output: bool = True, config: bool = True) -> None:
    # 支持在子命令之前或之后传入通用选项。
    if config:
        parser.add_argument("--interface", default=argparse.SUPPRESS, help="出站网卡名或接口索引")
        parser.add_argument("--egress-ip", default=argparse.SUPPRESS, help="绑定本机源 IP")
        parser.add_argument(
            "--dns-server",
            action="append",
            default=argparse.SUPPRESS,
            metavar="IP",
            help="指定 DNS 服务器，可重复",
        )
        parser.add_argument(
            "--hosts",
            action="append",
            default=argparse.SUPPRESS,
            metavar="HOST=IP",
            help="设置域名到 IP 的精确映射，可重复",
        )
        parser.add_argument(
            "--config",
            type=Path,
            metavar="FILE",
            default=argparse.SUPPRESS,
            help="指定 YAML 配置文件",
        )
    if output:
        parser.add_argument(
            "--json", action="store_true", default=argparse.SUPPRESS, help="向标准输出写入 JSON"
        )


class _Licenses(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        print(Path(__file__).with_name("NOTICES.txt").read_text(encoding="utf-8"))
        parser.exit()


def build_parser(*, standalone: bool = False) -> argparse.ArgumentParser:
    parser = _Parser(
        prog="souwen",
        description="直接搜索、读取网页和查看来源统计。无需启动服务。",
        epilog='示例  souwen search "ethernet" --provider arxiv --stats --json',
    )
    parser.add_argument("--version", action="version", version=f"souwen {__version__}")
    if standalone:
        parser.add_argument(
            "--licenses", action=_Licenses, nargs=0, help="显示随单文件分发的许可证和声明"
        )
    _options(parser)
    sub = parser.add_subparsers(dest="command", required=True)
    search = sub.add_parser("search", help="搜索并对多源结果去重排序")
    search.add_argument("query", help="检索词，多个单词用引号括起")
    search.add_argument("--domain", help="关键词默认 web，精确编号使用 paper，点名源时自动推断")
    search.add_argument(
        "--match",
        choices=("text", "rfc", "doi", "arxiv"),
        default="text",
        help="按关键词或指定编号精确检索",
    )
    search.add_argument("--explain", action="store_true", help="只预览候选来源和排除原因，不联网")
    search.add_argument(
        "--provider", action="append", metavar="ID", help="指定同领域的源，可重复或用逗号分隔"
    )
    search.add_argument("--limit", type=int, default=8, help="最多返回 1–50 条，默认 8")
    search.add_argument("--stats", action="store_true", help="显示本次请求中各源报告的命中量")
    search.add_argument(
        "--detailed", action="store_true", help="输出详细 JSON，含来源统计、补全字段和提示"
    )
    filters = search.add_argument_group("按来源能力筛选，可用 --domain paper 自动选源")
    filters.add_argument("--language", help="两字母语言代码，如 zh、en")
    filters.add_argument("--year-from", type=int, help="起始年份（含）")
    filters.add_argument("--year-to", type=int, help="结束年份（含）")
    filters.add_argument(
        "--open-access",
        action=argparse.BooleanOptionalAction,
        help="只保留开放获取或非开放获取记录",
    )
    filters.add_argument("--resource-type", help="来源定义的资源类型，如 article")
    _options(search)

    fetch = sub.add_parser("fetch", help="读取一个公开 URL 的正文")
    fetch.add_argument("url")
    fetch.add_argument("--provider", metavar="ID", help="只用指定的抓取源")
    fetch.add_argument(
        "--detailed", action="store_true", help="输出详细 JSON，含正文质量、存档和续读提示"
    )
    fetch.add_argument(
        "--max-chars", type=int, default=20_000, help="本页字符上限，默认 20000，最大 200000"
    )
    fetch.add_argument("--start", type=int, default=0, help="起始字符偏移，默认 0")
    fetch.add_argument("--output", "-o", type=Path, metavar="FILE", help="把本页正文保存到新文件")
    _options(fetch)

    sources = sub.add_parser("sources", help="查看本地源清单、领域、缺失配置和统计能力")
    sources.add_argument("id", nargs="?", help="查看某个源")
    sources.add_argument("--domain", help="仅列出指定搜索领域")
    sources.add_argument("--stats", action="store_true", help="附上收录量，未缓存时联网")
    sources.add_argument("--refresh", action="store_true", help="配合 --stats 刷新公开收录量")
    _options(sources)

    stats = sub.add_parser("stats", help="查询原站收录量或给定关键词的命中量")
    stats.add_argument("id", nargs="?", help="默认查询支持计数的全部源")
    stats.add_argument("--domain", help="仅查询指定领域")
    mode = stats.add_mutually_exclusive_group()
    mode.add_argument("--query", help="实时查询关键词命中量，不缓存")
    mode.add_argument("--refresh", action="store_true", help="跳过收录量的 24 小时缓存")
    _options(stats)

    doctor = sub.add_parser("doctor", help="检查本地运行时，指定 --live 时联网体检")
    doctor.add_argument("--live", action="store_true", help="运行冻结样本的联网探测")
    doctor.add_argument(
        "--level",
        choices=("direct", "impersonate", "proxy", "browser", "all"),
        help="限定 --live 的出口，默认 all",
    )
    doctor.add_argument("--only", help="限定 --live 的源 ID，用逗号分隔")
    doctor.add_argument("--json-file", metavar="FILE", help="将 --live 报告另存为 JSON")
    _options(doctor)

    config = sub.add_parser("config", help="定位、初始化、查看或检查配置")
    _options(config)
    actions = config.add_subparsers(dest="action", required=True)
    for name, help_text in (
        ("path", "查看选中的配置路径"),
        ("init", "创建默认模板，保留已有文件"),
        ("show", "查看生效配置摘要，隐藏凭据和地址"),
        ("check", "严格检查 YAML、环境变量和源配置"),
    ):
        _options(actions.add_parser(name, help=help_text))

    skill = sub.add_parser("skill", help="查看或安装随包提供的 SouWen Skill")
    _options(skill, config=False)
    actions = skill.add_subparsers(dest="action", required=True)
    _options(actions.add_parser("path", help="显示内置 Skill 目录"), config=False)
    install = actions.add_parser("install", help="安装到本地 Agent 的 skills 目录")
    install.add_argument(
        "--dir", type=Path, metavar="DIR", help="目标 skills 父目录，默认 ~/.agents/skills"
    )
    install.add_argument("--dry-run", action="store_true", help="预览目标，不写文件")
    _options(install, config=False)

    if standalone:
        return parser
    _options(sub.add_parser("mcp", help="启动可选的 stdio MCP 服务"), output=False)
    serve = sub.add_parser("serve", help="启动可选的 HTTP 和 MCP 服务")
    serve.add_argument("--host", default="0.0.0.0")
    serve.add_argument("--port", type=int, help="默认使用 $PORT 或 8000")
    _options(serve, output=False)
    return parser


@contextmanager
def _config_overrides(args: argparse.Namespace):
    updates = {}
    if path := getattr(args, "config", None):
        updates["SOUWEN_CONFIG_FILE"] = str(path.expanduser().absolute())
    for field in ("interface", "egress_ip"):
        if hasattr(args, field):
            updates[f"SOUWEN_{field.upper()}"] = getattr(args, field)
    if hasattr(args, "dns_server"):
        updates["SOUWEN_DNS_SERVERS"] = json.dumps(args.dns_server)
    if hasattr(args, "hosts"):
        hosts = {}
        for value in args.hosts:
            name, sep, ip = value.partition("=")
            if not sep or not name or not ip or name in hosts:
                raise _UsageError("--hosts 需要互不重复的 HOST=IP")
            hosts[name] = ip
        updates["SOUWEN_HOSTS"] = json.dumps(hosts)
    if not updates:
        yield
        return
    from souwen.config import get_config

    previous = {key: os.environ.get(key) for key in updates}
    os.environ.update(updates)
    get_config.cache_clear()
    try:
        yield
    finally:
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        get_config.cache_clear()


def main(argv: list[str] | None = None, *, standalone: bool = False) -> int:
    from souwen.cli_output import error

    parser = build_parser(standalone=standalone)
    argv = sys.argv[1:] if argv is None else argv
    try:
        args = parser.parse_args(argv)
        args.json = getattr(args, "json", False) or getattr(args, "detailed", False)
        config = getattr(args, "config", None)
        if args.command in {"mcp", "serve"} and args.json:
            parser.error("--json 只用于单次命令")
        if args.command == "skill" and (
            config
            or any(hasattr(args, key) for key in ("interface", "egress_ip", "dns_server", "hosts"))
        ):
            parser.error("skill 不读取 --config 或网络选项")
    except _UsageError as exc:
        return error(
            f"{exc}。请用 --help 查看用法",
            2,
            "--json" in argv or "--detailed" in argv,
            code="invalid_request",
        )
    try:
        if args.command == "skill":
            from souwen.skill import run_skill

            return run_skill(args, standalone=standalone)
        from souwen.cli_commands import run

        with _config_overrides(args):
            return run(args)
    except _UsageError as exc:
        return error(str(exc), 2, args.json, code="invalid_request")
    except ModuleNotFoundError as exc:
        extra = {"serve": "server", "mcp": "mcp"}.get(args.command)
        if extra and exc.name in {"fastapi", "uvicorn", "mcp", "starlette"}:
            return error(
                f"请在当前环境安装 souwen[{extra}] 后重试", 2, args.json, code="missing_dependency"
            )
        return error("运行依赖缺失，请检查 SouWen 安装", 1, args.json, code="missing_dependency")
    except FileExistsError:
        return error("目标已存在，请选择新位置", 2, args.json, code="file_exists")
    except OSError:
        return error("读写失败，请检查路径和权限", 1, args.json, code="io_error")
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
