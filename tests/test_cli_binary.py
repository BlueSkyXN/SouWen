"""单文件与 wheel 的命令边界、目标矩阵及发布附件。"""

from pathlib import Path
import sys

import pytest
import yaml

from scripts.ci import build_cli, check_binary, publish_release
from souwen import cli


def test_binary_help_distinguishes_dns_server_from_service_commands():
    standalone = cli.build_parser(standalone=True).format_help()
    assert "--dns-server" in standalone
    check_binary.check_help(standalone)
    with pytest.raises(ValueError, match="命令清单"):
        check_binary.check_help(cli.build_parser().format_help())
    with pytest.raises(ValueError, match="网络选项"):
        check_binary.check_help(standalone.replace("--hosts", "--other"))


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


def test_binary_smoke_builds_an_isolated_windows_profile(tmp_path, monkeypatch):
    monkeypatch.setenv("PYTHONPATH", "host-packages")
    monkeypatch.setenv("LOCALAPPDATA", "host-cache")
    env = check_binary.isolated_environment(tmp_path, tmp_path / "bin")
    assert env["USERPROFILE"] == env["HOME"] == str(tmp_path)
    assert env["PATH"] == str(tmp_path / "bin") and "PYTHONPATH" not in env
    for key, folder in (("LOCALAPPDATA", "Local"), ("APPDATA", "Roaming")):
        path = Path(env[key])
        assert path == tmp_path / "AppData" / folder and path.is_dir()


def test_binary_workflow_checks_every_public_target_and_limits_write_permissions():
    workflow = yaml.safe_load(Path(".github/workflows/release.yml").read_text())
    jobs = workflow["jobs"]
    matrix = jobs["binary"]["strategy"]["matrix"]["include"]
    assert sorted(row["target"] for row in matrix) == sorted(publish_release.BINARIES)
    assert jobs["binary"]["needs"] == "package"
    steps = [s.get("run", "") for s in jobs["binary"]["steps"]]
    assert any("check_binary.py" in s and "--live --record" in s for s in steps)
    assert set(jobs["verify"]["needs"]) == {"package", "binary", "verify-typescript"}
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


def test_notices_use_only_shipped_text_and_never_record_build_paths(tmp_path, monkeypatch, capsys):
    from types import SimpleNamespace

    license = Path("dist.dist-info/licenses/LICENSE")
    metadata = Path("dist.dist-info/METADATA")
    (tmp_path / license).parent.mkdir(parents=True)
    (tmp_path / license).write_text("sample notice", encoding="utf-8")
    (tmp_path / metadata).write_text("not part of the license", encoding="utf-8")
    (tmp_path / "LICENSE.txt").write_text("runtime notice", encoding="utf-8")
    package = SimpleNamespace(
        name="TestLib", version="1.2", files=[license, metadata], locate_file=lambda f: tmp_path / f
    )
    monkeypatch.setattr(build_cli.sysconfig, "get_path", lambda _: str(tmp_path))
    monkeypatch.setattr(build_cli, "distributions", lambda: [package])
    result = build_cli.notices()
    assert "TestLib 1.2" in result and "runtime notice" in result and "sample notice" in result
    assert str(tmp_path) not in result and "not part of the license" not in result
    (tmp_path / "NOTICES.txt").write_text(result, encoding="utf-8")
    monkeypatch.setattr(cli, "__file__", str(tmp_path / "cli.py"))
    with pytest.raises(SystemExit) as exit:
        cli.main(["--licenses"], standalone=True)
    assert exit.value.code == 0 and capsys.readouterr().out.strip() == result.strip()
    assert "--licenses" not in cli.build_parser().format_help()
