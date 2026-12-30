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


def test_fetch_failures_separate_final_http_from_stage_evidence(tmp_path):
    from hashlib import sha256

    folder = _leg(tmp_path, "on", pages=23)
    _leg(tmp_path, "off", pages=24)
    path = folder / "fetch.json"
    report = json.loads(path.read_text())
    misses = report["probes"][23:]
    for p, status in zip(misses, (403, 403, 502, 504, 403, 502, 403), strict=True):
        p["http_status"] = status
    _write(path, report)

    def stage(i, name, result):
        key = sha256(misses[i]["query"].encode()).hexdigest()[:12]
        return f"archive_fetch key={key} stage={name} result={result} ms=42\n"

    (folder / "archive-stages.txt").write_text(
        stage(0, "fetch", "403_policy_blocked_static401_browser0_archive0")
        + stage(1, "fetch", "403_policy_blocked_static404_browser403_archive0")
        + stage(2, "snapshot", "SourceUnavailableError")
        + stage(3, "fetch", "429_rate_limited_static429_browser0_archive0")
        + stage(3, "snapshot", "cancelled")
        + stage(3, "fetch", "504_deadline_exceeded_static0_browser0_archive1")
        + stage(4, "fetch", "403_policy_blocked_static0_browser0_archive0")
        + stage(5, "availability", "http_403")
        + stage(6, "fetch", "403_secretCanary_static403_browser0_archive0")
        + stage(6, "snapshot", "secretCanary")
        + stage(6, "fetch", "403_policy_blocked_static403_browser0_archive0?unsafe=1")
    )
    summary = _run(tmp_path, 0)
    on, off = (summary["legs"][k] for k in ("on", "off"))
    assert (on["fetch"], on["outcome"], off["fetch"], off["outcome"]) == (23, "FAIL", 24, "PASS")
    rows = on["fetch_failures"]
    assert list(rows) == [p["label"] for p in misses]
    static, browser, upstream, timeout, policy, archive, missing = rows.values()
    assert static == {
        "final_http": 403,
        "reason": "policy_blocked",
        "cause": "unknown",
        "static_http": 401,
        "browser_http": "unknown",
        "archive": "not_started",
    }
    assert (browser["static_http"], browser["browser_http"]) == (404, 403)
    assert upstream["reason"] == "bad_gateway" and upstream["archive"] == "started"
    assert timeout["final_http"] == 504 and timeout["reason"] == "deadline_exceeded"
    assert timeout["static_http"] == "unknown" and timeout["archive"] == "started"
    assert policy["static_http"] == policy["browser_http"] == "unknown"
    assert archive["static_http"] == "unknown" and archive["archive"] == "started"
    assert missing["reason"] == "forbidden" and missing["archive"] == "unknown"
    assert all(row["archive"] == "unknown" for row in off["fetch_failures"].values())
    text = (tmp_path / "out/summary.md").read_text()
    assert "policy_blocked" in text and "not_started" in text and "unknown" in text
    for hidden in ("secretCanary", "unsafe", *(p["query"] for p in report["probes"])):
        assert hidden not in text and hidden not in json.dumps(summary)


def test_ambiguous_attempts_and_probe_timeout_never_invent_an_origin(tmp_path):
    from hashlib import sha256

    probe = {"label": "js[0]", "valid": False, "query": "synthetic", "http_status": 429}
    key = sha256(probe["query"].encode()).hexdigest()[:12]
    (tmp_path / "archive-stages.txt").write_text(
        f"archive_fetch key={key} stage=fetch result=429_rate_limited_static429_browser0_archive0 ms=1\n"
        f"archive_fetch key={key} stage=fetch result=429_rate_limited_static404_browser0_archive1 ms=9\n"
    )
    _, failures = census_summary._fetch_evidence(tmp_path, {"probes": [probe]})
    row = failures["js[0]"]
    assert row["static_http"] == row["browser_http"] == "unknown"
    assert row["archive"] == "started"
    probe.update(http_status=None, error="request timed out")
    _, failures = census_summary._fetch_evidence(tmp_path, {"probes": [probe]})
    row = failures["js[0]"]
    assert row["final_http"] == row["static_http"] == "unknown"
    assert row["reason"] == "client_timeout"
    assert row["cause"] == "unknown"
    probe.update(http_status=200, error="verification or error page", result_count=550)
    _, failures = census_summary._fetch_evidence(tmp_path, {"probes": [probe]})
    assert failures["js[0]"]["cause"] == "unknown"


@pytest.mark.parametrize(
    "attempts,expected",
    [
        (["denied"], (403, 401, "unknown", "not_started")),
        (["archive", "service"], (429, "unknown", "unknown", "started")),
        (["static", "service"], (429, "unknown", "unknown", "unknown")),
        (["service", "archive"], (429, "unknown", "unknown", "started")),
        (["archive", "static"], (429, "unknown", "unknown", "started")),
        (["archive", "denied"], (403, 401, "unknown", "started")),
    ],
)
def test_fetch_retry_attributes_only_proven_final_stages(tmp_path, monkeypatch, attempts, expected):
    from dataclasses import asdict
    from hashlib import sha256
    from io import BytesIO
    from urllib.error import HTTPError

    url = "https://sample.invalid/document"
    key = sha256(url.encode()).hexdigest()[:12]
    log = []
    calls = []
    waits = []

    def respond(request, timeout):
        kind = attempts[len(calls)]
        calls.append(kind)
        # 服务入口限流不会进入抓取处理器，因此没有这一次的阶段记录。
        if kind != "service":
            event = {
                "denied": "403_policy_blocked_static401_browser0_archive0",
                "archive": "429_rate_limited_static404_browser404_archive1",
                "static": "429_rate_limited_static429_browser0_archive0",
            }[kind]
            log.append(f"archive_fetch key={key} stage=fetch result={event} ms=5")
        code = 403 if kind == "denied" else 429
        raise HTTPError(request.full_url, code, "", {"Retry-After": "1"}, BytesIO(b"{}"))

    monkeypatch.setattr(census.urllib.request, "urlopen", respond)
    monkeypatch.setattr(census.time, "sleep", waits.append)
    client = census.Client(
        "http://testserver", edge_token=None, app_token=None, timeout=90, min_interval=0
    )
    probe = census.run_fetch_probe(client, url=url, provider=None, min_chars=500)
    probe.label = "js[0]"
    assert calls == attempts and waits == [1] * (len(attempts) - 1)
    (tmp_path / "archive-stages.txt").write_text("\n".join(log), encoding="utf-8")
    _, failures = census_summary._fetch_evidence(tmp_path, {"probes": [asdict(probe)]})
    row = failures[probe.label]
    assert (row["final_http"], row["static_http"], row["browser_http"], row["archive"]) == expected
    assert row["reason"] == ("policy_blocked" if expected[0] == 403 else "rate_limited")


def test_rejection_requires_an_unambiguous_matching_terminal_event(tmp_path):
    from hashlib import sha256

    folder = _leg(tmp_path, "on", pages=18)
    _leg(tmp_path, "off", pages=24)
    path = folder / "fetch.json"
    data = json.loads(path.read_text())
    invalid = "502_invalid_upstream_response_static429_browser0_archive1"
    limited = "429_rate_limited_static429_browser0_archive1"
    projection = f"{invalid}_projection"
    notice = f"{invalid}_interstitial"
    cases = [
        (502, [invalid], "unknown"),
        (502, [projection], "archive_projection"),
        (502, [limited, notice], "archive_interstitial"),
        (502, [f"{invalid}_empty"], "archive_empty"),
        (502, ["502_provider_unavailable_static0_browser0_archive1_response"], "archive_response"),
        (502, [notice, projection], "unknown"),
        (502, [notice, invalid], "unknown"),
        (502, [f"{invalid}_secretCanary"], "unknown"),
        (502, [projection.replace("archive1", "archive0")], "unknown"),
        (502, [notice.replace("invalid_upstream_response", "provider_unavailable")], "unknown"),
        (429, [limited, notice], "unknown"),
        (502, [], "unknown"),
    ]
    lines = []
    for probe, (status, events, _) in zip(data["probes"][18:], cases, strict=True):
        probe["http_status"] = status
        key = sha256(probe["query"].encode()).hexdigest()[:12]
        lines.append(f"archive_fetch key={key} stage=extract result=content ms=3")
        lines.extend(f"archive_fetch key={key} stage=fetch result={event} ms=5" for event in events)
    _write(path, data)
    (folder / "archive-stages.txt").write_text("\n".join(lines), encoding="utf-8")
    result = _run(tmp_path, 0)
    leg = result["legs"]["on"]
    assert (leg["outcome"], leg["fetch"], leg["wayback"]) == ("FAIL", 18, 1)
    assert [row["cause"] for row in leg["fetch_failures"].values()] == [c[2] for c in cases]
    markdown = (tmp_path / "step.md").read_text()
    assert "archive_projection" in markdown and "archive_interstitial" in markdown
    assert "secretCanary" not in markdown + json.dumps(result)


@pytest.mark.parametrize(
    "payload,expected",
    [
        (None, "invalid_payload"),
        ({"content": 1000}, "invalid_payload"),
        ({"content": "x" * 499}, "below_min_chars"),
        ({"content": " " * 5 + "x" * 499}, "below_min_chars"),
        ({"content": "x" * 500, "title": "Just a moment..."}, "verification_marker"),
        ({"content": "Article about CAPTCHA. " * 40}, "verification_marker"),
        ({"content": "x" * 500}, ""),
        ({"content": "x" * 4000 + "captcha"}, ""),
    ],
)
def test_200_reports_only_the_failed_probe_check(tmp_path, payload, expected):
    from dataclasses import asdict
    from unittest.mock import Mock

    client = Mock()
    client.json_request.return_value = 200, payload
    probe = census.run_fetch_probe(client, url="synthetic", provider=None, min_chars=500)
    assert probe.valid is (not expected)
    assert probe.valid == census.fetch_content_success(payload, min_chars=500)
    _, failures = census_summary._fetch_evidence(tmp_path, {"probes": [asdict(probe)]})
    if expected:
        assert failures[""]["cause"] == expected
        assert failures[""]["reason"] == "invalid_content"
    else:
        assert failures == {}
