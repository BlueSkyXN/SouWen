"""本地 CLI 的命令、运行时边界和机器可读结果，不执行网络请求。"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from souwen import __version__, cli
from souwen.agent import AgentRuntime
from souwen.modules.fetch.application.reader import FetchPage
from souwen.platform.provider_manager import ProviderManager
from souwen.platform.provider_spi import (
    PageInfo,
    ProviderError,
    ProviderErrorCode,
    Provenance,
    SearchAttributes,
    SearchIdentifier,
    SearchItem,
    SearchMeta,
    SearchPage,
)


@pytest.fixture(autouse=True)
def _workspace(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    for key in tuple(os.environ):
        if key.startswith(("SOUWEN_", "WARP_")):
            monkeypatch.delenv(key)


def _json(capsys, *argv, status=0):
    assert cli.main([*argv, "--json"]) == status
    return json.loads(capsys.readouterr().out)


@pytest.mark.parametrize(
    "args", [["--help"], ["--version"], ["search", "--help"], ["skill", "path"]]
)
def test_lightweight_commands_work_without_site_packages(args):
    src = Path(__file__).resolve().parents[1] / "src"
    result = subprocess.run(
        [
            sys.executable,
            "-I",
            "-S",
            "-c",
            f"import sys; sys.path.insert(0, {str(src)!r}); from souwen.cli import main; "
            "raise SystemExit(main())",
            *args,
        ],
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip()
    if args == ["--version"]:
        assert result.stdout.strip() == f"souwen {__version__}"


def test_catalog_is_discovered_once_and_does_not_import_service_or_web_extras():
    code = """
import sys
from souwen.config import SouWenConfig
from souwen.runtime import build_target_runtime
from souwen.providers.catalog import source_modules, builtin_provider_manifests
import asyncio
a = build_target_runtime(SouWenConfig())
b = build_target_runtime(SouWenConfig(sources={"arxiv": {"enabled": False}}))
assert len(a.services.provider_items) == len(builtin_provider_manifests())
assert source_modules.cache_info().misses == 1
assert next(x.reason for x in a.services.provider_items if x.provider == "arxiv") == "available"
assert next(x.reason for x in b.services.provider_items if x.provider == "arxiv") == "disabled"
assert not set(sys.modules) & {"souwen.server", "mcp", "fastapi", "uvicorn", "playwright", "trafilatura"}
asyncio.run(a.close())
asyncio.run(b.close())
"""
    subprocess.run([sys.executable, "-c", code], check=True, timeout=20)


def test_sources_doctor_and_config_need_no_network(capsys, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("local metadata must not call providers")

    monkeypatch.setattr(ProviderManager, "execute", forbidden)
    catalog = _json(capsys, "sources")
    doctor = _json(capsys, "doctor")
    assert doctor["available"] + doctor["unavailable"] == catalog["returned"]
    assert doctor["version"] == __version__
    assert all(
        isinstance(doctor["optional_packages"][key], bool)
        for key in ("curl_cffi", "mcp", "playwright")
    )
    assert doctor["user_auth"] == "unset (access denied)"
    papers = _json(capsys, "sources", "--domain", "paper")["sources"]
    assert papers and all(row["domain"] == "paper" for row in papers)
    assert {row["id"] for row in papers if row["supports_stats"]} == {
        "arxiv",
        "crossref",
        "datacite",
        "doaj",
        "eric",
        "europepmc",
        "hal",
        "ietf",
        "openaire",
        "openalex",
        "osti",
        "pubmed",
        "zenodo",
    }
    assert _json(capsys, "sources", "arxiv")["sources"][0]["availability"] == "available"
    assert _json(capsys, "config", "check")["ok"]
    assert not Path("souwen.yaml").exists()


def test_search_json_keeps_provenance_and_counts_without_a_second_query(monkeypatch, capsys):
    calls = []

    async def execute(self, adapter, request, context, execution):
        calls.append((adapter, request.query, request.domains, request.page.limit))
        key = adapter.removesuffix("-search")
        if key == "openalex":
            raise ProviderError(ProviderErrorCode.RATE_LIMITED)
        item = SearchItem(
            id=key + ":1",
            title="One paper",
            url="https://example.org/paper",
            attributes=SearchAttributes(
                authors=("Ada",),
                year=2025,
                citation_count=0,
                identifiers=(SearchIdentifier(scheme="doi", value="10.1000/demo"),),
            ),
            provenance=(Provenance(provider=key, outcome="success"),),
        )
        return SearchPage(
            items=(item,),
            page=PageInfo(limit=2, total=25 if key == "arxiv" else 11),
            context=context,
            meta=SearchMeta(),
        )

    monkeypatch.setattr(ProviderManager, "execute", execute)
    data = _json(
        capsys,
        "search",
        "ethernet",
        "--provider",
        "arxiv,crossref",
        "--provider",
        "openalex",
        "--limit",
        "2",
        "--stats",
    )
    assert len(calls) == 3
    assert all(call[1:] == ("ethernet", ("paper",), 2) for call in calls)
    assert data["returned"] == len(data["results"]) == 1
    assert "total" not in data
    assert data["partial"] and data["failed"] == [{"provider": "openalex", "code": "rate_limited"}]
    assert data["stats"] == [
        {"provider": "arxiv", "matched": 25, "returned": 1, "status": "reported", "relation": "eq"},
        {
            "provider": "crossref",
            "matched": 11,
            "returned": 1,
            "status": "reported",
            "relation": "eq",
        },
    ]
    result = data["results"][0]
    assert result["provider"] == "arxiv" and result["sources"] == ["arxiv", "crossref"]
    assert result["citation_count"] == 0 and result["year"] == 2025 and result["authors"] == ["Ada"]
    assert result["identifiers"] == [{"scheme": "doi", "value": "10.1000/demo"}]


def test_length_is_not_a_total_and_zero_is_not_a_failure(capsys, monkeypatch):
    async def execute(self, adapter, request, context, execution):
        return SearchPage(
            items=(), page=PageInfo(limit=1, total=0), context=context, meta=SearchMeta()
        )

    monkeypatch.setattr(ProviderManager, "execute", execute)
    data = _json(capsys, "search", "test", "--provider", "iacr,arxiv", "--stats", "--limit", "1")
    assert data["returned"] == 0 and not data["partial"]
    assert [row["matched"] for row in data["stats"]] == [None, 0]
    assert [row["status"] for row in data["stats"]] == ["unsupported", "reported"]
    assert "stats" not in _json(capsys, "search", "test", "--provider", "arxiv")


def test_search_failure_is_typed_and_only_on_stderr(capsys, monkeypatch):
    async def execute(*args):
        raise ProviderError(ProviderErrorCode.RATE_LIMITED)

    monkeypatch.setattr(ProviderManager, "execute", execute)
    assert cli.main(["--json", "search", "query", "--provider", "arxiv"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    problem = json.loads(captured.err)
    assert problem["code"] == "rate_limited" and problem["provider"] == "arxiv"


@pytest.mark.parametrize(
    "args",
    [
        ["search", "test", "--domain", "web", "--provider", "arxiv"],
        ["search", "test", "--provider", "arxiv,arxiv"],
        ["search", "test", "--provider", "builtin-fetch"],
        ["search", "test", "--lim", "2"],
        ["search", "test", "--limit", "nan"],
        ["stats", "arxiv", "--query", "test", "--refresh"],
        ["unknown"],
        ["search", "test", "--limit", "0"],
        ["search", "test", "--limit", "51"],
        ["search", " "],
        ["sources", "unknown"],
        ["sources", "--refresh"],
        ["stats", "--domain", "typo"],
        ["stats", "--query", "   "],
        ["fetch", "https://example.org/", "--start", "-1"],
        ["fetch", "https://example.org/", "--max-chars", "0"],
        ["fetch", "https://example.org/", "--provider", "openalex"],
        ["doctor", "--only", "arxiv"],
        ["doctor", "--level", "direct"],
    ],
)
def test_invalid_parameters_fail_before_network(args, capsys, monkeypatch):
    def forbidden(*args):
        pytest.fail("invalid input caused a provider call")

    monkeypatch.setattr(ProviderManager, "execute", forbidden)
    assert cli.main([*args, "--json"]) == 2
    captured = capsys.readouterr()
    assert not captured.out and json.loads(captured.err)["error"]


def test_fetch_writes_only_content_and_preserves_existing_file(capsys, monkeypatch, tmp_path):
    calls = []

    async def read(self, url, **kwargs):
        calls.append(kwargs)
        return FetchPage("title", url, "正文\n", 12, 2, 5, "direct", ("builtin-fetch",), True)

    monkeypatch.setattr(AgentRuntime, "fetch", read)
    target = tmp_path / "paper.txt"
    args = [
        "fetch",
        "https://example.org/",
        "--start",
        "2",
        "--max-chars",
        "3",
        "--provider",
        "builtin-fetch",
    ]
    page = _json(capsys, *args)
    assert page["content"] == "正文\n" and page["next_start"] == 5 and page["truncated"]
    saved = _json(capsys, *args, "--output", str(target))
    assert target.read_text() == page["content"] and "content" not in saved
    assert saved["written_chars"] == 3 and saved["next_start"] == 5
    target.write_text("unchanged")
    assert cli.main([*args, "-o", str(target)]) == 2
    assert target.read_text() == "unchanged" and len(calls) == 2
    assert all(c == {"max_chars": 3, "start": 2, "provider": "builtin-fetch"} for c in calls)


def test_config_explicit_path_precedence_and_sanitized_output(capsys, monkeypatch, tmp_path):
    path = tmp_path / "other.yaml"
    Path("souwen.yaml").write_text("timeout: 11\n")
    path.write_text(
        "timeout: 12\nserver:\n  user_password: dummy-value\n"
        "proxy: http://dummy-user:dummy-pass@proxy.test\n"
        "sources:\n  arxiv:\n    enabled: false\n    headers:\n      X-Demo: dummy-secret\n"
    )
    monkeypatch.setenv("SOUWEN_TIMEOUT", "13")
    assert cli.main(["--config", str(path), "config", "show", "--json"]) == 0
    output = capsys.readouterr()
    assert "dummy" not in output.out + output.err and "proxy.test" not in output.out
    assert json.loads(output.out)["timeout"] == 13
    monkeypatch.delenv("SOUWEN_TIMEOUT")
    assert _json(capsys, "config", "show", "--config", str(path))["timeout"] == 12
    assert _json(capsys, "config", "show")["timeout"] == 11
    selected = _json(capsys, "sources", "arxiv", "--config", str(path))
    assert selected["sources"][0]["reason"] == "disabled"
    assert "SOUWEN_CONFIG_FILE" not in os.environ


def test_config_init_is_exclusive_and_path_is_predictable(tmp_path, capsys):
    path = tmp_path / "new" / "agent.yaml"
    args = ["--config", str(path), "config"]
    assert not _json(capsys, *args, "path")["exists"] and not path.parent.exists()
    assert cli.main([*args, "check"]) == 2
    capsys.readouterr()
    assert _json(capsys, *args, "init")["created"] and path.is_file()
    assert _json(capsys, *args, "check")["ok"]
    path.write_text("timeout: 10\n")
    assert not _json(capsys, *args, "init")["created"]
    assert path.read_text() == "timeout: 10\n"


@pytest.mark.parametrize(
    "yaml_text",
    [
        "server:\n  user_password: [dummy-secret\n",
        "timeout: dummy-secret\n",
        "unknown_typo: dummy-secret\n",
        "sources:\n  unknown:\n    api_key: dummy-secret\n",
        "sources:\n  arxiv:\n    apikey: dummy-secret\n",
        "proxy: file://dummy-secret\n",
        "default_http_backend: dummy-secret\n",
    ],
)
def test_bad_config_is_actionable_without_raw_values(yaml_text, capsys):
    Path("bad.yml").write_text(yaml_text)
    assert cli.main(["config", "check", "--config", "bad.yml", "--json"]) == 2
    output = capsys.readouterr()
    assert output.out == "" and json.loads(output.err)["error"]
    assert "dummy-secret" not in output.err


def test_skill_install_is_opt_in_and_repeatable(tmp_path, capsys):
    root = tmp_path / "skills with spaces"
    args = ["skill", "install", "--dir", str(root)]
    assert _json(capsys, *args, "--dry-run")["status"] == "planned" and not root.exists()
    assert _json(capsys, *args)["status"] == "installed"
    assert _json(capsys, *args)["status"] == "unchanged"
    target = root / "souwen" / "SKILL.md"
    assert "name: souwen" in target.read_text()
    assert (target.parent / "references" / "verification.md").is_file()
    target.write_text("local edits")
    assert cli.main(args) == 2
    assert target.read_text() == "local edits"


def test_live_doctor_json_and_report_describe_the_same_run(capsys, monkeypatch, tmp_path):
    from souwen.server import doctor

    def probe(levels, *, only):
        assert levels == ["direct"] and only == {"arxiv"}
        return [
            doctor.LiveReport(
                "direct",
                "2026-01-01T00:00:00Z",
                1.5,
                [doctor.LevelVerdict("arxiv", "direct", "WARN", 1, 3)],
            )
        ]

    monkeypatch.setattr(doctor, "run_live_census", probe)
    output = tmp_path / "report.json"
    data = _json(
        capsys,
        "doctor",
        "--live",
        "--only",
        "arxiv",
        "--level",
        "direct",
        "--json-file",
        str(output),
    )
    assert data == json.loads(output.read_text()) and data[0]["verdicts"][0]["outcome"] == "WARN"


def test_skill_locator_follows_the_invoked_console_script(tmp_path, monkeypatch, capsys):
    launcher = tmp_path / ("souwen.exe" if os.name == "nt" else "souwen")
    launcher.touch()
    monkeypatch.setattr(sys, "argv", [str(launcher)])
    target = _json(capsys, "skill", "install", "--dir", "custom skills")
    locator = Path(target["path"]) / "cli-path.txt"
    assert locator.read_text().strip() == str(launcher)


def test_live_probe_rejects_missing_explicit_configuration_before_execution(monkeypatch, capsys):
    from souwen.server import doctor

    monkeypatch.setattr(doctor, "run_live_census", lambda *a, **kw: pytest.fail("started a probe"))
    assert cli.main(["doctor", "--live", "--config", "missing.yaml", "--json"]) == 2
    assert "--config" in json.loads(capsys.readouterr().err)["error"]


def test_web_failure_suggests_the_missing_optional_client(monkeypatch, capsys):
    from souwen import cli_commands

    async def fail(*args, **kwargs):
        raise ProviderError(ProviderErrorCode.PROVIDER_UNAVAILABLE)

    monkeypatch.setattr(AgentRuntime, "search_detailed", fail)
    monkeypatch.setattr(cli_commands, "find_spec", lambda name: None)
    assert cli.main(["search", "example", "--json"]) == 1
    assert "[tls]" in json.loads(capsys.readouterr().err)["error"]
    assert cli.main(["search", "example", "--domain", "paper", "--json"]) == 1
    assert "[tls]" not in json.loads(capsys.readouterr().err)["error"]


def test_program_error_in_live_probe_does_not_echo_raw_exception(capsys):
    from souwen.server import doctor

    async def probe(*args, **kwargs):
        raise RuntimeError("dummy-secret")

    runtime = SimpleNamespace(
        services=SimpleNamespace(search=SimpleNamespace(search=probe), provider_items=())
    )
    verdict = asyncio.run(doctor._probe_source(runtime, "arxiv", ["q"]))
    doctor.print_live_reports(
        [doctor.LiveReport("direct", "2026-01-01", 0.0, [verdict])], json_stdout=True
    )
    out = capsys.readouterr()
    assert "dummy-secret" not in out.out + out.err
    assert json.loads(out.out)[0]["verdicts"][0]["program_error"] == "RuntimeError"
