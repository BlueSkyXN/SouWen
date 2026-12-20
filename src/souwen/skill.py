"""把随包提供的 Agent Skill 安装到用户选择的目录。"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from souwen.cli_output import emit

_SKILL = Path(__file__).with_name("skills") / "souwen"


def _executable(*, standalone: bool) -> Path | None:
    if standalone:
        # Nuitka 的 sys.executable 指向缓存中的内部程序。Skill 需要用户下载的入口。
        from shutil import which

        path = Path(which(sys.argv[0]) or sys.argv[0]).absolute()
        return path if path.is_file() else None
    name = "souwen.exe" if os.name == "nt" else "souwen"
    # pip --user 等安装方式会将入口放在解释器目录之外。
    invoked = Path(sys.argv[0]).absolute()
    if invoked.name == name and invoked.is_file():
        return invoked
    executable = Path(sys.executable).absolute().with_name(name)
    return executable if executable.is_file() else None


def run_skill(args: argparse.Namespace, *, standalone: bool = False) -> int:
    if not (_SKILL / "SKILL.md").is_file():
        raise FileNotFoundError("SKILL.md")
    if args.action == "path":
        emit({"path": str(_SKILL)}, str(_SKILL), args.json)
        return 0
    root = (args.dir or Path("~/.agents/skills")).expanduser().absolute()
    destination = root / "souwen"
    files = {p.relative_to(_SKILL): p.read_bytes() for p in _SKILL.rglob("*") if p.is_file()}
    if executable := _executable(standalone=standalone):
        files[Path("cli-path.txt")] = (str(executable) + "\n").encode("utf-8")
    if destination.is_symlink():
        raise FileExistsError
    if destination.exists():
        for relative, expected in files.items():
            target = destination / relative
            if not target.is_file() or target.read_bytes() != expected:
                raise FileExistsError
        status = "unchanged"
    elif args.dry_run:
        status = "planned"
    else:
        root.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=root) as temp:
            staging = Path(temp) / "souwen"
            for relative, data in files.items():
                target = staging / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
            staging.rename(destination)
        status = "installed"
    emit({"path": str(destination), "status": status}, f"{status}  {destination}", args.json)
    return 0
