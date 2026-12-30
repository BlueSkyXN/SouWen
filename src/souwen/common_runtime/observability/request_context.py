"""Request correlation context shared by protocol and logging adapters."""

from __future__ import annotations

import logging
from contextvars import ContextVar
from typing import Literal, TypedDict


class FetchStages(TypedDict, total=False):
    static: int
    browser: int
    archive: int
    rejection: tuple[str, str]


request_id_var: ContextVar[str] = ContextVar("request_id", default="-")
# 仅体检的单次抓取启用。子任务继承同一份记录，重试请求各自独立。
fetch_stages: ContextVar[FetchStages | None] = ContextVar("fetch_stages", default=None)
_ARCHIVE_REJECTIONS = {"empty", "response", "projection", "interstitial"}


def observe_fetch(stage: Literal["static", "browser", "archive"], value: int) -> None:
    stages = fetch_stages.get()
    if stages is not None and type(value) is int and (value == 1 or 100 <= value <= 599):
        stages[stage] = value


def observe_archive_rejection(provider: str, cause: str) -> None:
    stages = fetch_stages.get()
    if stages and stages.get("archive") and cause in _ARCHIVE_REJECTIONS:
        # 仅在请求内匹配最后报错的来源，日志只输出固定原因码。
        stages["rejection"] = (provider, cause)


def get_request_id() -> str:
    """Return the current correlation ID or ``"-"`` outside a request context."""
    return request_id_var.get()


class RequestIDFilter(logging.Filter):
    """Inject the current correlation ID into a log record."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = get_request_id()
        return True


__all__ = ["RequestIDFilter", "get_request_id", "request_id_var"]
