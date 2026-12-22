"""TypeScript 包的版本、归档和发行恢复判断均使用本地合成数据。"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import re
import tarfile

import pytest
import yaml

from scripts.ci import check_typescript as gate
from souwen.providers.catalog import builtin_provider_manifests

SHA = "a" * 40


def test_compatibility_table_classifies_each_python_source_once():
    text = (gate.ROOT / "typescript/compatibility.md").read_text(encoding="utf-8")
    classified = [
        (source, action)
        for action, row in re.findall(
            r"^\| (search|fetch) \| (?:已实现|未移植) \| ([^|]+)\|", text, re.M
        )
        for source in re.findall(r"`([\w-]+)`", row)
    ]
    expected = [
        (item.id, capability)
        for item in builtin_provider_manifests()
        for capability in item.capabilities
    ]
    assert sorted(classified) == sorted(expected)


def test_tag_publication_requires_the_verified_private_archive():
    workflows = gate.ROOT / ".github/workflows"
    ci_text = (workflows / "ci.yml").read_text(encoding="utf-8")
    release_text = (workflows / "release.yml").read_text(encoding="utf-8")
    jobs = yaml.safe_load(ci_text)["jobs"]
    ci = jobs["typescript"]
    assert tuple(ci["strategy"]["matrix"]["node"]) == gate.NODE_VERSIONS
    commands = "\n".join(step.get("run", "") for step in ci["steps"])
    assert "npm run test:pack" in commands and "check_typescript.py --archive" in commands
    uploads = [s for s in ci["steps"] if s.get("uses", "").startswith("actions/upload-artifact@")]
    assert (
        len(uploads) == 1 and uploads[0]["with"]["name"] == "verified-typescript-${{ matrix.node }}"
    )
    consumer = jobs["sdk-consumer"]
    assert consumer["needs"] == "typescript"
    assert any("--matrix" in s.get("run", "") for s in consumer["steps"])
    live = [s for s in consumer["steps"] if "check-live.mjs --live" in s.get("run", "")]
    assert (
        len(live) == 1
        and live[0]["if"] == "github.event_name == 'workflow_dispatch' && inputs.sdk_live"
    )
    release = yaml.safe_load(release_text)["jobs"]
    assert "verify-typescript" in release["publish"]["needs"]
    assert "github.ref_type == 'tag'" in release["publish"]["if"]
    verify = release["verify-typescript"]
    assert {"ci", "package"} <= set(verify["needs"])
    assert any(
        s.get("with", {}).get("name") == "verified-typescript-22"
        and s["if"] == "github.ref_type == 'tag'"
        for s in verify["steps"]
    )
    repack = [s for s in verify["steps"] if "npm run test:pack" in s.get("run", "")]
    assert len(repack) == 1 and repack[0]["if"] == "github.event_name == 'pull_request'"
    check = "\n".join(s.get("run", "") for s in verify["steps"])
    assert "--tag" in check and "--sha" in check and "--verify-receipt" in check
    assert any(
        s.get("with", {}).get("name") == "npm-release-package" for s in release["verify"]["steps"]
    )
    assert "npm publish" not in ci_text + release_text


def _project(root, python="3.4.0", npm="3.4.0"):
    (root / "pyproject.toml").write_text(f'[project]\nversion = "{python}"\n', encoding="utf-8")
    package = root / "typescript"
    (package / "src").mkdir(parents=True)
    for filename in ("index.ts", "esm.mts", "client.ts"):
        (package / "src" / filename).write_text("export {}", encoding="utf-8")
    identity = {"name": "souwen", "version": npm}
    manifest = {**identity, "private": True}
    lock = {**identity, "packages": {"": identity}}
    (package / "package.json").write_text(json.dumps(manifest), encoding="utf-8")
    (package / "package-lock.json").write_text(json.dumps(lock), encoding="utf-8")
    return package


@pytest.mark.parametrize(
    ("python", "npm", "dist_tag"),
    [
        ("3.4.0", "3.4.0", "latest"),
        ("3.4.0a1", "3.4.0-alpha.1", "next"),
        ("3.4.0b2", "3.4.0-beta.2", "next"),
        ("3.4.0rc10", "3.4.0-rc.10", "next"),
    ],
)
def test_versions_and_tag(tmp_path, python, npm, dist_tag):
    _project(tmp_path, python, npm)
    result = gate.check(tmp_path, tag=f"v{python}")
    assert result == {
        "name": "souwen",
        "version": npm,
        "python_version": python,
        "private": True,
        "dist_tag": dist_tag,
    }
    with pytest.raises(ValueError, match="Git 标签"):
        gate.check(tmp_path, tag=f"v{python}0")


@pytest.mark.parametrize(
    "version",
    [
        "1!3.4.0",
        "3.4.0.dev1",
        "3.4.0.post1",
        "3.4.0+local",
        "3.4",
        "3.04.0",
        "3.4.0rc",
        "3.4.0-rc.1",
    ],
)
def test_reject_undefined_versions(version):
    with pytest.raises(ValueError, match="project.version"):
        gate.npm_version(version)


@pytest.mark.parametrize(
    ("filename", "nested", "change"),
    [
        ("package.json", False, {"version": "3.4.1"}),
        ("package.json", False, {"private": False}),
        ("package.json", False, {"scripts": {"postinstall": "unexpected"}}),
        ("package-lock.json", False, {"version": "3.4.1"}),
        ("package-lock.json", True, {"version": "3.4.1"}),
        ("package-lock.json", True, {"name": "other"}),
    ],
)
def test_reject_manifest_drift(tmp_path, filename, nested, change):
    path = _project(tmp_path) / filename
    data = json.loads(path.read_text(encoding="utf-8"))
    (data["packages"][""] if nested else data).update(change)
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError):
        gate.check(tmp_path)


def _pack(root, defect=None, *, output=None, reverse=False, payload=b"test"):
    package = _project(root) if output is None else root / "typescript"
    entries = [
        "package.json",
        "README.md",
        "LICENSE",
        "dist/index.js",
        "dist/index.d.ts",
        "dist/esm.mjs",
        "dist/esm.d.mts",
        "dist/client.js",
        "dist/client.d.ts",
    ]
    if defect == "missing":
        entries.remove("dist/client.js")
    if defect == "duplicate":
        entries.append("dist/index.js")
    if defect == "extra":
        entries.append("dist/../local/config.js")
    if reverse:
        entries.reverse()
    path = (output or root) / "souwen-3.4.0.tgz"
    with tarfile.open(path, "w:gz") as tar:
        for name in entries:
            data = payload
            if name == "package.json":
                data = b"{}" if defect == "manifest" else (package / name).read_bytes()
            info = tarfile.TarInfo(f"package/{name}")
            if name == "dist/index.js" and defect == "link":
                info.type = tarfile.SYMTYPE
                info.linkname = "other"
                tar.addfile(info)
            else:
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
    return path


def test_archive_receipt_cli(tmp_path, monkeypatch, capsys):
    path = _pack(tmp_path)
    monkeypatch.setattr(gate, "ROOT", tmp_path)
    monkeypatch.setattr("sys.argv", ["check_typescript", "--archive", str(path), "--sha", SHA])
    gate.main()
    result = json.loads(capsys.readouterr().out)
    assert result["archive"] == path.name
    assert result["sha"] == SHA
    assert (
        result["integrity"]
        == "sha512-" + base64.b64encode(hashlib.sha512(path.read_bytes()).digest()).decode()
    )
    assert not (tmp_path / "typescript/dist").exists()


@pytest.mark.parametrize("defect", ["missing", "extra", "duplicate", "link", "manifest"])
def test_reject_bad_archive(tmp_path, defect):
    path = _pack(tmp_path, defect)
    with pytest.raises(ValueError, match="归档"):
        gate.check(tmp_path, archive=path, sha=SHA)


def test_reject_partial_receipt(tmp_path):
    path = _pack(tmp_path)
    for args in ({"archive": path}, {"sha": SHA}, {"archive": path, "sha": "short"}):
        with pytest.raises(ValueError, match="--sha"):
            gate.check(tmp_path, **args)


def _record(root, directory, **options):
    directory.mkdir(exist_ok=True)
    path = _pack(root, output=directory, **options)
    receipt = gate.check(root, archive=path, sha=SHA)
    (directory / "receipt.json").write_text(json.dumps(receipt), encoding="utf-8")
    return receipt


def test_matrix_compares_file_contents_and_preserves_the_node_22_archive(tmp_path):
    _project(tmp_path)
    receipts = [
        _record(tmp_path, tmp_path / f"verified-typescript-{node}", reverse=node == 26)
        for node in gate.NODE_VERSIONS
    ]
    assert receipts[0]["integrity"] != receipts[-1]["integrity"]
    assert gate.verify_matrix(tmp_path, tmp_path, SHA) == receipts[0]
    # 即使不同内容有自己正确的回执，也不能通过跨版本比较。
    _record(tmp_path, tmp_path / "verified-typescript-24", payload=b"changed")
    with pytest.raises(ValueError, match="文件内容不同"):
        gate.verify_matrix(tmp_path, tmp_path, SHA)


@pytest.mark.parametrize(
    "defect", ["stale-sha", "wrong-tag", "missing", "extra", "changed", "renamed"]
)
def test_reject_invalid_release_handoff(tmp_path, defect):
    _project(tmp_path)
    directory = tmp_path / "package"
    receipt = _record(tmp_path, directory)
    archive = directory / receipt["archive"]
    if defect == "extra":
        (directory / "other.tgz").write_bytes(b"extra")
    elif defect == "missing":
        (directory / "receipt.json").unlink()
    elif defect == "changed":
        _pack(tmp_path, output=directory, payload=b"replaced")
    elif defect == "renamed":
        archive.rename(directory / "souwen-3.4.1.tgz")
    sha = "b" * 40 if defect == "stale-sha" else SHA
    tag = "v3.4.1" if defect == "wrong-tag" else "v3.4.0"
    with pytest.raises(ValueError):
        gate.verify_receipt(tmp_path, directory, sha, tag)


@pytest.mark.parametrize(
    ("status", "published", "decision"),
    [
        ("missing", None, "missing"),
        ("unknown", None, "unknown"),
        ("timeout", None, "unknown"),
        ("present", None, "unknown"),
        ("present", {"dist": {}}, "unknown"),
        ("present", {"dist": {"integrity": "different"}}, "conflict"),
        ("present", {"name": "other"}, "conflict"),
        ("present", {"version": "3.4.1"}, "conflict"),
        ("present", {}, "verified"),
    ],
)
def test_registry_recovery(tmp_path, status, published, decision):
    receipt = gate.check(tmp_path, archive=_pack(tmp_path), sha=SHA)
    if published is not None:
        published = {
            "name": "souwen",
            "version": "3.4.0",
            "dist": {"integrity": receipt["integrity"]},
            **published,
        }
    assert (
        gate.registry_decision(
            receipt, tag_sha=SHA, status=status, current_version="3.3.0", published=published
        )
        == decision
    )
    assert (
        gate.registry_decision(
            receipt, tag_sha="b" * 40, status=status, current_version=None, published=published
        )
        == "conflict"
    )


@pytest.mark.parametrize(
    ("version", "newer"),
    [("3.4.0", "3.10.0"), ("3.4.0-beta.2", "3.4.0-rc.1"), ("3.4.0-rc.2", "3.4.0-rc.10")],
)
def test_never_move_a_newer_dist_tag_backwards(version, newer):
    receipt = {"sha": SHA, "name": "souwen", "version": version, "integrity": "expected"}
    published = {"name": "souwen", "version": version, "dist": {"integrity": "expected"}}
    for status, remote in (("present", published), ("missing", None)):
        assert (
            gate.registry_decision(
                receipt, tag_sha=SHA, status=status, current_version=newer, published=remote
            )
            == "keep_newer_tag"
        )


def test_missing_version_requires_consistent_registry_evidence():
    receipt = {"sha": SHA, "version": "3.4.0"}
    for current, expected in (("3.4.0", "conflict"), ("unreadable", "unknown"), (None, "missing")):
        assert (
            gate.registry_decision(receipt, tag_sha=SHA, status="missing", current_version=current)
            == expected
        )
