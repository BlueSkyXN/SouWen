"""双出口汇总读取真实体检格式，测试使用固定输入和本地合成结果。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts import census
from scripts.ci import census_summary

SHA = "a" * 40
QUERIES = json.loads(census.DEFAULT_QUERIES_PATH.read_text(encoding="utf-8"))


def _write(path, data):
    path.write_text(json.dumps(data), encoding="utf-8")


def _leg(root, leg, *, fallback=False, code=9, pages=24, continuation=True):
    parent = root / f"census-reports-{leg}"
    label = "warp-on-unavailable-fallback-direct" if fallback else f"warp-{leg}"
    folder = parent / "reports" / label
    folder.mkdir(parents=True)
    if leg == "on":
        status = "WARP_DID_NOT_COME_UP" if fallback else "warp=on verified after 1 attempts"
        (parent / "warp-status.txt").write_text(status, encoding="utf-8")
    _write(folder / "checks.json", {"sha": SHA, "mcp": 200, "unauthenticated": 401})
    (folder / "browser-availability.txt").write_text(
        "chromium_available: True\nbrowser_fetch: OK chars=917\n", encoding="utf-8"
    )
    _write(
        folder / "doctor-live.json",
        [
            {"level": level, "verdicts": [{"outcome": "FAIL", "program_error": None}]}
            for level in ("direct", "impersonate", "proxy", "browser")
        ],
    )
    for mode in ("sources", "domains", "fetch"):
        probes = []
        for i, entry in enumerate(census.select_queries(QUERIES, mode, None)):
            target = entry["target"]
            if mode == "fetch":
                valid = i < pages
            elif mode == "domains":
                valid = target in census.CORE_DOMAINS and (target != "code" or i % 10 < code)
            else:
                valid = i >= 3
            probes.append(
                census.ProbeOutcome(
                    label=target,
                    query=entry["query"],
                    valid=valid,
                    http_status=200 if valid else 502,
                    result_count=(40_001 if entry["kind"] == "fetch" else 3) if valid else 0,
                    served_by=["wayback"] if mode == "fetch" and i in (0, 29) else [],
                )
            )
        report = census.build_report(mode=mode, label=label, base_url="", outcomes=probes)
        if mode == "fetch":
            report["continuation"] = (
                "PASS static[0] chars=40001 pages=3"
                if continuation
                else "FAIL incomplete reference"
            )
            if not continuation:
                report["overall"] = "FAIL"
        _write(folder / f"{mode}.json", report)
    return folder


def _run(tmp_path, exit_code):
    output = tmp_path / "out"
    summary_file = tmp_path / "step.md"
    args = [
        str(tmp_path),
        "--sha",
        SHA,
        "--output",
        str(output),
        "--summary-file",
        str(summary_file),
    ]
    assert census_summary.main(args) == exit_code
    assert summary_file.read_bytes() == (output / "summary.md").read_bytes()
    return json.loads((output / "summary.json").read_text(encoding="utf-8"))


def test_both_legs_at_threshold_with_individual_failures(tmp_path):
    _leg(tmp_path, "on")
    _leg(tmp_path, "off", code=10, pages=30)
    result = _run(tmp_path, 0)
    assert result["outcome"] == "PASS"
    on = result["legs"]["on"]
    assert on["core"]["code"] == 9
    assert on["sources"]["FAIL"] == 1
    assert on["fetch"] == 24
    assert on["wayback"] == 1
    assert result["legs"]["off"]["wayback"] == 2


@pytest.mark.parametrize("miss", [{"code": 8}, {"pages": 23}, {"continuation": False}])
def test_network_misses_report_failure_without_losing_evidence(tmp_path, miss, capsys):
    _leg(tmp_path, "on", **miss)
    _leg(tmp_path, "off")
    result = _run(tmp_path, 0)
    assert result["outcome"] == result["legs"]["on"]["outcome"] == "FAIL"
    assert result["legs"]["off"]["outcome"] == "PASS"
    assert "::warning::" in capsys.readouterr().out


def test_direct_fallback_never_counts_as_warp(tmp_path):
    _leg(tmp_path, "on", fallback=True)
    _leg(tmp_path, "off")
    result = _run(tmp_path, 0)
    assert result["outcome"] == result["legs"]["on"]["outcome"] == "UNVERIFIED"


@pytest.mark.parametrize(
    ("name", "mutate"),
    [
        ("checks", lambda d: d.update(sha="b" * 40)),
        ("checks", lambda d: d.update(unauthenticated=200)),
        ("domains", lambda d: d["probes"].reverse()),
        ("domains", lambda d: d.update(schema_version=2)),
        ("domains", lambda d: d.update(valid_count=90)),
        ("fetch", lambda d: d["probes"].pop()),
        ("fetch", lambda d: d["probes"][0].update(result_count=499)),
        ("fetch", lambda d: d.update(continuation="PASS")),
        ("sources", lambda d: d.update(label="warp-off")),
        ("doctor-live", lambda d: d.pop()),
        ("doctor-live", lambda d: d[0]["verdicts"][0].update(program_error="bug")),
    ],
)
def test_corrupt_or_incomplete_reports_fail_the_job(tmp_path, name, mutate):
    folder = _leg(tmp_path, "on")
    _leg(tmp_path, "off")
    path = folder / f"{name}.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    mutate(data)
    _write(path, data)
    result = _run(tmp_path, 1)
    assert result["outcome"] == result["legs"]["on"]["outcome"] == "ERROR"
    assert result["legs"]["off"]["outcome"] == "PASS"


def test_missing_exit_and_failed_browser_both_surface(tmp_path):
    folder = _leg(tmp_path, "off")
    (folder / "browser-availability.txt").write_text("browser_fetch: FAILED", encoding="utf-8")
    result = _run(tmp_path, 1)
    assert result["legs"]["on"]["outcome"] == "ERROR"
    assert "Chromium" in result["legs"]["off"]["error"]


@pytest.mark.parametrize(
    ("defect", "expected"),
    [
        ({}, "PASS"),
        ({"code": 8}, "FAIL"),
        ({"pages": 23}, "FAIL"),
        ({"continuation": False}, "FAIL"),
        ({"fallback": True}, "UNVERIFIED"),
    ],
)
def test_release_gate_keeps_reports_and_only_accepts_verified_pass(tmp_path, defect, expected):
    _leg(tmp_path, "off")
    _leg(tmp_path, "on", **defect)
    out = tmp_path / "strict"
    code = census_summary.main(
        [str(tmp_path), "--output", str(out), "--sha", SHA, "--require-pass"]
    )
    assert code == int(expected != "PASS")
    assert json.loads((out / "summary.json").read_text())["outcome"] == expected
    assert expected in (out / "summary.md").read_text()


def test_release_requires_verified_census_for_the_tag():
    import yaml

    workflows = Path(__file__).resolve().parents[1] / ".github/workflows"
    release = yaml.safe_load((workflows / "release.yml").read_text())["jobs"]
    assert {"ci", "package", "census"} <= set(release["publish"]["needs"])
    assert release["census"]["uses"] == "./.github/workflows/census.yml"
    assert release["census"]["with"]["require_pass"] is True
    workflow = yaml.safe_load((workflows / "census.yml").read_text())
    config = workflow.get("on") or workflow[True]
    assert config["workflow_call"]["inputs"]["require_pass"]["required"]
    steps = workflow["jobs"]["summary"]["steps"]
    gate = next(s for s in steps if "scripts.ci.census_summary" in s.get("run", ""))
    assert "inputs.require_pass" in gate["env"]["STRICT"] and "--require-pass" in gate["run"]
    assert any(
        s.get("if") == "always()" and s.get("with", {}).get("name") == "census-summary"
        for s in steps
    )


def test_disabled_and_unconfigured_sources_are_not_counted_as_network_failures(tmp_path):
    for leg in ("on", "off"):
        folder = _leg(tmp_path, leg)
        file = folder / "sources.json"
        data = json.loads(file.read_text())
        failed = next(v["label"] for v in data["verdicts"] if v["outcome"] == "FAIL")
        availability = {r["label"]: "available" for r in data["verdicts"]}
        availability[failed] = "missing_configuration"
        availability["extra"] = "disabled"
        data["availability"] = availability
        _write(file, data)
    result = _run(tmp_path, 0)
    leg = result["legs"]["on"]
    assert leg["sources"]["SKIP"] == 2 and not leg["failed_sources"]
    assert leg["skipped_sources"] == {failed: "missing_configuration", "extra": "disabled"}


def test_archive_records_match_only_known_samples_and_never_change_the_score(tmp_path):
    from hashlib import sha256

    on = _leg(tmp_path, "on", pages=23)
    _leg(tmp_path, "off", pages=24)
    document = json.loads((on / "fetch.json").read_text())
    sample = document["probes"][0]
    key = sha256(sample["query"].encode()).hexdigest()[:12]
    (on / "archive-stages.txt").write_text(
        f"archive_fetch key={key} stage=retry result=http_503 ms=1300\n"
        f"archive_fetch key={key} stage=extract result=content ms=4600\n"
        "archive_fetch key=000000000000 stage=index result=ignored ms=7\n"
        f"archive_fetch key={key} stage=snapshot result=unsafe-detail?value ms=19\n",
        encoding="utf-8",
    )
    report = _run(tmp_path, 0)
    assert report["outcome"] == "FAIL"
    assert report["legs"]["off"]["archive_stages"] == {}
    assert report["legs"]["on"]["archive_stages"] == {
        sample["label"]: [
            {"stage": "retry", "result": "http_503", "elapsed_ms": 1300},
            {"stage": "extract", "result": "content", "elapsed_ms": 4600},
        ]
    }
    md = (tmp_path / "step.md").read_text(encoding="utf-8")
    assert "retry http_503 (1300 ms)" in md and "ignored" not in md and "unsafe-detail" not in md
