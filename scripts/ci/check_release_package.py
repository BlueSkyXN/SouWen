"""先验证基础 wheel 和 Skill，再验证可选 MCP 入口。"""

from __future__ import annotations

import argparse
import asyncio
import json
import subprocess
import sys
import tarfile
import zipfile
from importlib.metadata import version
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[2]


def check_files(root: Path, expected: str) -> None:
    """对照检出的源码，避免两个包同时漏掉某个来源或体检样本。"""
    stem = f"souwen-{expected}"
    files = sorted((root / "src/souwen").rglob("*.py"))
    if not files:
        raise ValueError("找不到 src/souwen 下的 Python 源码")
    skill = root / "src/souwen/skills/souwen"
    resources = sorted(path for path in skill.rglob("*") if path.is_file())
    if not (skill / "SKILL.md").is_file():
        raise ValueError("缺少 SouWen Skill 入口")
    queries = root / "scripts/census/queries.json"
    with (
        zipfile.ZipFile(root / f"dist/{stem}-py3-none-any.whl") as wheel,
        tarfile.open(root / f"dist/{stem}.tar.gz") as source,
    ):
        wheel_files = set(wheel.namelist())
        source_files = {m.name for m in source.getmembers() if m.isfile()}
        # Git 的模板例外可能让打包器重新收集本地副本中的 .env.example。
        for name in (*wheel_files, *(m.name.removeprefix(f"{stem}/") for m in source.getmembers())):
            if (
                name.startswith(
                    ("local/", "typescript/build/", "typescript/dist/", "typescript/.tmp/")
                )
                or "node_modules" in Path(name).parts
                or Path(name).name in {".env", ".npmrc"}
                or name.endswith(".tgz")
            ):
                raise ValueError("发布包包含开发目录或本地配置，请检查构建排除项")
        for path in [*files, *resources, queries]:
            relative = path.relative_to(root).as_posix()
            target = (
                "souwen/server/census_queries.json"
                if path == queries
                else path.relative_to(root / "src").as_posix()
            )
            data = path.read_bytes()
            if target not in wheel_files or wheel.read(target) != data:
                raise ValueError(f"wheel 缺少 {target} 或内容与源码不一致")
            name = f"{stem}/{relative}"
            if name not in source_files or source.extractfile(name).read() != data:
                raise ValueError(f"源码包缺少 {relative} 或内容与源码不一致")
    print(f"Verified {len(files)} Python files, {len(resources)} Skill files and census queries")


def check_cli(expected: str) -> None:
    """在空目录调用真实入口，确保只装基础包即可列源和安装 Skill。"""
    from souwen.providers.catalog import builtin_provider_manifests

    optional = ("mcp", "fastapi", "uvicorn", "playwright")
    if any(find_spec(name) is not None for name in optional):
        raise ValueError("基础 CLI 验证环境不应安装服务端和浏览器依赖")
    executable = Path(sys.executable).with_name("souwen")
    with TemporaryDirectory() as temp:

        def run(*args: str) -> str:
            return subprocess.run(
                [str(executable), *args],
                cwd=temp,
                check=True,
                capture_output=True,
                text=True,
                timeout=30,
            ).stdout

        if run("--version").strip() != f"souwen {expected}" or version("souwen") != expected:
            raise ValueError("CLI 与分发包版本不一致")
        sources = json.loads(run("sources", "--json"))["sources"]
        if sorted(row["id"] for row in sources) != sorted(
            m.id for m in builtin_provider_manifests()
        ):
            raise ValueError("CLI 来源清单与安装包中的来源声明不一致")
        target = Path(temp) / "skills"
        run("skill", "install", "--dir", str(target))
        installed = target / "souwen"
        if not (installed / "SKILL.md").is_file() or (installed / "cli-path.txt").read_text(
            encoding="utf-8"
        ).strip() != str(executable):
            raise ValueError("安装 Skill 失败或 CLI 定位文件不正确")
        print(f"Installed CLI-only souwen {expected}, {len(sources)} sources and Agent Skill")


async def check_install(expected: str) -> None:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    from souwen import __version__
    from souwen.providers.catalog import builtin_provider_manifests
    from souwen.server.doctor import _load_queries

    if __version__ != expected or version("souwen") != expected:
        raise ValueError(f"安装包与运行时应使用版本 {expected}")
    queries = json.loads((ROOT / "scripts/census/queries.json").read_text(encoding="utf-8"))
    if not all(queries.get(key) for key in ("domains", "sources", "fetch_urls")):
        raise ValueError("缺少 doctor --live 所需的体检样本")
    if _load_queries() != queries:
        raise ValueError("安装后读取的体检样本与仓库不一致")

    params = StdioServerParameters(
        command=str(Path(sys.executable).with_name("souwen")), args=["mcp"]
    )
    async with stdio_client(params) as streams, ClientSession(*streams) as session:
        await session.initialize()
        tools = sorted(tool.name for tool in (await session.list_tools()).tools)
        if tools != ["fetch", "search"]:
            raise ValueError(f"安装包应提供 fetch 和 search，实际为 {tools}")
        resource = await session.read_resource("souwen://sources")
        actual = sorted(line.split(":", 1)[0] for line in resource.contents[0].text.splitlines())
        catalog = sorted(manifest.id for manifest in builtin_provider_manifests())
        if not catalog or actual != catalog:
            raise ValueError("MCP 来源清单与安装包中的来源声明不一致")
        print(f"Installed souwen {expected}: {', '.join(tools)} ({len(actual)} sources)")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("version")
    parser.add_argument("--cli-only", action="store_true")
    args = parser.parse_args()
    check_files(ROOT, args.version)
    if args.cli_only:
        check_cli(args.version)
    else:
        asyncio.run(asyncio.wait_for(check_install(args.version), timeout=30))
