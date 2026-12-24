"""按需核对 GitHub 体检日志，保留逐源计数并在本机比较同一出口的多次结果。"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))

from scripts import census  # noqa: E402

REPO = "BlueSkyXN/SouWen"
LEGS = ("on", "off")
JOB = "Verify and compare both exits"


def _command(*args: str) -> str:
    return subprocess.run(
        args, cwd=ROOT, capture_output=True, text=True, timeout=60, check=True
    ).stdout


def _log(job: int) -> str:
    # gh 的原始输出含终端控制符。仅在内存解析，不输出原始日志或保留请求内容。
    text = _command(
        "gh", "api", f"repos/{REPO}/actions/jobs/{job}/logs", "--allow-escape-sequences"
    )
    return re.sub(r"^\d{4}-\d\d-\d\dT\S+Z ", "", text, flags=re.M)


def validate(run: dict) -> None:
    """离线重放和生成公开文档前都核对两侧计数，拒绝混入缺测或损坏的快照。"""
    if (
        any(type(run[k]) is not int or run[k] < 1 for k in ("run_id", "attempt"))
        or not re.fullmatch("[a-f0-9]{40}", run["sha"])
        or not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", run["created_at"])
        or not run["samples"]
    ):
        raise ValueError("运行标识或样本信息无效")
    catalogs = []
    for leg in LEGS:
        if run[leg]["label"] != f"warp-{leg}":
            raise ValueError("出口标签不匹配")
        seen = set()
        for row in run[leg]["verdicts"]:
            label = row["label"]
            if label in seen or not re.fullmatch(r"[a-z][a-z0-9_-]{0,127}", label):
                raise ValueError("来源重复或名称无效")
            seen.add(label)
            n, total = row["valid_count"], row["total"]
            if (
                type(n) is not int
                or type(total) is not int
                or total not in (0, 3)
                or not 0 <= n <= total
                or row["outcome"] != census.verdict_from_counts(label, n, total, detail="").outcome
                or (total and not re.fullmatch("[a-f0-9]{64}", run["samples"].get(label, "")))
                or (
                    not total
                    and row["detail"] not in ("missing_configuration", "disabled", "not_eligible")
                )
            ):
                raise ValueError(f"{label} 的计数、状态或样本标识无效")
        catalogs.append(seen)
    if catalogs[0] != catalogs[1] or not catalogs[0].issuperset(run["samples"]):
        raise ValueError("来源目录或探测样本不完整")


def _leg(log: str, summary: str, name: str, sha: str, plan: list[dict]) -> dict:
    """逐项核对固定样本，排除同一份日志中随后执行的领域、抓取和 doctor 检查。"""
    if not re.search(rf"^image revision label: {sha}$", log, re.M):
        raise ValueError(f"{name} 镜像版本不符")
    if name == "warp-on" and not re.search(
        r"^warp=on verified after [1-9]\d* attempts$", log, re.M
    ):
        raise ValueError("WARP 未核验，不能将回退直连记作独立出口")
    end = re.search(rf"^census sources \[{name}\]: overall=\w+ valid=(\d+)/(\d+)", log, re.M)
    if not end:
        raise ValueError(f"{name} 缺少来源体检小结")
    rows = re.findall(r"^\[(ok |MISS)\] (.+?) \| sources=", log[: end.start()], re.M)
    if len(rows) != len(plan):
        raise ValueError(f"{name} 预期 {len(plan)} 个样本，实际 {len(rows)} 个")
    probes = []
    for (mark, row), sample in zip(rows, plan, strict=True):
        label, query = sample["target"], sample["query"][:60]
        prefix = f"{label} :: {query} :: "
        if not row.startswith(prefix):
            raise ValueError(f"{name} 样本或顺序与被测提交不一致")
        detail = row.removeprefix(prefix)
        code = detail if detail in census.PROVIDER_ERROR_CODES else ""
        probes.append(census.ProbeOutcome(label, query, mark == "ok ", error=code))
    if (sum(p.valid for p in probes), len(probes)) != tuple(map(int, end.groups())):
        raise ValueError(f"{name} 逐项结果与原始计数不一致")

    # 缺配置的来源可能有失败探测，也可能完全不在样本清单里。以同次核验的目录为准。
    catalog = {p.label: "available" for p in probes}
    skip = re.search(rf"^- {name} .*?SKIP。(.+)。$", summary, re.M)
    if skip:
        for item in skip[1].split(", "):
            key, reason = item.removesuffix(")").split(" (")
            catalog[key] = reason
    verdicts = census.source_statuses(
        {"availability": catalog, "verdicts": [asdict(v) for v in census.aggregate(probes)]}
    )
    counts = Counter(v["outcome"] for v in verdicts)
    totals = re.search(
        rf"^\| {name} \| (?:PASS|FAIL) \| .*?\| (\d+) / (\d+) / (\d+) \|$", summary, re.M
    )
    failed = re.search(rf"^- {name} 单源失败包括 (.+)。$", summary, re.M)
    if not totals or tuple(map(int, totals.groups())) != (
        counts["PASS"],
        counts["WARN"],
        counts["FAIL"],
    ):
        raise ValueError(f"{name} 单源统计与双出口汇总不一致")
    if {v["label"] for v in verdicts if v["outcome"] == "FAIL"} != (
        set(failed[1].split(", ")) if failed else set()
    ):
        raise ValueError(f"{name} 失败来源与双出口汇总不一致")
    return {"label": name, "verdicts": verdicts}


def collect(run_id: int) -> dict:
    if run_id <= 0:
        raise ValueError("运行 ID 应为正整数")
    run = json.loads(
        _command(
            "gh",
            "run",
            "view",
            str(run_id),
            "-R",
            REPO,
            "--json",
            "databaseId,headSha,createdAt,status,attempt,jobs",
        )
    )
    sha = run["headSha"]
    if (
        run["databaseId"] != run_id
        or run["status"] != "completed"
        or not re.fullmatch("[a-f0-9]{40}", sha)
    ):
        raise ValueError(f"运行 {run_id} 未完成或提交信息错误")
    names = [JOB, "census (on)", "census (off)"]
    jobs = {j["name"].removeprefix("census / "): j for j in run["jobs"]}
    if not all(n in jobs and jobs[n]["status"] == "completed" for n in names):
        raise ValueError(f"运行 {run_id} 缺少双出口验证作业")
    # 即使调用方当前的工作树已更新，也要按被测版本的样本重建顺序和统计分母。
    queries = json.loads(
        _command(
            "gh",
            "api",
            f"repos/{REPO}/contents/scripts/census/queries.json?ref={sha}",
            "-H",
            "Accept: application/vnd.github.raw+json",
        )
    )
    plan = census.select_queries(queries, "sources", None)
    with ThreadPoolExecutor(max_workers=3) as pool:
        summary, on, off = pool.map(_log, [jobs[n]["databaseId"] for n in names])
    if f"提交 `{sha}`" not in summary or not re.search(
        "^## 双出口体检 · (PASS|FAIL)$", summary, re.M
    ):
        raise ValueError(f"运行 {run_id} 缺少同一提交的有效汇总")
    samples = defaultdict(list)
    for sample in plan:
        samples[sample["target"]].append(sample)
    return {
        "run_id": run_id,
        "attempt": run["attempt"],
        "sha": sha,
        "created_at": run["createdAt"],
        "samples": {
            k: sha256(json.dumps(v, sort_keys=True).encode()).hexdigest()
            for k, v in samples.items()
        },
        "on": _leg(on, summary, "warp-on", sha, plan),
        "off": _leg(off, summary, "warp-off", sha, plan),
    }


def _trend(series: list[dict | None]) -> tuple[str, int, str]:
    """从最新一次向前看。跳过、缺测和变更样本均中断连续计数。"""
    latest = series[0]
    if not latest or not latest["total"]:
        return "跳过" if latest else "未测", 0, "SKIP"
    count, total = latest["valid_count"], latest["total"]
    value = f"{count}/{total}"
    if len(series) > 1 and (last := series[1]) and last["total"]:
        delta = 100 * (count / total - last["valid_count"] / last["total"])
        value += f" ({delta:+.1f})" if delta else " (持平)"
    streak = 0
    for row in series:
        if not row or row["outcome"] != "FAIL":
            break
        streak += 1
    return value, streak, latest["outcome"]


def _action(on: str, off: str, streak: int) -> tuple[int, str]:
    if on == off == "SKIP":
        return 5, "缺配置或禁用，按需核对"
    if on == off == "FAIL":
        return 0, "双侧失败，复测并检查来源响应与解析"
    if "FAIL" in (on, off):
        side = "开启" if on == "FAIL" else "关闭"
        return (1 if streak >= 2 else 2), f"复测 WARP {side}侧，排查限流和线路差异"
    if "SKIP" in (on, off):
        return 2, "核对两侧来源配置"
    if "WARN" in (on, off):
        return 3, "仅 1 个样本有效，复查失败样本"
    return 4, "继续观察"


def render(history: list[dict]) -> str:
    for run in history:
        validate(run)
    # 一个运行只取最后一次尝试，按创建时间排序，补录旧运行不改变当前基准。
    latest = {r["run_id"]: r for r in sorted(history, key=lambda r: r["attempt"])}
    runs = sorted(latest.values(), key=lambda r: (r["created_at"], r["run_id"]), reverse=True)
    lines = [
        "# 来源体检对比",
        "",
        "只统计已导入的双出口运行，按创建时间倒序。同一个运行有多次尝试时只取最后一次。分母为实际受测来源的固定样本数，随来源增减而变化。跳过项不计入有效率。",
        "",
        "| 时间（UTC） | 运行 / 尝试 | 提交 | WARP 开启有效样本 | WARP 关闭有效样本 |",
        "|---|---|---|---:|---:|",
    ]
    tables = []
    for run in runs:
        rid = run["run_id"]
        cells = [
            run["created_at"][:16].replace("T", " "),
            f"[{rid}](https://github.com/{REPO}/actions/runs/{rid}) / {run['attempt']}",
            f"`{run['sha'][:8]}`",
        ]
        table = {}
        for leg in LEGS:
            values = run[leg]["verdicts"]
            table[leg] = {v["label"]: v for v in values}
            n = sum(v["valid_count"] for v in values)
            d = sum(v["total"] for v in values)
            cells.append(f"{n}/{d} ({n / d:.1%})" if d else "未测")
        tables.append(table)
        lines.append("| " + " | ".join(cells) + " |")
    lines += [
        "",
        "## 最新一轮处置清单",
        "",
        "括号为较上一轮的有效率变化（百分点）。连续失败从最新一次向前统计该出口连续 0 个有效样本的轮数。新来源、缺测、跳过或固定样本变更时不跨轮比较。清单仅供复核，不自动停用来源。",
        "",
        "| 来源 | 开启 | 连续失败 | 关闭 | 连续失败 | 建议 |",
        "|---|---:|---:|---:|---:|---|",
    ]
    entries = []
    for key in tables[0]["on"].keys() | tables[0]["off"].keys():
        sample = runs[0]["samples"].get(key)
        on, off = (
            _trend(
                [
                    t[leg].get(key) if r["samples"].get(key) == sample else None
                    for r, t in zip(runs, tables, strict=True)
                ]
            )
            for leg in LEGS
        )
        streak = max(on[1], off[1])
        priority, action = _action(on[2], off[2], streak)
        entries.append(
            (
                priority,
                -streak,
                key,
                f"| `{key}` | {on[0]} | {on[1]} | {off[0]} | {off[1]} | {action} |",
            )
        )
    return "\n".join([*lines, *(row[-1] for row in sorted(entries)), ""])


def _write(path: Path, text: str) -> None:
    with TemporaryDirectory(dir=path.parent) as tmp:
        staged = Path(tmp) / path.name
        staged.write_text(text, encoding="utf-8")
        staged.replace(path)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, default=ROOT / "local/source-history")
    parser.add_argument(
        "--run-id", type=int, action="append", default=[], help="联网导入指定运行，可重复"
    )
    parser.add_argument("--latest", action="store_true", help="联网读取 main 最新一次已完成的体检")
    args = parser.parse_args(argv)
    folder = args.directory
    try:
        if args.latest:
            runs = json.loads(
                _command(
                    "gh",
                    "run",
                    "list",
                    "-R",
                    REPO,
                    "--workflow",
                    "census.yml",
                    "--branch",
                    "main",
                    "--status",
                    "completed",
                    "--limit",
                    "1",
                    "--json",
                    "databaseId",
                )
            )
            if not runs:
                raise ValueError("main 没有已完成的体检")
            args.run_id.append(runs[0]["databaseId"])
        collected = [collect(rid) for rid in dict.fromkeys(args.run_id)]
        previous = [json.loads(p.read_text(encoding="utf-8")) for p in folder.glob("run-*.json")]
        if not collected and not previous:
            raise ValueError("没有本地记录，请先用 --latest 或 --run-id 导入")
        report = render(previous + collected)
        folder.mkdir(parents=True, exist_ok=True)
        for item in collected:
            file = folder / f"run-{item['run_id']}-{item['attempt']}.json"
            _write(file, json.dumps(item, ensure_ascii=False, indent=2) + "\n")
        _write(folder / "history.md", report)
        print(folder / "history.md")
        return 0
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
        subprocess.SubprocessError,
    ) as exc:
        print(f"无法生成来源对比，请检查 gh 登录、提交、运行日志及本地记录：{exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
