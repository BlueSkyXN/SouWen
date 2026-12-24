"""离线验证按需导入、分出口对比及状态表生成，不访问 Actions 或来源。"""

from __future__ import annotations

import json
from copy import deepcopy

import pytest

from scripts import census
from scripts.ci import census_summary
from tools import gen_sources_doc
from tools import source_history as history

SHA = "a" * 40
PLAN = [{"target": "site", "query": f"sample {i}"} for i in range(3)]
SUMMARY = f"""## 双出口体检 · FAIL
提交 `{SHA}`。六个核心领域各需达到 9/10，抓取需达到 24/30 并通过长文续读。
| warp-on | FAIL | 7/10 | 1 / 0 / 0 |
| warp-off | PASS | 9/10 | 0 / 0 / 1 |
- warp-on 未启用或缺配置的来源单列为 SKIP。closed (disabled)。
- warp-off 未启用或缺配置的来源单列为 SKIP。closed (disabled)。
- warp-off 单源失败包括 site。
"""


def _log(leg):
    ok = leg == "on"
    lines = [f"image revision label: {SHA}"]
    if ok:
        lines.append("warp=on verified after 1 attempts")
    for sample in PLAN:
        marker = "[ok ]" if ok else "[MISS]"
        detail = "5 results" if ok else "arbitrary upstream text"
        lines.append(f"{marker} site :: {sample['query']} :: {detail} | sources=- egress=-")
    lines.append(
        f"census sources [warp-{leg}]: overall={'PASS' if ok else 'FAIL'} valid={3 if ok else 0}/3"
    )
    lines.append("[MISS] paper :: later domain :: provider_timeout | sources=- egress=-")
    return "\n".join(lines)


def _record(rid=20, *, attempt=1):
    return {
        "run_id": rid,
        "attempt": attempt,
        "created_at": "2026-01-01T12:00:00Z",
        "sha": SHA,
        "samples": {"site": "1" * 64},
        **{leg: history._leg(_log(leg), SUMMARY, f"warp-{leg}", SHA, PLAN) for leg in history.LEGS},
    }


def test_import_from_finished_release_jobs_and_offline_replay(tmp_path, monkeypatch):
    queries = {
        "domains": {"paper": [x["query"] for x in PLAN]},
        "sources": {"site": {"kind": "search", "domain": "paper"}},
    }
    jobs = [
        {"name": "census / " + name, "databaseId": i, "status": "completed"}
        for i, name in enumerate([history.JOB, "census (on)", "census (off)"])
    ]
    logs = [SUMMARY, _log("on"), _log("off")]

    def fake(*args):
        if args[:3] == ("gh", "run", "list"):
            return '[{"databaseId": 20}]'
        if args[:3] == ("gh", "run", "view"):
            return json.dumps(
                {
                    "databaseId": 20,
                    "attempt": 1,
                    "headSha": SHA,
                    "createdAt": "2026-01-01T12:00:00Z",
                    "status": "completed",
                    "jobs": jobs,
                }
            )
        assert args[:2] == ("gh", "api")
        if args[2].endswith("queries.json?ref=" + SHA):
            return json.dumps(queries)
        assert args[2].endswith("/logs")
        log = logs[int(args[2].split("/")[-2])]
        return "\n".join("2026-01-01T12:00:00.0000000Z " + line for line in log.splitlines())

    monkeypatch.setattr(history, "_command", fake)
    base = ["--directory", str(tmp_path)]
    assert history.main([*base, "--latest", "--run-id", "20"]) == 0
    file = tmp_path / "run-20-1.json"
    report = (tmp_path / "history.md").read_text()
    assert "3/3 (100.0%)" in report and "0/3 (0.0%)" in report and "跳过" in report
    assert "arbitrary upstream text" not in file.read_text() and "sample 0" not in file.read_text()
    monkeypatch.setattr(
        history, "_command", lambda *_: pytest.fail("offline replay made a request")
    )
    assert history.main(base) == 0
    assert (tmp_path / "history.md").read_text() == report


@pytest.mark.parametrize(
    "old, new",
    [
        (SHA, "b" * 40),
        ("verified", "unverified"),
        ("warp-on]", "warp-off]"),
        ("sample 2", "sample 1"),
        ("valid=3/3", "valid=1/3"),
        ("[ok ] site :: sample 1", ""),
    ],
)
def test_rejects_unverified_or_incomplete_legs(old, new):
    with pytest.raises(ValueError):
        history._leg(_log("on").replace(old, new), SUMMARY, "warp-on", SHA, PLAN)


def test_summary_counts_and_failed_ids_must_agree():
    for summary in [
        SUMMARY.replace("0 / 0 / 1", "1 / 0 / 0"),
        SUMMARY.replace("包括 site", "包括 other"),
    ]:
        with pytest.raises(ValueError):
            history._leg(_log("off"), summary, "warp-off", SHA, PLAN)


def test_history_accepts_the_actual_census_and_summary_format(tmp_path, monkeypatch, capsys):
    # 让输出格式变更在普通回归里暴露，整个调用过程使用离线响应。
    queries = tmp_path / "queries.json"
    query = "alpha :: beta"
    queries.write_text(
        json.dumps(
            {
                "domains": {"paper": [query, "two", "three"]},
                "sources": {"site": {"kind": "search", "domain": "paper"}},
            }
        )
    )
    monkeypatch.setattr(census, "source_availability", lambda _: {"site": "available"})
    monkeypatch.setattr(
        census,
        "run_search_probe",
        lambda _, **kw: census.ProbeOutcome("", kw["query"], False, error="rate_limited"),
    )
    assert (
        census.main(
            [
                "--base-url",
                "https://example.org",
                "--mode",
                "sources",
                "--queries",
                str(queries),
                "--label",
                "warp-off",
            ]
        )
        == 0
    )
    log = f"image revision label: {SHA}\n" + capsys.readouterr().err
    leg = {
        "label": "warp-off",
        "outcome": "PASS",
        "core": {k: 10 for k in census.CORE_DOMAINS},
        "fetch": 25,
        "wayback": 0,
        "sources": {"FAIL": 1},
        "skipped_sources": {},
        "failed_sources": ["site"],
        "archive_stages": {},
        "continuation": "PASS",
    }
    text = census_summary.render({"sha": SHA, "outcome": "PASS", "legs": {"off": leg}})
    rows = history._leg(
        log,
        text,
        "warp-off",
        SHA,
        census.select_queries(json.loads(queries.read_text()), "sources", None),
    )
    assert rows["verdicts"][0]["detail"] == "rate_limited"


def test_streak_uses_distinct_runs_and_same_exit_and_samples_only():
    old, current, retry = _record(10), _record(), _record(attempt=2)
    text = history.render([retry, old, current])
    assert "| `site` | 3/3 (持平) | 0 | 0/3 (持平) | 2 |" in text
    assert "runs/20) / 2" in text and text.count("runs/20)") == 1
    old["samples"]["site"] = "2" * 64
    assert "| `site` | 3/3 | 0 | 0/3 | 1 |" in history.render([current, old])
    fail = current["off"]["verdicts"][-1]
    skip = current["off"]["verdicts"][0]
    assert history._trend([fail, skip, fail]) == ("0/3", 1, "FAIL")
    assert history._trend([fail, None, fail]) == ("0/3", 1, "FAIL")
    assert history._trend([fail, current["on"]["verdicts"][-1]]) == ("0/3 (-100.0)", 1, "FAIL")


def test_a_bad_refresh_preserves_published_local_results(tmp_path, monkeypatch):
    base = ["--directory", str(tmp_path), "--run-id", "20"]
    monkeypatch.setattr(history, "collect", lambda _: _record())
    assert history.main(base) == 0
    before = {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    bad = _record(30)
    bad["off"]["verdicts"][-1]["valid_count"] = 2
    monkeypatch.setattr(history, "collect", lambda _: bad)
    assert history.main(base) == 1
    assert before == {p.name: p.read_bytes() for p in tmp_path.iterdir()}


def test_sources_doc_uses_both_exits_and_rejects_mismatched_catalog(tmp_path, monkeypatch):
    snapshot = _record()
    snapshot["off"]["verdicts"][-1]["detail"] = "rate_limited; private upstream response"
    file = tmp_path / "input.json"
    target = tmp_path / "sources.md"
    file.write_text(json.dumps(snapshot))
    args = ["--snapshot", str(file), "--write", str(target)]
    with pytest.raises(SystemExit):
        gen_sources_doc.main(args)
    assert not target.exists()
    monkeypatch.setattr(gen_sources_doc, "declared_sources", lambda: {"site": (), "closed": ()})
    assert gen_sources_doc.main(args) == 0
    body = target.read_text()
    assert "| `site` | PASS | 3/3 | 0/3 |" in body
    assert "| `closed` | SKIP | 已禁用 | 已禁用 |" in body
    assert "关：`rate_limited`" in body and "private upstream response" not in body
    assert SHA in body and "actions/runs/20" in body
    with pytest.raises(SystemExit):
        gen_sources_doc.main([*args, "--run-id", "30"])
    bad = deepcopy(snapshot)
    bad["off"] = bad["on"]
    with pytest.raises(ValueError):
        history.validate(bad)
