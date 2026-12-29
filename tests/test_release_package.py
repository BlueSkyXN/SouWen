"""发布包检查在临时目录对照两个独立归档。"""

from __future__ import annotations

import io
import tarfile
import zipfile
from pathlib import Path

import pytest

from scripts.ci.check_release_package import check_detailed_results, check_files

VERSION = "3.0.0a6"
STEM = f"souwen-{VERSION}"


def _archives(root: Path, *, omit="", alter="", extra=""):
    files = {
        "src/souwen/cli.py": b"# CLI",
        "src/souwen/py.typed": b"",
        "src/souwen/skills/souwen/SKILL.md": b"# SouWen",
        "src/souwen/skills/souwen/references/verification.md": b"# Verification",
        "src/souwen/providers/example/source.py": b"# source",
        "scripts/census/queries.json": b'{"domains": {}}',
    }
    if extra:
        files[extra] = b"fixture"
    dist = root / "dist"
    dist.mkdir()
    with (
        zipfile.ZipFile(dist / f"{STEM}-py3-none-any.whl", "w") as wheel,
        tarfile.open(dist / f"{STEM}.tar.gz", "w:gz") as source,
    ):
        for name, content in files.items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
            if name != omit and name != extra:
                target = (
                    name.removeprefix("src/")
                    if name.startswith("src/")
                    else "souwen/server/census_queries.json"
                )
                wheel.writestr(target, content)
            data = b"stale" if name == alter else content
            entry = tarfile.TarInfo(f"{STEM}/{name}")
            entry.size = len(data)
            source.addfile(entry, io.BytesIO(data))


def test_release_packages_match_checkout(tmp_path):
    _archives(tmp_path)
    check_files(tmp_path, VERSION)


async def test_release_replays_shared_results_outside_checkout(tmp_path, monkeypatch):
    from souwen import SouWen, SouWenConfig

    monkeypatch.chdir(tmp_path)
    async with SouWen(SouWenConfig()) as client:
        await check_detailed_results(client)


@pytest.mark.parametrize(
    "path",
    [
        "src/souwen/providers/example/source.py",
        "src/souwen/py.typed",
        "scripts/census/queries.json",
        "src/souwen/skills/souwen/SKILL.md",
        "src/souwen/skills/souwen/references/verification.md",
    ],
)
@pytest.mark.parametrize(("operation", "message"), [("omit", "wheel"), ("alter", "源码包")])
def test_missing_or_stale_packaged_files_are_rejected(tmp_path, path, operation, message):
    _archives(tmp_path, **{operation: path})
    with pytest.raises(ValueError, match=message):
        check_files(tmp_path, VERSION)


@pytest.mark.parametrize(
    "extra",
    [
        "local/snapshot/.env.example",
        ".env",
        "typescript/.npmrc",
        "typescript/node_modules/parse5/package.json",
        "typescript/dist/esm.mjs",
        "typescript/build/parity.test.js",
        "typescript/.tmp/test.json",
        "typescript/souwen-3.3.0.tgz",
    ],
)
def test_release_never_includes_local_snapshots_or_dotenv(tmp_path, extra):
    _archives(tmp_path, extra=extra)
    with pytest.raises(ValueError, match="开发目录或本地配置"):
        check_files(tmp_path, VERSION)
