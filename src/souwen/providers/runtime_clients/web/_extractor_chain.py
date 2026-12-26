"""Main-content extractor chain: trafilatura → readability → newspaper.

SPEC 4.2: extraction is an internal chain; the first extractor producing
enough body wins, otherwise the longest result is kept. The helpers also
detect verification interstitials and JS shells so the fetch ladder can
escalate the egress level instead of returning junk.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from souwen.common_runtime.content import is_interstitial

logger = logging.getLogger("souwen.providers.runtime_clients.web.extractor_chain")

# SPEC 4.3：提取正文短于该阈值视为失败，触发升级
MIN_BODY_CHARS = 200

_VERIFICATION_MARKERS = (
    "just a moment",
    "attention required",
    "verify you are a human",
    "access denied",
    "captcha",
    "unusual traffic",
    "enable javascript and cookies",
    "checking your browser",
    "robot policy",
)


def _count_words(text: str) -> int:
    return len([word for word in text.split() if word])


def _sufficient(content: str | None) -> bool:
    return bool(content) and len(content.strip()) >= MIN_BODY_CHARS


def _trafilatura(html: str, url: str) -> dict[str, Any]:
    from souwen.providers.runtime_clients.web.builtin import _extract_with_trafilatura

    return _extract_with_trafilatura(html, url)


def _readability(html: str, url: str) -> dict[str, Any] | None:
    try:
        from souwen.providers.runtime_clients.web.readability_fetcher import (
            _extract_with_readability_sync,
        )
    except Exception:
        return None
    try:
        return asyncio.get_running_loop().run_in_executor(
            None, _extract_with_readability_sync, html, url
        )
    except RuntimeError:
        return None


def _newspaper(html: str, url: str) -> dict[str, Any] | None:
    try:
        import newspaper
    except Exception:
        return None

    def _run() -> dict[str, Any]:
        try:
            article = newspaper.article(url, input_html=html)
        except Exception:
            return {}
        text = getattr(article, "text", "") or ""
        if not text.strip():
            return {}
        return {
            "content": text,
            "title": getattr(article, "title", "") or "",
            "content_format": "text",
        }

    try:
        return asyncio.get_running_loop().run_in_executor(None, _run)
    except RuntimeError:
        return None


def _normalize(extracted: dict[str, Any] | None) -> dict[str, Any]:
    base = {
        "content": "",
        "title": "",
        "author": None,
        "date": None,
        "language": None,
        "sitename": None,
        "description": "",
        "content_format": "text",
    }
    if extracted:
        for key in base:
            if extracted.get(key):
                base[key] = extracted[key]
    return base


def with_page_metadata(html: str, extracted: dict[str, Any]) -> dict[str, Any]:
    """从页头补齐显式标注的字段，兼容只提供正文的本地提取器。"""
    from lxml import etree

    result = dict(extracted)
    try:
        root = etree.HTML(html[:65_536], parser=etree.HTMLParser(no_network=True))
    except (ValueError, etree.ParserError):
        return result
    if root is None:
        return result

    def fill(name: str, value: str | None, limit: int = 512) -> None:
        if not result.get(name) and value and value.strip():
            result[name] = value.strip()[:limit]

    fill("language", root.get("lang"), 35)
    fill("title", root.findtext("head/title"), 2048)
    fields = {"author": "author", "og:site_name": "sitename", "article:published_time": "date"}
    for tag in root.iterfind("head/meta"):
        key = (tag.get("property") or tag.get("name") or "").lower()
        if key in fields:
            fill(fields[key], tag.get("content"))
    return result


async def extract_body(html: str, url: str) -> dict[str, Any]:
    """Run the extractor chain and return the first sufficient result.

    Falls back to the longest insufficient result so short-but-real pages
    (config pages, plain text) still surface instead of erroring.
    """

    candidates: list[dict[str, Any]] = []

    first = _normalize(_trafilatura(html, url))
    candidates.append(first)
    if _sufficient(first.get("content")):
        return first

    readability_future = _readability(html, url)
    if readability_future is not None:
        try:
            second = _normalize(await readability_future)
        except Exception:
            second = None
        if second is not None:
            candidates.append(second)
            if _sufficient(second.get("content")):
                return second

    newspaper_future = _newspaper(html, url)
    if newspaper_future is not None:
        try:
            third = _normalize(await newspaper_future)
        except Exception:
            third = None
        if third is not None:
            candidates.append(third)
            if _sufficient(third.get("content")):
                return third

    best = max(candidates, key=lambda item: len(item.get("content") or ""))
    return recover_short_html(html, best)


def recover_short_html(html: str, extracted: dict[str, Any]) -> dict[str, Any]:
    """正文算法会漏掉以文章目录为主体的页面，也会把空壳页的标题当正文。"""
    from bs4 import BeautifulSoup

    content = (extracted.get("content") or "").strip()
    if _sufficient(content) or "<" not in html:
        return extracted
    doc = BeautifulSoup(html, "lxml")
    body = doc.body
    if body is None:
        return extracted
    for node in body.select("script, style, template, noscript, svg, [hidden], [aria-hidden=true]"):
        node.decompose()
    visible = body.get_text(" ", strip=True)
    if not visible or is_interstitial(visible, extracted.get("title")):
        return {**extracted, "content": ""}
    if is_interstitial(content):
        return extracted
    # 规范和手册的独立目录页常只有一个标题，正文是按章节组织的链接。
    for node in body.select(
        "nav:not([role=doc-toc]):not(.toc):not(#toc), header, footer, aside, [role=navigation]"
    ):
        node.decompose()
    headings = {}
    for entry in body.select(
        "a[href] h2, a[href] h3, h2 a[href], h3 a[href], "
        "[role=doc-toc] a[href], .toc li a[href], #toc li a[href]"
    ):
        title = " ".join(entry.stripped_strings)
        if title and title not in content:
            headings[title] = None
    if len(headings) < 3:
        return extracted
    listing = "\n".join(f"- {title}" for title in headings)
    return {**extracted, "content": f"{content}\n\n{listing}".strip()}


def looks_like_blocked_content(html: str, content: str | None) -> bool:
    """Detect verification interstitials and JS shells (SPEC 4.3).

    - The extracted body is short while the page itself is large (JS shell).
    - Title or body carries a known anti-bot interstitial marker.
    """

    body = (content or "").strip()
    if is_interstitial(body):
        return True
    if body and len(body) >= MIN_BODY_CHARS:
        return False
    haystack = f"{body}\n{html[:4000]}".lower()
    if any(marker in haystack for marker in _VERIFICATION_MARKERS):
        return True
    # 正文很短而原始 HTML 很大：大概率是 JS 空壳
    return len(html) > 20_000 and len(body) < MIN_BODY_CHARS


def content_quality(content: str | None, *, html: str | None = None) -> str:
    """短正文和验证提示都不能作为高质量候选。"""
    body = (content or "").strip()
    return "high" if len(body) >= MIN_BODY_CHARS and not is_interstitial(body) else "low"


__all__ = [
    "MIN_BODY_CHARS",
    "content_quality",
    "extract_body",
    "looks_like_blocked_content",
]
