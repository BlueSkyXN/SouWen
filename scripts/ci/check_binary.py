"""在空目录、隔离 HOME 和不含 Python 的 PATH 下验证实际交付的单文件。"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import socket
import statistics
import subprocess
from tempfile import TemporaryDirectory
import time

ROOT = Path(__file__).resolve().parents[2]


def isolated_environment(home: Path, bindir: Path) -> dict[str, str]:
    env = {
        key: os.environ[key]
        for key in ("SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT")
        if key in os.environ
    }
    for key in ("HOME", "USERPROFILE", "TMPDIR", "TEMP", "TMP", "XDG_CACHE_HOME"):
        env[key] = str(home)
    # Windows 的单文件启动器通过系统已知文件夹查找缓存。临时用户也需要
    # USERPROFILE 下真实存在的 AppData 目录，单独设置环境变量不够。
    for key, folder in (("LOCALAPPDATA", "Local"), ("APPDATA", "Roaming")):
        path = home / "AppData" / folder
        path.mkdir(parents=True, exist_ok=True)
        env[key] = str(path)
    env.update(PATH=str(bindir), LANG="en_US.UTF-8", PYTHONNOUSERSITE="1")
    return env


def check_help(help_text: str) -> None:
    # 只检查 argparse 列出的子命令。--dns-server 中也有 serve 字样。
    commands = re.search(r"\{(search,[a-z,]+)\}", help_text)
    expected = {"search", "fetch", "sources", "stats", "doctor", "config", "skill"}
    if not commands or set(commands.group(1).split(",")) != expected:
        raise ValueError("单文件命令清单异常")
    for option in ("--interface", "--egress-ip", "--dns-server", "--hosts"):
        if option not in help_text:
            raise ValueError(f"单文件缺少网络选项 {option}")


def check(binary: Path, version: str, *, live: bool) -> None:
    from souwen.providers.catalog import source_modules

    with TemporaryDirectory() as folder:
        home = Path(folder).resolve()
        # 既验证 Release 原名，也验证放到 PATH 后改名为 souwen 的常见用法。
        bindir = home / "bin"
        bindir.mkdir()
        entry = bindir / binary.name
        shutil.copy2(binary, entry)
        env = isolated_environment(home, bindir)

        def run(*args: str, code: int = 0) -> str:
            proc = subprocess.run(
                [str(entry), *args], cwd=home, env=env, capture_output=True, timeout=120
            )
            if proc.returncode != code:
                raise RuntimeError(
                    f"{args} 退出 {proc.returncode}，预期 {code}。{proc.stderr.decode('utf-8', 'replace')[-800:]}"
                )
            return (proc.stderr if code == 2 else proc.stdout).decode("utf-8")

        def data(*args: str) -> dict:
            return json.loads(run(*args, "--json"))

        timings = []
        for _ in range(6):
            start = time.perf_counter()
            if run("--version").strip() != f"souwen {version}":
                raise ValueError("单文件与 wheel 的版本不一致")
            timings.append((time.perf_counter() - start) * 1000)
        print(
            f"{entry.name}  {entry.stat().st_size:,} bytes  first {timings[0]:.1f} ms  repeat median {statistics.median(timings[1:]):.1f} ms",
            flush=True,
        )
        check_help(run("--help"))
        loopback = next(
            (
                name
                for _, name in socket.if_nameindex()
                if name in {"lo", "lo0"} or "loopback" in name.lower()
            ),
            None,
        )
        binding = ["--interface", loopback] if loopback else []
        if not data(
            "config",
            "check",
            *binding,
            "--egress-ip",
            "127.0.0.1",
            "--dns-server",
            "127.0.0.1",
            "--hosts",
            "sample.test=192.0.2.1",
        )["ok"]:
            raise ValueError("单文件未通过本机网络绑定检查")
        print("PASS  local binding", "interface + IP" if loopback else "IP only", flush=True)
        notices = run("--licenses").lower()
        if not all(
            name in notices
            for name in ("cpython ", f"souwen {version}", "curl_cffi ", "lxml ", "nuitka ")
        ):
            raise ValueError("单文件缺少运行时或依赖包的许可声明")
        sources = data("sources")["sources"]
        catalog = source_modules()
        if sorted(s["id"] for s in sources) != sorted(catalog):
            raise ValueError("单文件的来源清单与已验证的 wheel 不一致")
        for row in sources:
            metrics = getattr(catalog[row["id"]], "SOURCE_METRICS", None)
            if tuple(row["stats_modes"]) != (metrics.modes if metrics else ()):
                raise ValueError("单文件的计数能力与 wheel 不一致")
        doctor = data("doctor")
        deps = doctor["optional_packages"]
        if {name for name, enabled in deps.items() if enabled} != {"curl_cffi", "trafilatura"}:
            raise ValueError(f"单文件依赖与交付范围不符 {deps}")
        if not data("config", "check")["ok"] or "error" not in json.loads(
            run("stats", "unknown", "--json", code=2)
        ):
            raise ValueError("配置或 JSON 错误通道异常")
        sample = home / "offline.yaml"
        sample.write_text("sources:\n  ietf:\n    enabled: false\n", encoding="utf-8")
        if (
            json.loads(run("stats", "ietf", "--config", str(sample), "--json", code=1))["stats"][0][
                "status"
            ]
            != "unavailable"
        ):
            raise ValueError("单文件没有正确应用停用配置")
        # 读取内置的冻结样本。点名已禁用的来源，此项不访问真实网络。
        (report,) = json.loads(
            run(
                "doctor",
                "--config",
                str(sample),
                "--live",
                "--only",
                "ietf",
                "--level",
                "direct",
                "--json",
            )
        )
        if [(v["source"], v["outcome"]) for v in report["verdicts"]] != [("ietf", "SKIP")]:
            raise ValueError("内置样本没有正确识别已禁用的来源")
        bundled = Path(data("skill", "path")["path"])
        samples = bundled.parents[1] / "server/census_queries.json"
        if samples.read_bytes() != (ROOT / "scripts/census/queries.json").read_bytes():
            raise ValueError("单文件的体检样本与代码仓库不一致")
        original = ROOT / "src/souwen/skills/souwen"
        for index, name in enumerate((binary.name, "souwen" + (".exe" if os.name == "nt" else ""))):
            entry = entry.rename(bindir / name) if name != entry.name else entry
            parent = home / f"技能 {index}"
            args = ("skill", "install", "--dir", str(parent))
            if data(*args, "--dry-run")["status"] != "planned" or parent.exists():
                raise ValueError("预览安装不应写文件")
            installed = Path(data(*args)["path"])
            if data(*args)["status"] != "unchanged":
                raise ValueError("重复安装结果不一致")
            locator = (installed / "cli-path.txt").read_text(encoding="utf-8").strip()
            if not Path(locator).samefile(entry):
                raise ValueError("Skill 应指向下载的外部入口")
            for source in original.rglob("*"):
                if source.is_file():
                    for root in (bundled, installed):
                        if (
                            root / source.relative_to(original)
                        ).read_bytes() != source.read_bytes():
                            raise ValueError(f"Skill 文件缺失或不一致 {source.name}")
        print(f"PASS  {len(sources)} sources, isolated CLI, cached resources and Skill", flush=True)
        if live:
            check_live(run)


def check_live(run) -> None:
    """使用独立来源做真实 TLS 和解析检查。某一站限流时允许同类检查转到备用站。"""
    checks = {
        "stats": (("stats", provider, "--refresh") for provider in ("datacite", "pubmed", "eric")),
        "search": (
            ("search", query, "--provider", provider, "--limit", "1", "--stats")
            for provider, query in (
                ("ietf", "RFC 8200"),
                ("crossref", "ethernet"),
                ("openalex", "ethernet"),
            )
        ),
        "fetch": (
            ("fetch", url, "--provider", "builtin-fetch", "--max-chars", "1200")
            for url in (
                "https://www.rfc-editor.org/rfc/rfc8200.txt",
                "https://arxiv.org/stats/monthly_submissions",
            )
        ),
    }
    for action, candidates in checks.items():
        for args in candidates:
            try:
                result = json.loads(run(*args, "--json"))
            except RuntimeError as exc:
                print(f"WARN  {exc}", flush=True)
                continue
            if action == "fetch":
                ok = len(result["content"]) >= 300 and result["sources"] == ["builtin-fetch"]
            else:
                (row,) = result["stats"]
                count = row["matched" if action == "search" else "corpus_count"]
                ok = row["status"] == "reported" and type(count) is int and count > 0
                if action == "search":
                    ok = ok and result["returned"] == row["returned"] == 1
            if ok:
                print("PASS ", *args, flush=True)
                break
        else:
            raise RuntimeError(f"单文件未通过 {action} 联网验证")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("version")
    parser.add_argument("--live", action="store_true", help="另做真实统计、搜索及原文读取")
    parser.add_argument("--record", action="store_true", help="成功后在文件旁记录构建摘要")
    args = parser.parse_args()
    check(args.binary, args.version, live=args.live)

    if args.record:
        path = args.binary
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        path.with_name(path.name + ".sha256").write_text(
            f"{digest}  {path.name}\n", encoding="utf-8"
        )
