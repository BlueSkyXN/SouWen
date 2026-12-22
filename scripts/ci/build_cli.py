"""从已安装的发布 wheel 构建当前操作系统和 CPU 对应的单文件 CLI。"""

from __future__ import annotations

import argparse
import hashlib
import platform
import shutil
import subprocess
import sys
import sysconfig
from importlib.metadata import distribution, distributions
from pathlib import Path
from tempfile import TemporaryDirectory


def target_name(system: str, machine: str) -> str:
    os_id = {"Darwin": "darwin", "Linux": "linux", "Windows": "windows"}[system]
    arch = {"arm64": "arm64", "aarch64": "arm64", "x86_64": "amd64", "amd64": "amd64"}[
        machine.lower()
    ]
    return f"souwen-{os_id}-{arch}" + (".exe" if os_id == "windows" else "")


def notices() -> str:
    """在独立构建环境收集解释器、应用及依赖包提供的许可证文本。"""
    roots = [Path(sysconfig.get_path("stdlib")), Path(sys.base_prefix)]
    license_file = next((p / "LICENSE.txt" for p in roots if (p / "LICENSE.txt").is_file()), None)
    if not license_file:
        raise RuntimeError("未找到当前 CPython 随附的 LICENSE.txt")
    sections = [f"CPython {platform.python_version()}", license_file.read_text(encoding="utf-8")]
    for dist in sorted(distributions(), key=lambda d: d.name.lower()):
        if dist.name.lower() in {"pip", "setuptools", "wheel", "ordered-set"}:
            continue
        for path in sorted(dist.files or (), key=str):
            if ".dist-info/" not in str(path) or not path.name.lower().startswith(
                ("license", "licence", "notice", "copying", "copyright")
            ):
                continue
            sections.extend(
                (
                    f"{dist.name} {dist.version} · {path.name}",
                    dist.locate_file(path).read_text(encoding="utf-8", errors="replace"),
                )
            )
    return "\n\n".join(sections)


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
    text = notices()
    key = hashlib.sha256((package.read_text("RECORD") + text).encode()).hexdigest()[:16]
    cache = f"{{CACHE_DIR}}/SouWen/{package.version}/{target}-{key}"
    output.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory() as tmp:
        entry = Path(tmp) / "binary_main.py"
        shutil.copyfile(Path(__file__).with_name("binary_main.py"), entry)
        (Path(tmp) / "NOTICES.txt").write_text(text, encoding="utf-8")
        flags = [
            "--mode=onefile",
            f"--jobs={jobs}",
            "--lto=no",
            "--python-flag=isolated",
            f"--onefile-tempdir-spec={cache}",
            f"--output-filename={target}",
            "--include-package=souwen.providers",
            # dnspython 按应答记录类型动态导入 A、AAAA、CNAME 等解析器。
            "--include-package=dns.rdtypes",
            "--include-package-data=souwen",
            "--include-data-files=NOTICES.txt=souwen/NOTICES.txt",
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
