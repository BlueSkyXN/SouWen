"""单文件与 wheel 的命令边界、目标矩阵及发布附件。"""

from pathlib import Path
import sys

import pytest
import yaml

from scripts.ci import build_cli, publish_release
from souwen import cli


@pytest.mark.parametrize(
    ("system", "cpu", "name"),
    [
        ("Linux", "x86_64", "souwen-linux-amd64"),
        ("Linux", "aarch64", "souwen-linux-arm64"),
        ("Darwin", "arm64", "souwen-darwin-arm64"),
        ("Darwin", "x86_64", "souwen-darwin-amd64"),
        ("Windows", "AMD64", "souwen-windows-amd64.exe"),
    ],
)
def test_target_name(system, cpu, name):
    assert build_cli.target_name(system, cpu) == name
    assert name in publish_release.BINARIES


def test_wrong_arch_stops_before_compilation(monkeypatch, tmp_path):
    monkeypatch.setattr(build_cli.platform, "system", lambda: "Linux")
    monkeypatch.setattr(build_cli.platform, "machine", lambda: "aarch64")
    with pytest.raises(ValueError, match="runner"):
        build_cli.build(tmp_path / "build", "souwen-linux-amd64", 2)
    assert not (tmp_path / "build").exists()


def test_binary_workflow_checks_every_public_target_and_limits_write_permissions():
    workflow = yaml.safe_load(Path(".github/workflows/release.yml").read_text())
    jobs = workflow["jobs"]
    matrix = jobs["binary"]["strategy"]["matrix"]["include"]
    assert sorted(row["target"] for row in matrix) == sorted(publish_release.BINARIES)
    assert jobs["binary"]["needs"] == "package"
    steps = [s.get("run", "") for s in jobs["binary"]["steps"]]
    assert any("check_binary.py" in s and "--live --record" in s for s in steps)
    assert set(jobs["verify"]["needs"]) == {"package", "binary"}
    assert {"verify", "ci", "census", "package"} <= set(jobs["publish"]["needs"])
    assert workflow["permissions"] == {"contents": "read"}
    assert [
        name for name, job in jobs.items() if job.get("permissions", {}).get("contents") == "write"
    ] == ["publish"]


def test_binary_supports_renamed_file_and_only_local_commands(monkeypatch, tmp_path):
    launcher = tmp_path / "custom entry"
    launcher.write_text("test")
    launcher.chmod(0o755)
    monkeypatch.setattr(sys, "argv", [str(launcher)])
    root = tmp_path / "skills"
    assert cli.main(["skill", "install", "--dir", str(root)], standalone=True) == 0
    assert (root / "souwen/cli-path.txt").read_text().strip() == str(launcher)
    for command in ("mcp", "serve"):
        assert cli.main([command], standalone=True) == 2
        assert cli.build_parser().parse_args([command]).command == command
    for cmd in ("search", "fetch", "sources", "stats", "config", "doctor", "skill"):
        assert cmd in cli.build_parser(standalone=True).format_help()
