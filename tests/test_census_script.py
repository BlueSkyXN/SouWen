"""Deterministic tests for the census judgment logic and frozen input file."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts import census


def _search_payload(items: list[dict]) -> dict:
    return {
        "results": items,
        "sources": ["openalex"],
        "partial": False,
    }


def _item(title: str = "A result", url: str = "https://example.com/a") -> dict:
    return {"title": title, "url": url}


class TestSearchJudgment:
    def test_three_valid_items_pass(self):
        payload = _search_payload([_item(), _item(), _item()])
        assert census.search_query_valid(payload, min_results=3)
        assert census.count_valid_search_items(payload) == (3, 3)

    def test_two_valid_items_fail_threshold(self):
        payload = _search_payload([_item(), _item()])
        assert not census.search_query_valid(payload, min_results=3)

    def test_blank_title_is_invalid(self):
        payload = _search_payload([_item(), _item(title="  "), _item()])
        assert census.count_valid_search_items(payload) == (2, 3)

    def test_non_http_url_is_invalid(self):
        payload = _search_payload([_item(), _item(url="ftp://example.com/a"), _item()])
        assert census.count_valid_search_items(payload) == (2, 3)

    def test_missing_url_is_invalid(self):
        item = _item()
        item.pop("url")
        payload = _search_payload([_item(), item, _item()])
        assert census.count_valid_search_items(payload) == (2, 3)

    def test_non_payload_shapes_return_zero(self):
        assert census.count_valid_search_items(None) == (0, 0)
        assert census.count_valid_search_items({"items": "nope"}) == (0, 0)


class TestFetchJudgment:
    def _fetch_payload(self, content: str, *, title: str = "Page") -> dict:
        return {
            "title": title,
            "url": "https://example.com/",
            "content": content,
            "total_chars": len(content),
            "start": 0,
            "next_start": None,
            "egress": "direct",
        }

    def test_long_content_passes(self):
        payload = self._fetch_payload("word " * 200)
        assert census.fetch_content_success(payload, min_chars=500)

    def test_short_content_fails(self):
        payload = self._fetch_payload("short")
        assert not census.fetch_content_success(payload, min_chars=500)

    def test_verification_page_fails(self):
        payload = self._fetch_payload("word " * 200, title="Just a moment...")
        assert not census.fetch_content_success(payload, min_chars=500)

    def test_captcha_body_fails(self):
        payload = self._fetch_payload("please complete the captcha to continue " * 30)
        assert not census.fetch_content_success(payload, min_chars=500)

    def test_marker_check_is_case_insensitive_and_bounded(self):
        payload = self._fetch_payload("word " * 200, title="ACCESS DENIED")
        assert not census.fetch_content_success(payload, min_chars=500)


class TestVerdictAggregation:
    def test_two_of_three_passes(self):
        verdict = census.verdict_from_counts("src", 2, 3, detail="")
        assert verdict.outcome == "PASS"

    def test_one_of_three_warns(self):
        verdict = census.verdict_from_counts("src", 1, 3, detail="")
        assert verdict.outcome == "WARN"

    def test_zero_fails(self):
        verdict = census.verdict_from_counts("src", 0, 3, detail="")
        assert verdict.outcome == "FAIL"

    def test_zero_probes_skips(self):
        verdict = census.verdict_from_counts("src", 0, 0, detail="")
        assert verdict.outcome == "SKIP"

    def test_aggregate_groups_by_label(self):
        outcomes = [
            census.ProbeOutcome(label="a", query="q1", valid=True),
            census.ProbeOutcome(label="a", query="q2", valid=False, error="x"),
            census.ProbeOutcome(label="a", query="q3", valid=True),
            census.ProbeOutcome(label="b", query="q1", valid=False, error="y"),
        ]
        verdicts = {item.label: item for item in census.aggregate(outcomes)}
        assert verdicts["a"].outcome == "PASS"
        assert verdicts["b"].outcome == "FAIL"
        assert "x" in verdicts["a"].detail

    def test_report_overall_and_sort_order(self):
        outcomes = [
            census.ProbeOutcome(label="fail-src", query="q", valid=False, error="boom"),
            census.ProbeOutcome(label="warn-src", query="q", valid=True),
            census.ProbeOutcome(label="warn-src", query="q2", valid=False),
            census.ProbeOutcome(label="warn-src", query="q3", valid=False),
        ]
        report = census.build_report(
            mode="sources", label="test", base_url="http://x/", outcomes=outcomes
        )
        assert report["overall"] == "FAIL"
        labels = [item["label"] for item in report["verdicts"]]
        assert labels[0] == "fail-src"
        by_label = {item["label"]: item for item in report["verdicts"]}
        assert by_label["warn-src"]["outcome"] == "WARN"


class TestPlanSelection:
    @pytest.fixture()
    def queries(self) -> dict:
        return json.loads(
            (Path(__file__).resolve().parents[1] / "scripts/census/queries.json").read_text(
                encoding="utf-8"
            )
        )

    def test_queries_file_shape(self, queries):
        assert queries["schema_version"] == 1
        assert (
            len(queries["census_domains"]) == 9
        )  # images removed (PRD §7: no zero-key, no free-key candidate)
        for domain, domain_queries in queries["domains"].items():
            assert len(domain_queries) == 10, domain
            assert len(set(domain_queries)) == 10, domain
        assert set(queries["domains"]) == set(queries["census_domains"])
        for category in ("static", "js", "anticrawl"):
            assert len(queries["fetch_urls"][category]) == 10
            assert len(set(queries["fetch_urls"][category])) == 10
        fetch_sources = {
            source for source, meta in queries["sources"].items() if meta["kind"] == "fetch"
        }
        assert set(queries["fetch_source_probes"]) == fetch_sources
        for source, meta in queries["sources"].items():
            if meta["kind"] == "search":
                assert meta["domain"] in queries["domains"], source

    def test_sources_mode_plan_covers_all_sources(self, queries):
        plan = census.select_queries(queries, "sources", None)
        targets = {entry["target"] for entry in plan}
        assert targets == set(queries["sources"])
        search_entries = [entry for entry in plan if entry["kind"] == "search"]
        assert len(search_entries) == 3 * sum(
            1 for meta in queries["sources"].values() if meta["kind"] == "search"
        )

    def test_protocol_probes_and_existing_paper_queries(self, queries):
        plan = census.select_queries(queries, "sources", ["ietf", "arxiv"])
        assert [row["query"] for row in plan if row["provider"] == "ietf"] == [
            "Ethernet",
            "congestion control",
            "IPv6",
        ]
        assert [row["query"] for row in plan if row["provider"] == "arxiv"] == queries["domains"][
            "paper"
        ][:3]

    def test_only_filter_limits_plan(self, queries):
        plan = census.select_queries(queries, "sources", ["arxiv", "wayback"])
        targets = {entry["target"] for entry in plan}
        assert targets == {"arxiv", "wayback"}

    def test_domains_mode_plan(self, queries):
        plan = census.select_queries(queries, "domains", None)
        assert len(plan) == 90  # 9 domains × 10 queries (images removed)
        assert all(entry["provider"] is None for entry in plan)

    def test_fetch_mode_plan(self, queries):
        plan = census.select_queries(queries, "fetch", None)
        assert len(plan) == 30
        assert {entry["category"] for entry in plan} == {"static", "js", "anticrawl"}


class TestRender:
    def test_markdown_report_has_no_credentials(self):
        outcomes = [
            census.ProbeOutcome(label="src", query="q", valid=True, result_count=5),
            census.ProbeOutcome(label="src", query="q2", valid=True),
            census.ProbeOutcome(label="src", query="q3", valid=True),
            census.ProbeOutcome(label="src2", query="q", valid=False, error="secret-token-leak"),
        ]
        report = census.build_report(
            mode="sources", label="warp-on", base_url="http://127.0.0.1:49265", outcomes=outcomes
        )
        markdown = census.render_markdown(report)
        assert "Bearer" not in markdown
        assert "warp-on" in markdown
        assert "| `src` | PASS |" in markdown


class TestRequestTimeoutIsAProbeFailure:
    """单请求超时必须记为该探针的 FAIL，不能让整轮体检崩溃。

    回归：socket 超时抛的是 TimeoutError，不包在 urllib 的 URLError 里，
    之前会直接冒泡终止 census 脚本（权威 run 43625095736 因此变红）。
    """

    def test_client_timeout_raises_census_error(self, monkeypatch):
        client = census.Client(
            "http://127.0.0.1:1", edge_token=None, app_token=None, timeout=0.01, min_interval=0
        )

        def boom(*_args, **_kwargs):
            raise TimeoutError("timed out")

        monkeypatch.setattr(census.urllib.request, "urlopen", boom)
        with pytest.raises(census.CensusError) as exc:
            client.json_request("/fetch", method="POST", payload={"url": "https://example.com"})
        assert "timed out" in str(exc.value)

    def test_fetch_probe_records_timeout_as_failure(self, monkeypatch):
        client = census.Client(
            "http://127.0.0.1:1", edge_token=None, app_token=None, timeout=0.01, min_interval=0
        )

        def boom(*_args, **_kwargs):
            raise TimeoutError("timed out")

        monkeypatch.setattr(census.urllib.request, "urlopen", boom)
        outcome = census.run_fetch_probe(
            client, url="https://example.com/slow", provider=None, min_chars=500
        )
        assert outcome.valid is False
        assert "timed out" in (outcome.error or "")


def test_fetch_mode_client_timeout_covers_browser_escalation():
    """fetch 模式的默认请求超时必须覆盖 builtin 阶梯 + Chromium 启动。"""

    assert census.DEFAULT_TIMEOUT_SECONDS >= 60.0


@pytest.mark.parametrize(
    ("valid", "expected"), [(2, "FAIL"), (6, "FAIL"), (9, "PASS"), (10, "PASS")]
)
def test_domain_and_source_have_distinct_thresholds(valid, expected):
    probes = [
        census.ProbeOutcome(name, str(i), i < valid)
        for name in ("web", "news", "paper", "code", "community", "wiki")
        for i in range(10)
    ]
    probes.append(census.ProbeOutcome("videos", "no-key", False))
    report = census.build_report(mode="domains", label="test", base_url="local", outcomes=probes)
    assert report["overall"] == expected
    assert next(v for v in report["verdicts"] if v["label"] == "web")["outcome"] == expected
    assert "9/10" in census.render_markdown(report)


@pytest.mark.parametrize(
    ("valid", "expected"), [(19, "FAIL"), (23, "FAIL"), (24, "PASS"), (30, "PASS")]
)
def test_each_fetch_and_whole_sample_use_separate_thresholds(valid, expected):
    probes = [census.ProbeOutcome(f"url-{i}", str(i), i < valid) for i in range(30)]
    report = census.build_report(mode="fetch", label="test", base_url="local", outcomes=probes)
    assert report["overall"] == expected
    assert sum(v["outcome"] == "PASS" for v in report["verdicts"]) == valid
    assert f"{valid}/30" in census.render_markdown(report)


@pytest.mark.parametrize("defect", [None, "gap", "content", "missing_end", "truncated"])
def test_census_compares_all_continuation_slices_without_counting_extra_samples(defect):
    text = "甲" * 20000 + "乙" * 20000 + "丙"

    class Client:
        def json_request(self, path, *, method, payload):
            start = payload["start"]
            end = min(start + payload["max_chars"], len(text))
            result = dict(
                content=text[start:end],
                start=start,
                total_chars=len(text),
                next_start=end if end < len(text) else None,
            )
            if start == 20000:
                if defect == "gap":
                    result["next_start"] += 1
                if defect == "content":
                    result["content"] = "甲" * 20000
                if defect == "truncated":
                    result["truncated"] = True
            if start == 40000 and defect == "missing_end":
                result.pop("next_start")
            return 200, result

    probes = [census.ProbeOutcome("static[0]", "https://example.org", True, result_count=len(text))]
    result = census.verify_continuation(Client(), probes)
    assert result.startswith("FAIL" if defect else "PASS")
    assert len(probes) == 1
    if not defect:
        assert "chars=40001 pages=3" in result


@pytest.mark.parametrize("status", [200, 502])
def test_search_probe_records_partial_and_complete_failures_without_raw_errors(status):
    class Client:
        def json_request(self, path, *, method, payload):
            assert path == "/search" and payload["diagnostics"] is True
            return status, {
                "results": [],
                "sources": [],
                "partial": True,
                "error": "provider_unavailable",
                "provider_outcomes": {
                    "github": "rate_limited",
                    "stackoverflow": 0,
                    "invalid": "raw_error_text",
                    "slow": "provider_timeout",
                    "x": True,
                },
            }

    probe = census.run_search_probe(
        Client(), query="example", domain="code", provider=None, page_limit=5, min_results=3
    )
    assert not probe.valid
    assert probe.provider_outcomes == {
        "github": "rate_limited",
        "stackoverflow": 0,
        "slow": "provider_timeout",
    }
    report = census.build_report(mode="domains", label="direct", base_url="", outcomes=[probe])
    text = census.render_markdown(report)
    assert (
        "github=rate_limited" in text and "stackoverflow=0" in text and "raw_error_text" not in text
    )


def test_configuration_status_stays_separate_from_frozen_probe_results():
    from unittest.mock import Mock

    client = Mock()
    client.json_request.return_value = (
        200,
        {
            "sources": [
                {
                    "id": "selfhost",
                    "availability": "unavailable",
                    "reason": "missing_configuration",
                },
                {"id": "site", "availability": "available", "reason": "available"},
                {"id": "other", "availability": "unavailable", "reason": "disabled"},
            ]
        },
    )
    outcomes = [
        census.ProbeOutcome(label=k, query=str(i), valid=False, http_status=502)
        for k in ("site", "selfhost")
        for i in range(3)
    ]
    report = census.build_report(mode="sources", label="direct", base_url="", outcomes=outcomes)
    report["availability"] = census.source_availability(client)
    assert {v["label"]: v["outcome"] for v in census.source_statuses(report)} == {
        "site": "FAIL",
        "selfhost": "SKIP",
        "other": "SKIP",
    }
    assert len(report["probes"]) == 6 and len(report["verdicts"]) == 2
    assert all(v["outcome"] == "FAIL" for v in report["verdicts"])
    with pytest.raises(ValueError, match="目录"):
        census.source_statuses({**report, "availability": {"site": "available"}})
    client.json_request.return_value = (401, {"detail": "unauthorized"})
    with pytest.raises(census.CensusError):
        census.source_availability(client)


def test_standalone_diagnostic_codes_match_the_runtime():
    from souwen.platform.provider_spi import ProviderErrorCode

    assert census.PROVIDER_ERROR_CODES == {item.value for item in ProviderErrorCode} | {
        "provider_timeout"
    }
