"""离线核对 Python 版本、npm 元数据和已验收归档，向标准输出写入 JSON。"""

from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
import re
import tarfile
from pathlib import Path

try:
    import tomllib
except ImportError:  # Python 3.10 使用项目 dev 依赖。
    import tomli as tomllib


ROOT = Path(__file__).resolve().parents[2]
NUMBER = r"(?:0|[1-9][0-9]*)"
CORE = rf"{NUMBER}\.{NUMBER}\.{NUMBER}"
STAGES = {"a": "alpha", "b": "beta", "rc": "rc"}
HOOKS = {"preinstall", "install", "postinstall", "prepack", "prepare", "postpack"}


def npm_version(version: str) -> str:
    """只映射项目约定的三段版本和 a、b、rc 预发布版本。"""
    match = re.fullmatch(rf"({CORE})(?:(a|b|rc)({NUMBER}))?", version)
    if not match:
        raise ValueError("project.version 应为 X.Y.Z 或带 aN、bN、rcN 的预发布版本")
    core, stage, number = match.groups()
    return f"{core}-{STAGES[stage]}.{number}" if stage else core


def _order(version: str) -> tuple[int, ...]:
    match = re.fullmatch(rf"({CORE})(?:-(alpha|beta|rc)\.({NUMBER}))?", version)
    if not match:
        raise ValueError("无法比较分发标签的版本")
    core, stage, number = match.groups()
    return (
        *map(int, core.split(".")),
        ("alpha", "beta", "rc", None).index(stage),
        int(number or 0),
    )


def registry_decision(
    receipt: dict,
    *,
    tag_sha: str,
    status: str,
    current_version: str | None,
    published: dict | None = None,
) -> str:
    """只判断已核实的注册表状态，不执行发布；查询超时传 unknown。

    current_version 是相应 latest 或 next 的指向，None 表示确认该标签不存在。
    verified 只需继续核验其他渠道，missing 也仍须单独批准发布及解除私有标记。
    """
    if tag_sha != receipt["sha"]:
        return "conflict"
    if status == "present" and isinstance(published, dict) and published:
        if any(published.get(k) != receipt[k] for k in ("name", "version")):
            return "conflict"
        dist = published.get("dist")
        if not isinstance(dist, dict) or not dist.get("integrity"):
            return "unknown"
        if dist["integrity"] != receipt["integrity"]:
            return "conflict"
    elif status != "missing" or published is not None:
        return "unknown"

    if current_version is not None:
        try:
            newer = _order(current_version) > _order(receipt["version"])
        except ValueError:
            return "unknown"
        if newer:
            return "keep_newer_tag"
        if status == "missing" and current_version == receipt["version"]:
            return "conflict"
    return "verified" if status == "present" else "missing"


def _archive_integrity(path: Path, package: Path, manifest: dict) -> str:
    """用当前源码清单核对两个入口及所有内部模块，归档全程不解压到磁盘。"""
    if path.is_symlink() or not path.is_file() or path.suffix != ".tgz":
        raise ValueError("请提供 npm pack 生成的 .tgz 文件")
    expected = {"package/package.json", "package/README.md", "package/LICENSE"}
    src = package / "src"
    for file in src.rglob("*"):
        if file.suffix not in {".ts", ".mts"} or not file.is_file():
            continue
        suffixes = (".js", ".d.ts") if file.suffix == ".ts" else (".mjs", ".d.mts")
        for suffix in suffixes:
            expected.add("package/dist/" + file.relative_to(src).with_suffix(suffix).as_posix())
    if not {"package/dist/index.js", "package/dist/esm.mjs"} <= expected:
        raise ValueError("缺少 TypeScript 包入口源码")

    data = path.read_bytes()
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
        for member in archive:
            if member.name not in expected or not member.isfile() or member.size <= 0:
                raise ValueError(f"归档含意外、重复或空的文件：{member.name}")
            expected.remove(member.name)
            if member.name == "package/package.json":
                if json.load(archive.extractfile(member)) != manifest:
                    raise ValueError("归档的 package.json 与源码不符")
        if expected:
            raise ValueError(f"归档缺少 {sorted(expected)[0]}")
    return "sha512-" + base64.b64encode(hashlib.sha512(data).digest()).decode("ascii")


def check(
    root: Path, *, tag: str | None = None, archive: Path | None = None, sha: str | None = None
) -> dict:
    with (root / "pyproject.toml").open("rb") as source:
        version = tomllib.load(source)["project"]["version"]
    npm = npm_version(version)
    if tag is not None and tag != f"v{version}":
        raise ValueError(f"Git 标签应为 v{version}")
    package = root / "typescript"
    manifest = json.loads((package / "package.json").read_text(encoding="utf-8"))
    lock = json.loads((package / "package-lock.json").read_text(encoding="utf-8"))
    for label, entry in (
        ("package.json", manifest),
        ("package-lock.json", lock),
        ("package-lock.json packages['']", lock["packages"][""]),
    ):
        if (
            not isinstance(entry, dict)
            or entry.get("name") != "souwen"
            or entry.get("version") != npm
        ):
            raise ValueError(f"{label} 的包名或版本不符，应为 souwen@{npm}")
    if manifest.get("private") is not True:
        raise ValueError("开发阶段的 npm 包必须保留 private: true")
    if HOOKS.intersection(manifest.get("scripts", {})):
        raise ValueError("请移除 npm 安装或打包钩子")
    receipt = {
        "name": manifest["name"],
        "version": npm,
        "python_version": version,
        "dist_tag": "next" if "-" in npm else "latest",
        "private": True,
    }
    if archive is not None or sha is not None:
        if archive is None or not sha or not re.fullmatch("[0-9a-f]{40}", sha):
            raise ValueError("--archive 和 --sha 需同时提供，提交 SHA 应为 40 位小写十六进制")
        integrity = _archive_integrity(archive, package, manifest)
        receipt.update(archive=archive.name, sha=sha, integrity=integrity)
    return receipt


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tag", help="待核对的 Git 标签")
    parser.add_argument("--archive", type=Path, help="已验收的 npm 归档")
    parser.add_argument("--sha", help="构建时已核实的源码提交 SHA")
    args = parser.parse_args()
    try:
        receipt = check(ROOT, tag=args.tag, archive=args.archive, sha=args.sha)
    except (OSError, ValueError, KeyError, TypeError, tarfile.TarError, EOFError) as exc:
        parser.error(str(exc))
    print(json.dumps(receipt, sort_keys=True))


if __name__ == "__main__":
    main()
