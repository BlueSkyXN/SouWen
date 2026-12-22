"""合并已验收的 CLI、Python 和 npm 包，核对每一份附件后发布 GitHub Release。"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import quote

if __package__:
    from .check_typescript import npm_version
else:  # 保留直接运行 python scripts/ci/publish_release.py 的入口。
    from check_typescript import npm_version


BINARIES = (
    "souwen-darwin-arm64",
    "souwen-darwin-amd64",
    "souwen-linux-amd64",
    "souwen-linux-arm64",
    "souwen-windows-amd64.exe",
)


def _names(version: str) -> tuple[str, ...]:
    return (
        f"souwen-{version}-py3-none-any.whl",
        f"souwen-{version}.tar.gz",
        *BINARIES,
        f"souwen-{npm_version(version)}.tgz",
    )


def _checksum(path: Path) -> str:
    if path.is_symlink() or not path.is_file() or not path.stat().st_size:
        raise RuntimeError(f"缺少发布附件 {path.name}，请检查打包任务")
    return f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.name}\n"


def assemble(version: str, source: Path, output: Path) -> None:
    """只接收打包任务在运行测试后记录的摘要，拒绝替换或遗漏附件。"""
    files = [source / name for name in _names(version)]
    lines = [_checksum(file) for file in files]
    if (source / "SHA256SUMS").read_text(encoding="utf-8") != "".join(lines[:2]):
        raise RuntimeError("Python 包与构建摘要不匹配")
    for file, line in zip(files[2:], lines[2:], strict=True):
        if file.with_name(file.name + ".sha256").read_text(encoding="utf-8") != line:
            raise RuntimeError(f"{file.name} 与验收摘要不匹配")
    output.mkdir(parents=True, exist_ok=False)
    for file in files:
        shutil.copyfile(file, output / file.name)
    (output / "SHA256SUMS").write_text("".join(lines), encoding="utf-8")
    print(f"Verified {len(lines)} artifacts for {version}")


def _gh(*args: str) -> str:
    return subprocess.check_output(["gh", *args], text=True).strip()


def _api(path: str) -> dict:
    return json.loads(_gh("api", path))


def _verify_tag(repo: str, tag: str, commit: str) -> str:
    obj = _api(f"repos/{repo}/git/ref/tags/{quote(tag, safe='')}")["object"]
    notes = ""
    while obj["type"] == "tag":
        annotation = _api(f"repos/{repo}/git/tags/{obj['sha']}")
        notes = notes or annotation["message"]
        obj = annotation["object"]
    if obj["type"] != "commit" or obj["sha"] != commit:
        raise RuntimeError(f"标签 {tag} 应指向已验证的提交 {commit}")
    return notes


def _find_release(repo: str, tag: str) -> dict | None:
    pages = json.loads(_gh("api", "--paginate", "--slurp", f"repos/{repo}/releases?per_page=100"))
    releases = [release for page in pages for release in page if release["tag_name"] == tag]
    if len(releases) > 1:
        raise RuntimeError(f"标签 {tag} 有多个 Release，请检查 GitHub 上的发布记录")
    return releases[0] if releases else None


def _missing_assets(release: dict, files: list[Path], prerelease: bool) -> list[Path]:
    if release["prerelease"] != prerelease:
        raise RuntimeError("GitHub Release 的预发行状态与包版本不匹配")
    missing = {file.name: file for file in files}
    for asset in release["assets"]:
        name = asset["name"]
        file = missing.pop(name, None)
        if file is None:
            raise RuntimeError(f"GitHub Release 存在意外的附件 {name}")
        digest = "sha256:" + hashlib.sha256(file.read_bytes()).hexdigest()
        if (
            asset["state"] != "uploaded"
            or asset["size"] != file.stat().st_size
            or asset.get("digest") != digest
        ):
            raise RuntimeError(f"GitHub Release 的附件 {name} 与已验证的构建产物不一致")
    return list(missing.values())


def publish(repo: str, tag: str, commit: str, prerelease: bool, directory: Path) -> str:
    tag_notes = _verify_tag(repo, tag, commit)
    version = tag.removeprefix("v")
    files = [directory / name for name in _names(version)]
    sums = directory / "SHA256SUMS"
    if "".join(_checksum(f) for f in files) != sums.read_text(encoding="utf-8"):
        raise RuntimeError("待发布文件与 SHA256SUMS 不一致")
    files.append(sums)

    flags = ["--prerelease", "--latest=false"] if prerelease else []
    release = _find_release(repo, tag)
    if release is None:
        with TemporaryDirectory() as temp_dir:
            notes = Path(temp_dir) / "release-notes.md"
            body = tag_notes or _api(f"repos/{repo}/git/commits/{commit}")["message"]
            notes.write_text(body, encoding="utf-8")
            _gh(
                "release",
                "create",
                tag,
                *map(str, files),
                "--repo",
                repo,
                "--verify-tag",
                "--target",
                commit,
                "--draft",
                "--title",
                f"SouWen {tag}",
                "--notes-file",
                str(notes),
                *flags,
            )
        release_id = _gh(
            "release", "view", tag, "--repo", repo, "--json", "databaseId", "--jq", ".databaseId"
        )
        release = _api(f"repos/{repo}/releases/{release_id}")

    path = f"repos/{repo}/releases/{release['id']}"
    missing = _missing_assets(release, files, prerelease)
    if release["draft"]:
        if missing:
            _gh("release", "upload", tag, *map(str, missing), "--repo", repo)
            release = _api(path)
        if _missing_assets(release, files, prerelease):
            raise RuntimeError("发布草稿的附件不完整，请重跑发布任务")
        _verify_tag(repo, tag, commit)
        _gh("release", "edit", tag, "--repo", repo, "--verify-tag", "--draft=false", *flags)
        release = _api(path)

    if (
        release["tag_name"] != tag
        or release["draft"]
        or _missing_assets(release, files, prerelease)
    ):
        raise RuntimeError(f"GitHub Release {tag} 的发布状态或附件不完整")
    return release["html_url"]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--assemble", metavar="VERSION")
    args = parser.parse_args()
    if args.assemble:
        assemble(args.assemble, Path("incoming"), Path("verified"))
    else:
        print(
            publish(
                os.environ["GH_REPO"],
                os.environ["GITHUB_REF_NAME"],
                os.environ["RELEASE_SHA"],
                os.environ["RELEASE_PRERELEASE"] == "true",
                Path("dist"),
            )
        )
