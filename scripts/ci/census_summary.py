"""复核同一次根镜像体检的两组报告，区分上游波动、出口回退和验证错误。"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from hashlib import sha256
from pathlib import Path

from scripts import census


def _read(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def _report(folder: Path, mode: str, queries: dict) -> dict:
    report = _read(folder / f"{mode}.json")
    plan = census.select_queries(queries, mode, None)
    if report["schema_version"] != 1 or report["script"] != "census":
        raise ValueError(f"{mode} 的体检报告格式不受支持")
    if report["label"] != folder.name or report["mode"] != mode or not plan:
        raise ValueError(f"{mode} 的出口或模式不匹配")
    probes = [census.ProbeOutcome(**p) for p in report["probes"]]
    for probe, sample in zip(probes, plan, strict=True):
        if (probe.label, probe.query) != (sample["target"], sample["query"]):
            raise ValueError(f"{mode} 的样本或顺序与冻结输入不一致")
        minimum = sample["min_chars" if sample["kind"] == "fetch" else "min_results"]
        if not isinstance(probe.valid, bool) or (
            probe.valid and (probe.http_status != 200 or probe.result_count < minimum)
        ):
            raise ValueError(f"{mode} 的有效结果与响应状态或数量不一致")

    checked = census.build_report(mode=mode, label=folder.name, base_url="", outcomes=probes)
    if mode == "fetch":
        continuation = report["continuation"]
        if continuation.startswith("FAIL "):
            checked["overall"] = "FAIL"
        else:
            long_page = next(
                (p for p in probes if p.valid and 20_000 < p.result_count < 200_000), None
            )
            if not long_page:
                raise ValueError("缺少长文续读样本")
            n = long_page.result_count
            if continuation != f"PASS {long_page.label} chars={n} pages={(n + 19_999) // 20_000}":
                raise ValueError("续读记录与抓取样本不一致")
    if any(report[k] != checked[k] for k in ("total", "valid_count", "overall", "verdicts")):
        raise ValueError(f"{mode} 的统计与逐条结果不一致")
    return report


_ARCHIVE_RESULTS = frozenset(
    """content empty cancelled SourceUnavailableError RateLimitError HTTPStatusError ValueError
    JSONDecodeError TimeoutError TimeoutException ConnectTimeout ReadTimeout WriteTimeout PoolTimeout
    NetworkError ConnectError ReadError WriteError RemoteProtocolError ProxyError""".split()
)
_ARCHIVE_REJECTIONS = {
    "invalid_upstream_response": ("empty", "projection", "interstitial"),
    "provider_unavailable": ("response",),
}


def _fetch_failure(probe: dict, events: list[re.Match], has_archive_stages: bool) -> dict:
    status = probe.get("http_status")
    if type(status) is not int or not 100 <= status <= 599:
        status = "unknown"
    reason = {
        200: "invalid_content",
        401: "unauthorized",
        403: "forbidden",
        429: "rate_limited",
        502: "bad_gateway",
        504: "gateway_timeout",
    }.get(status, "unknown")
    cause = "unknown"
    if status == 200 and probe.get("error") in (
        "invalid_payload",
        "below_min_chars",
        "verification_marker",
    ):
        cause = probe["error"]
    if status == "unknown" and probe.get("error") in (
        "request timed out",
        "request failed: TimeoutError",
    ):
        reason = "client_timeout"
    # 只有 429 会触发重试。入口限流不进抓取，即使只有一条 429 记录也可能来自首轮。
    final = [e for e in events if e["final"] == str(status)]
    archive = static = browser = "unknown"
    if status != 429 and len(final) == 1:
        event = final[0]
        reason = event["reason"]
        static = int(event["static"]) or "unknown"
        browser = int(event["browser"]) or "unknown"
        if event["archive"] == "0":
            archive = "not_started"
        elif status == 502 and event["cause"] in _ARCHIVE_REJECTIONS.get(reason, ()):
            cause = f"archive_{event['cause']}"
    # 任一次启动过存档查询，整笔样本就有存档活动。
    if has_archive_stages or any(e["archive"] == "1" for e in events):
        archive = "started"
    return {
        "final_http": status,
        "reason": reason,
        "cause": cause,
        "static_http": static,
        "browser_http": browser,
        "archive": archive,
    }


def _fetch_evidence(folder: Path, fetch: dict) -> tuple[dict, dict]:
    """只匹配已校验的冻结样本。旧报告没有请求级记录，服务状态不能反推出源站状态。"""
    path = folder / "archive-stages.txt"
    labels = {sha256(p["query"].encode()).hexdigest()[:12]: p["label"] for p in fetch["probes"]}
    traces: dict[str, list[dict]] = {}
    attempts: dict[str, list[re.Match]] = {}
    lines = path.read_text(encoding="utf-8").splitlines() if path.is_file() else ()
    for line in lines:
        match = re.fullmatch(
            r"archive_fetch key=([a-f0-9]{12}) stage=(fetch|availability|index|retry|snapshot|extract) "
            r"result=([a-zA-Z0-9_]{1,80}) ms=([0-9]{1,9})",
            line,
        )
        if not match or not (label := labels.get(match[1])):
            continue
        result = match[3]
        if match[2] == "fetch":
            event = re.fullmatch(
                r"(?P<final>[45][0-9]{2})_(?P<reason>[a-z_]+)_static(?P<static>0|[1-5][0-9]{2})"
                r"_browser(?P<browser>0|[1-5][0-9]{2})_archive(?P<archive>[01])"
                r"(?:_(?P<cause>[a-zA-Z0-9_]+))?",
                result,
            )
            if event and event["reason"] in census.PROVIDER_ERROR_CODES:
                attempts.setdefault(label, []).append(event)
        elif result in _ARCHIVE_RESULTS or re.fullmatch(r"http_[1-5][0-9]{2}", result):
            traces.setdefault(label, []).append(
                {"stage": match[2], "result": result, "elapsed_ms": int(match[4])}
            )
    failures = {
        p["label"]: _fetch_failure(p, attempts.get(p["label"], []), p["label"] in traces)
        for p in fetch["probes"]
        if not p["valid"]
    }
    return traces, failures


def assess_leg(root: Path, leg: str, sha: str, queries: dict) -> dict:
    label = f"warp-{leg}"
    if leg == "on":
        status = (root / "warp-status.txt").read_text(encoding="utf-8").strip()
        if status == "WARP_DID_NOT_COME_UP":
            label = "warp-on-unavailable-fallback-direct"
        elif not re.fullmatch(r"warp=on verified after [1-9]\d* attempts", status):
            raise ValueError("缺少 WARP 出口验证结果")

    folder = root / "reports" / label
    if _read(folder / "checks.json") != {"sha": sha, "mcp": 200, "unauthenticated": 401}:
        raise ValueError("提交 SHA 或 MCP 认证检查不匹配")
    browser = (folder / "browser-availability.txt").read_text(encoding="utf-8")
    if "chromium_available: True" not in browser.splitlines() or not re.search(
        r"^browser_fetch: OK chars=[1-9]\d*\b", browser, re.MULTILINE
    ):
        raise ValueError("Chromium 未能抓取测试页面")
    levels = _read(folder / "doctor-live.json")
    if [r["level"] for r in levels] != ["direct", "impersonate", "proxy", "browser"]:
        raise ValueError("doctor 缺少出口级别")
    for level in levels:
        if not level["verdicts"] or any(
            v["outcome"] not in {"PASS", "WARN", "FAIL", "SKIP"} or v["program_error"]
            for v in level["verdicts"]
        ):
            raise ValueError(f"doctor 在 {level['level']} 级别缺少结果或发生程序错误")

    sources = _report(folder, "sources", queries)
    domains = _report(folder, "domains", queries)
    fetch = _report(folder, "fetch", queries)
    statuses = census.source_statuses(sources)
    if any(v["detail"] == "not_probed" for v in statuses):
        raise ValueError("存在已启用却未被体检覆盖的来源")
    counts = {v["label"]: v["valid_count"] for v in domains["verdicts"]}
    core = {domain: counts[domain] for domain in census.CORE_DOMAINS}
    archived = sum(p["valid"] and "wayback" in p["served_by"] for p in fetch["probes"])
    stages, failures = _fetch_evidence(folder, fetch)
    outcome = "PASS" if domains["overall"] == fetch["overall"] == "PASS" else "FAIL"
    if label != f"warp-{leg}":
        outcome = "UNVERIFIED"
    return {
        "label": label,
        "outcome": outcome,
        "core": core,
        "fetch": fetch["valid_count"],
        "wayback": archived,
        "archive_stages": stages,
        "fetch_failures": failures,
        "continuation": fetch["continuation"],
        "sources": dict(Counter(v["outcome"] for v in statuses)),
        "skipped_sources": {v["label"]: v["detail"] for v in statuses if v["outcome"] == "SKIP"},
        "failed_sources": [v["label"] for v in statuses if v["outcome"] == "FAIL"],
    }


def render(summary: dict) -> str:
    lines = [
        f"## 双出口体检 · {summary['outcome']}",
        "",
        f"提交 `{summary['sha']}`。六个核心领域各需达到 9/10，抓取需达到 24/30 并通过长文续读。",
        "",
        "| 出口 | 结果 | 网页 | 新闻 | 论文 | 代码 | 社区 | 百科 | 抓取 | 其中快照 | 单源通过 / 警告 / 失败 |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    notes = []
    for leg, data in summary["legs"].items():
        if data["outcome"] == "ERROR":
            notes.append(f"- WARP {leg} 验证失败。{data['error']}")
            continue
        label = data["label"]
        scores = " | ".join(f"{n}/10" for n in data["core"].values())
        sources = " / ".join(str(data["sources"].get(k, 0)) for k in ("PASS", "WARN", "FAIL"))
        lines.append(
            f"| {label} | {data['outcome']} | {scores} | {data['fetch']}/30 | "
            f"{data['wayback']} | {sources} |"
        )
        if data["outcome"] == "UNVERIFIED":
            notes.append("- WARP 未连通，已回退直连。此行数据仅供参考。")
        if data.get("skipped_sources"):
            skipped = ", ".join(f"{k} ({v})" for k, v in data["skipped_sources"].items())
            notes.append(f"- {label} 未启用或缺配置的来源单列为 SKIP。{skipped}。")
        if data["failed_sources"]:
            notes.append(f"- {label} 单源失败包括 {', '.join(data['failed_sources'])}。")
        if data.get("fetch_failures"):
            notes += [
                "",
                f"<details><summary>{label} 抓取失败诊断</summary>",
                "",
                "| 样本 | 服务 HTTP | 终态 | 失败环节 | 静态 HTTP | 浏览器 HTTP | 存档 |",
                "|---|---|---|---|---|---|---|",
            ]
            for sample, failure in data["fetch_failures"].items():
                notes.append(
                    f"| `{sample}` | {failure['final_http']} | {failure['reason']} | "
                    f"{failure.get('cause', 'unknown')} | "
                    f"{failure['static_http']} | {failure['browser_http']} | {failure['archive']} |"
                )
            notes += ["", "</details>", ""]
        if data.get("archive_stages"):
            notes += ["", f"<details><summary>{label} 存档查询与读取记录</summary>", ""]
            for sample, events in data["archive_stages"].items():
                steps = " → ".join(
                    f"{e['stage']} {e['result']} ({e['elapsed_ms']} ms)" for e in events
                )
                notes.append(f"- `{sample}` {steps}")
            notes += ["", "</details>", ""]
        if data["continuation"].startswith("FAIL"):
            notes.append(f"- {label} 长文续读失败。")
    return "\n".join([*lines, "", *notes, ""])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reports", type=Path)
    parser.add_argument("--sha", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--summary-file", type=Path)
    parser.add_argument(
        "--require-pass",
        action="store_true",
        help="正式发布要求两组出口均验证通过，失败或未验证均阻断",
    )
    args = parser.parse_args(argv)
    queries = _read(census.DEFAULT_QUERIES_PATH)
    legs = {}
    for leg in ("on", "off"):
        try:
            folder = args.reports / f"census-reports-{leg}"
            legs[leg] = assess_leg(folder, leg, args.sha, queries)
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            legs[leg] = {"outcome": "ERROR", "error": str(exc)}
    outcomes = {leg["outcome"] for leg in legs.values()}
    outcome = next(k for k in ("ERROR", "FAIL", "UNVERIFIED", "PASS") if k in outcomes)
    summary = {"sha": args.sha, "outcome": outcome, "legs": legs}
    markdown = render(summary)
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (args.output / "summary.md").write_text(markdown, encoding="utf-8")
    if args.summary_file:
        with args.summary_file.open("a", encoding="utf-8") as stream:
            stream.write(markdown)
    print(markdown)
    if outcome in {"FAIL", "UNVERIFIED"}:
        severity = "error" if args.require_pass else "warning"
        print(f"::{severity}::双出口体检 {outcome}，请查看分项结果")
    return int(outcome == "ERROR" or (args.require_pass and outcome != "PASS"))


if __name__ == "__main__":
    sys.exit(main())
