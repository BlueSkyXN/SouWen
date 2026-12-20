"""各来源声明的公开统计地址、计量单位和查询响应字段。"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass


def reported_count(value: object, *, digits: bool = False) -> int | None:
    """只有明确使用数字文本的 XML、HTTP 头等通道允许字符串。"""
    if (
        digits
        and isinstance(value, str)
        and value.isascii()
        and value.isdecimal()
        and len(value) <= 20
    ):
        return int(value)
    return value if type(value) is int and value >= 0 else None


@dataclass(frozen=True, slots=True)
class QueryMetric:
    unit: str
    url: str
    field: str


@dataclass(frozen=True, slots=True)
class CorpusMetric(QueryMetric):
    parser: Callable[[str], int | None] | None = None

    def parse(self, content: str) -> int | None:
        if self.parser:
            return reported_count(self.parser(content))
        obj = json.loads(content)
        for key in self.field.split("."):
            if not isinstance(obj, dict) or obj.get("numFoundExact", True) is not True:
                return None
            obj = obj.get(key)
        return reported_count(obj)


@dataclass(frozen=True, slots=True)
class SourceMetrics:
    """分开声明全库量和命中量。分项可能重叠，只展示上游给出的数值。"""

    query: QueryMetric | None = None
    corpus: CorpusMetric | None = None
    breakdown: tuple[CorpusMetric, ...] = ()

    @property
    def modes(self) -> tuple[str, ...]:
        return tuple(mode for mode in ("corpus", "query") if getattr(self, mode) is not None)
