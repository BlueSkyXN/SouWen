"""源模块可声明的公开收录量和查询命中数口径。"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class SourceMetrics:
    """仅用于有明确总数字段的源。解析器只读取固定公开地址的响应。"""

    unit: str
    corpus_url: str
    parse_corpus: Callable[[str], int]
    query_url: str
    query_field: str


def reported_count(value: object) -> int | None:
    """缺失或格式异常时保留未知状态，拒绝把布尔值和浮点数转成条数。"""
    return value if type(value) is int and value >= 0 else None
