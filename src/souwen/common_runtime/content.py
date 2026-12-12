"""识别正文被验证、登录或错误提示替代的情况。"""

from __future__ import annotations

import re

# 只匹配页首提示，避免把正文讨论验证码、登录或 HTTP 错误的文章整篇丢弃。
_NOTICE = re.compile(
    r"^(?:just a moment(?:[.…! ]|$)|checking your browser|verify (?:that )?you are (?:a )?human"
    r"|are you a robot|access denied(?:[ .:|–-]|$)|attention required[! |]|request blocked"
    r"|enable javascript and cookies|(?:sign|log) in to continue|403 forbidden|404 not found"
    r"|please (?:complete|solve) (?:the )?captcha|captcha(?:[ :!]|$)|robot policy"
    r"|we have detected unusual traffic|our systems have detected unusual traffic"
    r"|click the button below to continue shopping"
    r"|sorry, you have been blocked|there was a problem providing the content you requested"
    r"|page not found(?:$|[.!|])|error page$|sorry\s+something went wrong on our end"
    r"|请完成安全验证|请验证您是真人|请先登录后继续|访问受限(?:[，。 ]|$))",
    re.IGNORECASE,
)


def is_interstitial(content: str | None, title: str | None = None) -> bool:
    for text in (title, content):
        head = (text or "")[:600].lstrip(" #*\r\n\t").strip()
        if _NOTICE.match(head):
            return True
    return False
