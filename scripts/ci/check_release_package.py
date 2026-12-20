"""在仅安装待发布 wheel 和 MCP 依赖的环境中校验分发包。"""

from __future__ import annotations

import asyncio
import json
import sys
import tarfile
import zipfile
from importlib.metadata import version
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def check_files(root: Path, expected: str) -> None:
    """对照检出的源码，避免两个包同时漏掉某个来源或体检样本。"""
    stem = f"souwen-{expected}"
    files = sorted((root / "src/souwen").rglob("*.py"))
    if not files:
        raise ValueError("找不到 src/souwen 下的 Python 源码")
    queries = root / "scripts/census/queries.json"
    with (
        zipfile.ZipFile(root / f"dist/{stem}-py3-none-any.whl") as wheel,
        tarfile.open(root / f"dist/{stem}.tar.gz") as source,
    ):
        wheel_files = set(wheel.namelist())
        source_files = {m.name for m in source.getmembers() if m.isfile()}
        for path in [*files, queries]:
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
    print(f"Verified {len(files)} Python files and the census queries in both packages")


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
    check_files(ROOT, sys.argv[1])
    asyncio.run(asyncio.wait_for(check_install(sys.argv[1]), timeout=30))
