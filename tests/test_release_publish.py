"""验证发布任务对标签和已有附件的处理。"""

from __future__ import annotations

import hashlib
from pathlib import Path
from unittest.mock import Mock, call

import pytest

from scripts.ci import publish_release


REPO = "example/SouWen"
TAG = "v3.0.0a3"
COMMIT = "1" * 40
RELEASE_URL = f"https://github.com/{REPO}/releases/tag/{TAG}"


@pytest.fixture
def files(tmp_path):
    names = [*publish_release._names("3.0.0a3"), "SHA256SUMS"]
    paths = [tmp_path / name for name in names]
    for path in paths:
        path.write_text(path.name, encoding="utf-8")
    paths[-1].write_text("".join(publish_release._checksum(f) for f in paths[:-1]))
    return paths


def _release(files, *, draft):
    return {
        "id": 123,
        "tag_name": TAG,
        "draft": draft,
        "prerelease": True,
        "html_url": RELEASE_URL,
        "assets": [
            {
                "name": path.name,
                "state": "uploaded",
                "size": path.stat().st_size,
                "digest": "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest(),
            }
            for path in files
        ],
    }


def test_tag_must_point_to_the_built_commit(monkeypatch, files):
    tag_object = {"object": {"type": "tag", "sha": "2" * 40}}
    other_commit = {"object": {"type": "commit", "sha": "3" * 40}, "message": "release notes"}
    api = Mock(side_effect=[tag_object, other_commit])
    gh = Mock()
    monkeypatch.setattr(publish_release, "_api", api)
    monkeypatch.setattr(publish_release, "_gh", gh)

    with pytest.raises(RuntimeError, match="应指向已验证的提交"):
        publish_release.publish(REPO, TAG, COMMIT, True, files[0].parent)

    assert api.call_args_list == [
        call(f"repos/{REPO}/git/ref/tags/{TAG}"),
        call(f"repos/{REPO}/git/tags/{'2' * 40}"),
    ]
    gh.assert_not_called()


def test_draft_creation_supplies_notes_from_a_file(monkeypatch, files):
    body = "## 发布说明\n\n标签说明原文。\n"
    tag_ref = {"object": {"type": "tag", "sha": "2" * 40}}
    annotation = {"object": {"type": "commit", "sha": COMMIT}, "message": body}

    def api(path):
        if path == f"repos/{REPO}/git/ref/tags/{TAG}":
            return tag_ref
        if path == f"repos/{REPO}/git/tags/{'2' * 40}":
            return annotation
        return release_records.pop(0)

    def gh(*args):
        if args[:2] == ("release", "create"):
            assert "--notes-from-tag" not in args
            assert Path(args[args.index("--notes-file") + 1]).read_text(encoding="utf-8") == body
            assert "--draft" in args
        if args[:2] == ("release", "view"):
            return "123"
        return ""

    release_records = [_release(files, draft=True), _release(files, draft=False)]
    monkeypatch.setattr(publish_release, "_api", api)
    monkeypatch.setattr(publish_release, "_gh", Mock(side_effect=gh))
    monkeypatch.setattr(publish_release, "_find_release", lambda *_: None)

    assert publish_release.publish(REPO, TAG, COMMIT, True, files[0].parent) == RELEASE_URL
    assert publish_release._gh.call_args_list[0].args[:3] == ("release", "create", TAG)
    assert publish_release._gh.call_args_list[-1].args[:3] == ("release", "edit", TAG)


@pytest.mark.parametrize("missing", ["SHA256SUMS", "souwen-3.0.0-alpha.3.tgz"])
def test_draft_resume_uploads_missing_asset_before_publication(monkeypatch, files, missing):
    gh = Mock()
    verify_tag = Mock()
    api = Mock(side_effect=[_release(files, draft=True), _release(files, draft=False)])
    monkeypatch.setattr(publish_release, "_gh", gh)
    monkeypatch.setattr(publish_release, "_api", api)
    monkeypatch.setattr(publish_release, "_verify_tag", verify_tag)
    existing = [path for path in files if path.name != missing]
    monkeypatch.setattr(publish_release, "_find_release", lambda *_: _release(existing, draft=True))

    assert publish_release.publish(REPO, TAG, COMMIT, True, files[0].parent) == RELEASE_URL

    assert gh.call_args_list == [
        call("release", "upload", TAG, str(files[0].parent / missing), "--repo", REPO),
        call(
            "release",
            "edit",
            TAG,
            "--repo",
            REPO,
            "--verify-tag",
            "--draft=false",
            "--prerelease",
            "--latest=false",
        ),
    ]
    assert verify_tag.call_args_list == [call(REPO, TAG, COMMIT)] * 2


@pytest.mark.parametrize("status", ["complete", "missing", "missing-sdk", "wrong-digest"])
def test_existing_published_release_is_read_only(monkeypatch, files, status):
    release = _release(files, draft=False)
    if status == "missing":
        release["assets"].pop()
    if status == "missing-sdk":
        release["assets"] = [a for a in release["assets"] if not a["name"].endswith(".tgz")]
    if status == "wrong-digest":
        release["assets"][0]["digest"] = "sha256:" + "0" * 64
    gh = Mock()
    monkeypatch.setattr(publish_release, "_gh", gh)
    monkeypatch.setattr(publish_release, "_verify_tag", Mock())
    monkeypatch.setattr(publish_release, "_find_release", lambda *_: release)

    if status == "complete":
        assert publish_release.publish(REPO, TAG, COMMIT, True, files[0].parent) == RELEASE_URL
    else:
        with pytest.raises(RuntimeError, match="附件"):
            publish_release.publish(REPO, TAG, COMMIT, True, files[0].parent)
    gh.assert_not_called()


@pytest.mark.parametrize(
    "fault",
    [
        None,
        "missing",
        "binary-tampered",
        "wheel-tampered",
        "receipt-tampered",
        "sdk-missing",
        "sdk-tampered",
        "sdk-receipt",
    ],
)
def test_assemble_only_verified_cli_and_package_files(files, tmp_path, fault):
    sdk = tmp_path / "souwen-3.0.0-alpha.3.tgz"
    assert sdk in files
    combined = files[-1].read_bytes()
    files[-1].write_text("".join(publish_release._checksum(f) for f in files[:2]))
    for path in files[2:-1]:
        path.with_name(path.name + ".sha256").write_text(publish_release._checksum(path))
    if fault == "missing":
        files[2].unlink()
    elif fault == "binary-tampered":
        files[2].write_text("wrong version")
    elif fault == "wheel-tampered":
        files[0].write_text("wrong version")
    elif fault == "receipt-tampered":
        files[2].with_name(files[2].name + ".sha256").write_text("invalid")
    elif fault == "sdk-missing":
        sdk.unlink()
    elif fault == "sdk-tampered":
        sdk.write_text("wrong version")
    elif fault == "sdk-receipt":
        sdk.with_suffix(".tgz.sha256").write_text("invalid")
    output = tmp_path / "verified"
    if fault:
        with pytest.raises(RuntimeError):
            publish_release.assemble("3.0.0a3", tmp_path, output)
        assert not output.exists()
    else:
        publish_release.assemble("3.0.0a3", tmp_path, output)
        assert {p.name for p in output.iterdir()} == {p.name for p in files}
        assert (output / "SHA256SUMS").read_bytes() == combined
        assert publish_release._checksum(sdk).encode() in combined


def test_published_set_rejects_unexpected_remote_files(monkeypatch, files):
    release = _release(files, draft=False)
    release["assets"].append({"name": "other-binary"})
    monkeypatch.setattr(publish_release, "_find_release", lambda *_: release)
    monkeypatch.setattr(publish_release, "_verify_tag", lambda *_: "notes")
    monkeypatch.setattr(publish_release, "_gh", lambda *_: pytest.fail("unexpected write"))
    with pytest.raises(RuntimeError, match="意外"):
        publish_release.publish(REPO, TAG, COMMIT, True, files[0].parent)
