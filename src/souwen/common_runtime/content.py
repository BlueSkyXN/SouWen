"""识别正文被验证、登录或错误提示替代的情况。"""

from __future__ import annotations

import re
from collections.abc import Iterable
from email.policy import default as email_policy


def parse_content_type(value: str | None) -> tuple[str, str | None]:
    """按带引号的参数边界读取 charset，保留缺失或无效的媒体类型供调用方判断。"""
    raw = value if isinstance(value, str) else ""
    charset = email_policy.header_factory("Content-Type", raw).params.get("charset")
    return raw.partition(";")[0].strip().lower(), charset.lower() if charset else None


def is_full_response(status: int, headers: Iterable[str]) -> bool:
    """正文读取没有发出范围请求，不能把返回的某段字节当成完整页面。"""
    return status == 200 and not any(name.lower() == "content-range" for name in headers)


# 只匹配页首提示，避免把正文讨论验证码、登录或 HTTP 错误的文章整篇丢弃。
_NOTICE = re.compile(
    r"^(?:just a moment(?:[.…! ]|$)|checking your browser|verify (?:that )?you are (?:a )?human"
    r"|are you a robot|attention required[! |]|request blocked"
    r"|enable javascript and cookies|(?:sign|log) in to continue"
    r"|please (?:complete|solve) (?:the )?captcha|robot policy"
    r"|we have detected unusual traffic|our systems have detected unusual traffic"
    r"|click the button below to continue shopping"
    r'|to continue,\s+please click the [“"]continue shopping[”"] button below(?:[.\s]|$)'
    r"|(?:javascript is not available\.\s+)?we['’]ve detected that javascript is disabled in this browser\b"
    r"|sorry, you have been blocked|there was a problem providing the content you requested"
    r"|page not found(?:$|[.!|])|error page$|sorry\s+something went wrong on our end"
    r"|(?:微信公众平台[\s#*]+)?(?:环境异常[\s#*]+)?当前环境异常[，,\s]+"
    r"完成验证后(?:即可|可)?继续访问(?:[。！!\s]|$)"
    r"|请完成安全验证|请验证您是真人|请先登录后继续|访问受限(?:[，。 ]|$))",
    re.IGNORECASE,
)

# 正文只剩加载按钮时丢弃，保留带有同名按钮的帖子列表。
_EMPTY_FEED = re.compile(r"\s*show more posts from @?[\w.]{1,30}\s*", re.I)

# 这些短语也常是技术文章的主题。标题有说明文字且正文充足时，需要其他拦截证据。
_AMBIGUOUS = re.compile(r"^(?:access denied|403 forbidden|404 not found|captcha)\b", re.I)
_BLOCK_DETAIL = re.compile(
    r"you (?:do not|don't) have permission|permission to access|cloudflare ray id|"
    r"the requested (?:url|page) was not found|(?:complete|solve) (?:the )?captcha|"
    r"captcha (?:required|challenge|verification)|verify (?:that )?you are (?:a )?human|"
    r"(?:^|[\s-])(?:nginx|apache)(?:/\d|$)",
    re.I,
)


def _explains_heading(content: str, heading: str) -> bool:
    """标题只有状态码或验证码名称时，检查正文是否分段解释了该主题。"""
    # 去掉 Markdown 链接的地址，避免把图片、导航链接当成正文段落。
    text = re.sub(r"\]\([^)]*\)", "]", content[:6000]).casefold()
    paragraphs = {line.strip() for line in text.splitlines() if len(line.strip()) >= 80}
    term = heading.casefold()
    if term[0].isdigit():
        term = term.split()[0]
    return len(paragraphs) >= 2 and any(term in line for line in paragraphs)


def is_interstitial(content: str | None, title: str | None = None) -> bool:
    if content and _EMPTY_FEED.fullmatch(content):
        return True
    for text in (title, content):
        head = (text or "")[:600].lstrip(" #*\r\n\t").strip()
        if _NOTICE.match(head):
            return True
        match = _AMBIGUOUS.match(head)
        if match:
            suffix = head[match.end() :].partition("\n")[0].strip(" #*.:!–—-")
            body = content or ""
            if len(body.strip()) < 200 or suffix.startswith("|"):
                return True
            if _BLOCK_DETAIL.search(head) or _BLOCK_DETAIL.search(body[:600]):
                return True
            if not suffix and not _explains_heading(body, match.group()):
                return True
    return False
