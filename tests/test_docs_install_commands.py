"""Public README install guidance must use the documented leaf extras."""

from __future__ import annotations

from pathlib import Path

from souwen import __version__

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_public_readmes_use_leaf_install_profiles() -> None:
    version = __version__
    wheel_url = (
        f"https://github.com/BlueSkyXN/SouWen/releases/download/v{version}/"
        f"souwen-{version}-py3-none-any.whl"
    )
    for name in ("README.md", "README.en.md"):
        text = (REPO_ROOT / name).read_text(encoding="utf-8")

        assert f'wheel_url="{wheel_url}"' in text
        assert f'"souwen[mcp,tls,web] @ {wheel_url}"' in text
        assert 'pip install "souwen[server,tls,web,robots,scraper] @ ${wheel_url}"' in text
        assert 'python -m pip install "souwen[tls] @ ${wheel_url}"' in text
        assert "python -m pip install ." in text
        assert "souwen skill install" in text
        assert "souwen stats arxiv" in text
        assert "edition-" not in text
