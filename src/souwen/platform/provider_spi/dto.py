"""Canonical provider-facing DTOs for the target External Data API.

These bindings are transport-neutral. They are shared by Core modules and
provider adapters, but do not import concrete providers or delivery frameworks.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from typing import Annotated, Literal, TypeAlias

from souwen.common_runtime.content import is_interstitial

from pydantic import (
    AfterValidator,
    AnyHttpUrl,
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    field_validator,
    model_validator,
)


class CanonicalModel(BaseModel):
    """Immutable, strict base for target canonical DTOs."""

    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)


class RequestContext(CanonicalModel):
    """Correlation data carried by every canonical response."""

    request_id: str = Field(min_length=1, max_length=128)
    api_major: Literal[2] = 2
    trace_id: str | None = Field(default=None, min_length=1, max_length=128)


class ProviderRef(CanonicalModel):
    """A public, stable provider identity; never a model, URL, or secret reference."""

    id: str = Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
    kind: Capability
    display_name: str | None = Field(default=None, min_length=1, max_length=256)


class Provenance(CanonicalModel):
    """Safe public provenance for one canonical result."""

    provider: str = Field(min_length=1, max_length=128)
    attempt: int | None = Field(default=None, ge=1)
    outcome: Literal["success", "empty", "failed"]
    retrieved_at: datetime | None = None


ProviderProvenance = Provenance


class PageInfo(CanonicalModel):
    """Opaque continuation information for a canonical page."""

    limit: int = Field(ge=1, le=100)
    next_cursor: str | None = Field(default=None, min_length=1, max_length=2048)
    total: int | None = Field(default=None, ge=0)
    total_relation: Literal["eq", "gte", "estimate"] | None = None


CanonicalErrorCode: TypeAlias = Literal[
    "invalid_request",
    "unauthenticated",
    "forbidden",
    "not_found",
    "conflict",
    "api_major_mismatch",
    "rate_limited",
    "payload_too_large",
    "unsupported_media_type",
    "worker_unavailable",
    "worker_not_ready",
    "worker_overloaded",
    "worker_timeout",
    "worker_protocol_mismatch",
    "provider_timeout",
    "provider_unavailable",
    "policy_blocked",
    "internal_error",
]

Capability: TypeAlias = Literal["search", "fetch"]


class ErrorDetail(CanonicalModel):
    """Public error details with no upstream payload or diagnostic fields."""

    code: CanonicalErrorCode
    message: str = Field(min_length=1, max_length=512)
    retryable: bool
    request_id: str = Field(min_length=1, max_length=128)
    provider: str | None = Field(default=None, min_length=1, max_length=128)


class ErrorResponse(CanonicalModel):
    """Target External Data API error envelope."""

    error: ErrorDetail
    context: RequestContext

    @model_validator(mode="after")
    def _matches_request_context(self) -> ErrorResponse:
        if self.error.request_id != self.context.request_id:
            raise ValueError("error.request_id must match context.request_id")
        return self


class ProviderProbe(CanonicalModel):
    """Safe bounded result of an explicitly requested provider probe."""

    provider: str = Field(min_length=1, max_length=128)
    capability: Capability
    status: Literal["available", "unavailable"]


SearchDomain: TypeAlias = Literal[
    "web",
    "news",
    "paper",
    "patent",
    "book",
    "code",
    "community",
    "wiki",
    "videos",
]


class SearchPageRequest(CanonicalModel):
    """Client paging input; the cursor remains opaque to the client."""

    limit: int = Field(ge=1, le=100)
    cursor: str | None = Field(default=None, min_length=1, max_length=2048)


class ClientRequestContext(CanonicalModel):
    """Client-supplied correlation subset without server-owned API state."""

    request_id: str | None = Field(default=None, min_length=1, max_length=128)
    trace_id: str | None = Field(default=None, min_length=1, max_length=128)


def _normalise_query(value: str) -> str:
    if not value.strip():
        raise ValueError("检索词不能为空")
    return value.strip()


SearchQuery = Annotated[str, Field(min_length=1, max_length=4096), AfterValidator(_normalise_query)]
SearchMatch = Literal["text", "doi", "rfc", "arxiv"]


class SearchFilters(CanonicalModel):
    """入口和来源适配器通用的筛选字段。"""

    year_from: StrictInt | None = Field(default=None, ge=1, le=9999)
    year_to: StrictInt | None = Field(default=None, ge=1, le=9999)
    language: str | None = Field(default=None, pattern="^[a-zA-Z]{2}$")
    open_access: StrictBool | None = None
    resource_type: str | None = Field(default=None, pattern="^[a-z][a-z0-9_-]{0,63}$")

    @field_validator("language")
    @classmethod
    def normalize_language(cls, value: str | None) -> str | None:
        return value.lower() if value else None

    @model_validator(mode="after")
    def _year_range_is_ordered(self) -> SearchFilters:
        if (
            self.year_from is not None
            and self.year_to is not None
            and self.year_from > self.year_to
        ):
            raise ValueError("year_from must not exceed year_to")
        return self


class SearchRequest(CanonicalModel):
    """Canonical Search use-case input."""

    query: SearchQuery
    match: SearchMatch = "text"
    domains: tuple[SearchDomain, ...] = Field(min_length=1)
    providers: tuple[ProviderRef, ...] | None = None
    page: SearchPageRequest | None = None
    filters: SearchFilters | None = None
    request_context: ClientRequestContext | None = None

    @model_validator(mode="after")
    def _unique_provider_ids(self) -> SearchRequest:
        if self.providers is not None and len({provider.id for provider in self.providers}) != len(
            self.providers
        ):
            raise ValueError("providers must not contain duplicate ids")
        return self


class SearchIdentifier(CanonicalModel):
    """A stable domain identifier such as DOI or OpenAlex ID."""

    scheme: str = Field(min_length=1, max_length=32, pattern=r"^[a-z][a-z0-9_.-]*$")
    value: str = Field(min_length=1, max_length=512)


class RepositoryMetadata(CanonicalModel):
    """代码仓库的公开字段。编程语言与文献的自然语言分开。"""

    stars: int | None = Field(default=None, ge=0)
    forks: int | None = Field(default=None, ge=0)
    programming_language: str | None = None
    updated_at: str | None = None
    license: str | None = None
    topics: tuple[str, ...] = ()
    archived: bool | None = None


class SearchMetadata(CanonicalModel):
    """可公开的来源属性。可选值缺失时保留未知，禁止透传原始响应。"""

    resource_type: str | None = Field(default=None, min_length=1, max_length=64)
    language: str | None = Field(default=None, min_length=2, max_length=35)
    open_access: bool | None = None
    citation_count: int | None = Field(default=None, ge=0)
    journal: str | None = None
    publisher: str | None = None
    published_date: str | None = None
    repository: RepositoryMetadata | None = None

    @field_validator("journal", "publisher", mode="before")
    @classmethod
    def clean_label(cls, value: object) -> str | None:
        return (value.strip()[:512] or None) if isinstance(value, str) else None

    @field_validator("published_date", mode="before")
    @classmethod
    def publication_precision(cls, value: object) -> str | None:
        """保留来源给出的年、月或日精度。只为校验补齐日期，缺少的月和日不对外输出。"""
        if isinstance(value, date):
            return value.isoformat()[:10]
        if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}(?:-[0-9]{2}){0,2}", value):
            return None
        try:
            date.fromisoformat((value + "-01-01")[:10])
        except ValueError:
            return None
        return value


class SearchAttributes(SearchMetadata):
    """来源适配器交给搜索模块的标准属性。"""

    year: int | None = Field(default=None, ge=0, le=9999)
    authors: tuple[str, ...] = ()
    identifiers: tuple[SearchIdentifier, ...] = ()

    @field_validator("authors")
    @classmethod
    def _authors_are_nonblank_and_unique(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        normalized = tuple(value.strip() for value in values)
        if any(not value for value in normalized) or len(set(normalized)) != len(normalized):
            raise ValueError("authors must be nonblank and unique")
        return normalized


class SearchItem(CanonicalModel):
    """One normalized Search result without provider-private payloads."""

    id: str = Field(min_length=1, max_length=512)
    title: str = Field(min_length=1, max_length=2048)
    url: AnyHttpUrl | None = None
    snippet: str | None = Field(default=None, max_length=20_000)
    rank: int | None = Field(default=None, ge=1)
    provenance: tuple[Provenance, ...] = Field(min_length=1)
    attributes: SearchAttributes | None = None
    field_sources: dict[str, str] = Field(default_factory=dict)
    citation_counts: dict[str, int] = Field(default_factory=dict)
    # 仅供旧版紧凑展示兜底，不参与论文去重或详细结果补全。
    legacy_year: int | None = Field(default=None, ge=0, le=9999, exclude=True)


class ProviderFailure(CanonicalModel):
    """A machine-readable provider failure retained in partial results."""

    provider: str = Field(min_length=1, max_length=128)
    code: CanonicalErrorCode


class SourceFailure(ProviderFailure):
    retry_after_seconds: float | None


class SearchMeta(CanonicalModel):
    """Provider outcome summary for Search results."""

    partial: bool = False
    requested: tuple[str, ...] = ()
    succeeded: tuple[str, ...] = ()
    failed: tuple[ProviderFailure, ...] = ()

    @model_validator(mode="after")
    def _provider_outcomes_are_consistent(self) -> SearchMeta:
        requested = set(self.requested)
        succeeded = set(self.succeeded)
        failed = {item.provider for item in self.failed}
        if any(len(values) != len(set(values)) for values in (self.requested, self.succeeded)):
            raise ValueError("provider outcome IDs must be unique")
        if len(failed) != len(self.failed) or succeeded.intersection(failed):
            raise ValueError("provider outcomes must be unique and disjoint")
        if requested and not succeeded.union(failed).issubset(requested):
            raise ValueError("provider outcomes must belong to requested providers")
        if self.partial != bool(failed):
            raise ValueError("partial must reflect failed provider outcomes")
        return self


class SearchPage(CanonicalModel):
    """Canonical Search page emitted by a Search provider or Core module."""

    items: tuple[SearchItem, ...]
    page: PageInfo
    meta: SearchMeta
    context: RequestContext
    incomplete_results: bool = Field(default=False, exclude=True)
    dropped_records: int = Field(default=0, ge=0, exclude=True)
    exclusions: dict[str, int] = Field(default_factory=dict, exclude=True)


LLMSearchStrategy: TypeAlias = Literal["single", "fanout", "first_success"]


FetchStrategy: TypeAlias = Literal["fallback", "fanout"]


class FetchContentOptions(CanonicalModel):
    """Bounded normalized-content extraction options."""

    max_code_points: int | None = Field(default=None, ge=1, le=1_000_000)


class FetchPolicyOptions(CanonicalModel):
    """Policy options that cannot disable server-side Fetch protections."""

    respect_robots: Literal[True] | None = None


class FetchRequest(CanonicalModel):
    """Canonical Fetch input; target validation does not replace SSRF controls."""

    targets: tuple[AnyHttpUrl, ...] = Field(min_length=1, max_length=20)
    providers: tuple[ProviderRef, ...] | None = None
    strategy: FetchStrategy | None = None
    content: FetchContentOptions | None = None
    policy: FetchPolicyOptions | None = None

    @model_validator(mode="after")
    def _unique_provider_ids(self) -> FetchRequest:
        if self.providers is not None and len({provider.id for provider in self.providers}) != len(
            self.providers
        ):
            raise ValueError("providers must not contain duplicate ids")
        return self


class FetchTargetRequest(CanonicalModel):
    """One policy-bounded target dispatched to a single FetchProvider."""

    target: AnyHttpUrl
    content: FetchContentOptions | None = None
    policy: FetchPolicyOptions | None = None


class ContentMetadata(CanonicalModel):
    """Safe normalized-content metadata for one Fetch result."""

    media_type: str = Field(min_length=1, max_length=128)
    charset: str | None = Field(default=None, min_length=1, max_length=64)
    retrieved_at: datetime | None = None
    truncated: bool
    content_length: int | None = Field(default=None, ge=0)
    quality: Literal["high", "low"] | None = None
    # 实际使用的出口级别（direct/impersonate/proxy/browser）；诊断用途
    egress: str | None = Field(default=None, min_length=1, max_length=32)
    format: Literal["markdown", "text", "html"] | None = None
    language: str | None = None
    author: str | None = None
    published_date: str | None = None
    site_name: str | None = None
    archived: bool = False
    archive_url: str | None = None
    archived_at: datetime | None = None


class FetchResult(CanonicalModel):
    """One per-target Fetch outcome, including its own provenance or safe error."""

    target: AnyHttpUrl
    final_url: AnyHttpUrl | None = None
    status: Literal["success", "failed", "blocked"]
    title: str | None = Field(default=None, max_length=2048)
    content: str | None = Field(default=None, max_length=1_000_000)
    content_metadata: ContentMetadata | None = None
    provenance: tuple[Provenance, ...] = Field(min_length=1)
    error: ErrorDetail | None = None

    @model_validator(mode="after")
    def _outcome_is_internally_consistent(self) -> FetchResult:
        if self.status == "success":
            if self.content is None or not self.content.strip() or self.content_metadata is None:
                raise ValueError("successful fetch requires non-empty content and metadata")
            if self.error is not None:
                raise ValueError("successful fetch cannot include an error")
            expected_quality = (
                "high"
                if len(self.content.strip()) >= 200 and not is_interstitial(self.content)
                else "low"
            )
            if self.content_metadata.quality != expected_quality:
                raise ValueError("content quality must match normalized content")
        else:
            if self.error is None:
                raise ValueError("failed or blocked fetch requires an item error")
            if self.content is not None or self.content_metadata is not None:
                raise ValueError("failed or blocked fetch cannot include normalized content")
        return self


class FetchMeta(CanonicalModel):
    """Batch-level Fetch outcome summary."""

    partial: bool = False


class FetchBatch(CanonicalModel):
    """Canonical Fetch batch emitted by a Fetch provider or Core module."""

    items: tuple[FetchResult, ...]
    meta: FetchMeta
    context: RequestContext


__all__ = [
    "Capability",
    "CanonicalErrorCode",
    "CanonicalModel",
    "ClientRequestContext",
    "ContentMetadata",
    "ErrorDetail",
    "ErrorResponse",
    "FetchBatch",
    "FetchContentOptions",
    "FetchMeta",
    "FetchPolicyOptions",
    "FetchRequest",
    "FetchResult",
    "FetchStrategy",
    "FetchTargetRequest",
    "PageInfo",
    "ProviderFailure",
    "ProviderProbe",
    "ProviderProvenance",
    "ProviderRef",
    "Provenance",
    "RepositoryMetadata",
    "RequestContext",
    "SearchDomain",
    "SearchAttributes",
    "SearchFilters",
    "SearchIdentifier",
    "SearchItem",
    "SearchMeta",
    "SearchMetadata",
    "SearchPage",
    "SearchPageRequest",
    "SearchQuery",
    "SearchRequest",
]
