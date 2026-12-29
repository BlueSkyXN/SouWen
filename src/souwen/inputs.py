"""SDK、CLI 与 HTTP 共用的请求校验。只检查声明，不访问上游。"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Annotated, Any, TypeVar
from urllib.parse import unquote

from pydantic import (
    AnyHttpUrl,
    Field,
    StrictInt,
    ValidationError,
    ValidationInfo,
    field_validator,
    model_validator,
)

from souwen.modules.fetch.application.reader import DEFAULT_MAX_CHARS
from souwen.platform.provider_spi import CanonicalModel, SearchDomain, SearchFilters, SearchQuery
from souwen.platform.provider_spi.dto import SearchMatch
from souwen.providers.catalog import source_modules
from souwen.providers.runtime_clients.models import paper_doi
from souwen.runtime import search_domains_by_provider

ProviderId = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")]
_Input = TypeVar("_Input", bound=CanonicalModel)


class InputError(ValueError):
    """只用于公开参数校验。配置或上游错误须走各自的脱敏路径。"""


def parse_input(model: type[_Input], **values: Any) -> _Input:
    try:
        return model.model_validate(values)
    except ValidationError as exc:
        issue = exc.errors(include_input=False, include_context=False)[0]
        field = ".".join(map(str, issue["loc"])) or "request"
        raise InputError(f"{field}: {issue['msg']}") from None


def supported_filters(provider: str) -> tuple[str, ...]:
    return getattr(source_modules().get(provider), "SEARCH_FILTERS", ())


def supported_matches(provider: str) -> tuple[str, ...]:
    source = source_modules().get(provider)
    return tuple(getattr(source.PROVIDER_TYPE, "matches", ())) if source else ()


class SearchPlan(CanonicalModel):
    """由当前配置和声明得到的候选，不承诺来源在线或最终会被调用。"""

    domain: SearchDomain
    match: SearchMatch
    limit: int
    filters: dict[str, bool | int | str]
    eligible: tuple[str, ...]
    excluded: dict[str, str]


def _identifier(mode: SearchMatch, value: str) -> str:
    if mode == "rfc" and (m := re.fullmatch(r"(?:rfc[ -]?)?([0-9]{1,6})", value, re.I)):
        if int(m[1]):
            return f"rfc{int(m[1])}"
    if mode == "arxiv":
        value = re.sub(r"^arxiv:\s*", "", value, flags=re.I)
        if len(value) <= 500 and re.fullmatch(
            r"(?:[0-9]{4}\.[0-9]{4,5}|[A-Za-z][A-Za-z0-9.-]*/[0-9]{7})(?:v[1-9][0-9]*)?", value
        ):
            return value
    if mode == "doi":
        # 仅解析器链接带 URL 语义；裸 DOI 中的百分号、问号和井号是编号的一部分。
        if link := re.match(r"https?://(?:dx\.)?doi\.org/([^?#]*)", value, re.I):
            if re.search(r"%(?![0-9a-fA-F]{2})", link[1]):
                raise ValueError("DOI 链接的百分号编码无效")
            value = unquote(link[1], errors="strict")
            if not value.startswith("10.") or value != value.strip():
                raise ValueError("DOI 链接的路径无效")
        doi = paper_doi(value, max_length=500)
        if doi and "\\" not in doi and not set(doi.split("/")) & {".", "..", ""}:
            return doi
    raise ValueError(f"请提供一个有效的 {mode} 编号")


def check_filters(ids: tuple[str, ...] | None, filters: SearchFilters) -> None:
    keys = {key for key in SearchFilters.model_fields if getattr(filters, key) is not None}
    if keys and (not ids or any(not keys.issubset(supported_filters(key)) for key in ids)):
        raise InputError("请明确指定支持全部筛选条件的来源，或去掉筛选条件")


class SearchInput(SearchFilters):
    """省略领域时从指定来源推断。筛选条件要求每个指定源均声明支持。"""

    match: SearchMatch = "text"
    query: SearchQuery
    domain: SearchDomain = Field(
        default_factory=lambda: "web",
        description="省略时由点名源推断。未点名时关键词使用 web，精确编号使用 paper。",
    )
    limit: StrictInt = Field(default=8, ge=1, le=50)
    providers: tuple[ProviderId, ...] | None = Field(default=None, min_length=1, max_length=10)

    @field_validator("query")
    @classmethod
    def validate_identifier(cls, value: str, info: ValidationInfo) -> str:
        mode = info.data.get("match", "text")
        return value if mode == "text" else _identifier(mode, value)

    @model_validator(mode="before")
    @classmethod
    def infer_domain(cls, data):
        if not isinstance(data, dict):
            return data
        if data.get("providers") is None:
            if "domain" not in data and data.get("match", "text") != "text":
                return {**data, "domain": "paper"}
            return data
        ids = data["providers"]
        if not isinstance(ids, Sequence) or isinstance(ids, (str, bytes)):
            raise ValueError("请按优先顺序列出来源 ID")
        if "domain" not in data and ids and isinstance(ids[0], str):
            return {**data, "domain": search_domains_by_provider().get(ids[0], "web")}
        return data

    @property
    def filters(self) -> SearchFilters | None:
        values = self.model_dump(include=set(SearchFilters.model_fields), exclude_none=True)
        return SearchFilters(**values) if values else None

    @model_validator(mode="after")
    def check_sources(self) -> SearchInput:
        ids = self.providers or ()
        if len(set(ids)) != len(ids):
            raise ValueError("请勿重复指定搜索源")
        if ids:
            domains = search_domains_by_provider()
            if any(domains.get(key) != self.domain for key in ids):
                raise ValueError("请用 souwen sources 核对搜索源 ID 和领域")
        if self.match != "text":
            if (
                self.domain != "paper"
                or self.filters
                or any(self.match not in supported_matches(i) for i in ids)
            ):
                raise InputError("精确查询仅适用于支持该编号的论文领域来源，请勿同时传筛选条件")
        if ids or self.domain != "paper":
            check_filters(ids, self)
        return self


class FetchInput(CanonicalModel):
    """读取一个公开 URL，位置与长度均按 Unicode 码点计算。"""

    url: str = Field(min_length=11, max_length=2048)
    max_chars: StrictInt = Field(default=DEFAULT_MAX_CHARS, ge=1, le=200_000)
    start: StrictInt = Field(default=0, ge=0, le=2**53 - 1)
    provider: ProviderId | None = None

    @field_validator("url")
    @classmethod
    def check_url(cls, value: str) -> str:
        parsed = AnyHttpUrl(value)
        if parsed.username is not None or parsed.password is not None:
            raise ValueError("请提供不含凭据的公开网页地址")
        return value

    @field_validator("provider")
    @classmethod
    def check_provider(cls, value: str | None) -> str | None:
        if value is not None:
            source = source_modules().get(value)
            if source is None or "fetch" not in source.MANIFEST.capabilities:
                raise ValueError("请用 souwen sources 核对抓取源 ID")
        return value
