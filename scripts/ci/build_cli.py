"""从已安装的发布 wheel 构建当前操作系统和 CPU 对应的单文件 CLI。"""

from __future__ import annotations

import argparse
import hashlib
import platform
import shutil
import subprocess
import sys
from importlib.metadata import distribution
from pathlib import Path
from tempfile import TemporaryDirectory


def target_name(system: str, machine: str) -> str:
    os_id = {"Darwin": "darwin", "Linux": "linux", "Windows": "windows"}[system]
    arch = {"arm64": "arm64", "aarch64": "arm64", "x86_64": "amd64", "amd64": "amd64"}[
        machine.lower()
    ]
    return f"souwen-{os_id}-{arch}" + (".exe" if os_id == "windows" else "")


def build(output: Path, expected: str, jobs: int) -> None:
    target = target_name(platform.system(), platform.machine())
    if target != expected:
        raise ValueError(f"本机只能构建 {target}，请核对 runner 架构")
    package = distribution("souwen")
    if (
        not package.files
        or not package.read_text("RECORD")
        or not package.locate_file("souwen/server/census_queries.json").is_file()
    ):
        raise ValueError("请安装本次构建的 SouWen wheel 和 tls、web 依赖")
    key = hashlib.sha256(package.read_text("RECORD").encode()).hexdigest()[:16]
    cache = f"{{CACHE_DIR}}/SouWen/{package.version}/{target}-{key}"
    output.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory() as tmp:
        entry = Path(tmp) / "binary_main.py"
        shutil.copyfile(Path(__file__).with_name("binary_main.py"), entry)
        flags = [
            "--mode=onefile",
            f"--jobs={jobs}",
            "--lto=no",
            "--python-flag=isolated",
            f"--onefile-tempdir-spec={cache}",
            f"--output-filename={target}",
            "--include-package=souwen.providers",
            "--include-package-data=souwen",
            "--include-package-data=trafilatura",
            "--include-package-data=curl_cffi",
            "--nofollow-import-to=playwright,fastapi,starlette,uvicorn,mcp,pytest",
        ]
        if sys.platform == "win32":
            flags.extend(["--msvc=latest", "--assume-yes-for-downloads"])
        subprocess.run(
            [sys.executable, "-I", "-m", "nuitka", *flags, entry.name], cwd=tmp, check=True
        )
        shutil.copy2(Path(tmp) / target, output / target)
    print(f"{target}  {(output / target).stat().st_size:,} bytes")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target")
    parser.add_argument("--out", type=Path, default=Path("dist"))
    parser.add_argument("--jobs", type=int, default=3)
    args = parser.parse_args()
    build(args.out, args.target, args.jobs)
