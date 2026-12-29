"""运行时客户端的响应/结果模型（搜索、论文、专利、网页、抓取）。"""

from __future__ import annotations

import re
from datetime import date, datetime, timezone
from typing import Any, Literal
from urllib.parse import unquote

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from souwen.platform.provider_spi import SearchIdentifier, SearchMetadata


def _coerce_date(value):
    """将 date、datetime 或 ISO 日期及时间戳转换成日期，缺失或无法解析时返回 None。"""
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        if "T" in text:
            text = text.split("T", 1)[0]
        try:
            return date.fromisoformat(text)
        except ValueError:
            return None
    return None


class Author(BaseModel):
    """论文作者及可选的机构和 ORCID。"""

    name: str
    affiliation: str | None = None
    orcid: str | None = None


class PaperResult(BaseModel):
    """论文来源的解析结果。raw 留在适配器内，缺失的作者属性和计数可为空。"""

    model_config = ConfigDict(extra="forbid")
    source: str
    title: str
    authors: list[Author] = Field(default_factory=list)
    abstract: str | None = None
    doi: str | None = None
    year: int | None = None
    publication_date: date | None = None
    journal: str | None = None
    venue: str | None = None
    citation_count: int | None = None
    open_access_url: str | None = None
    pdf_url: str | None = None
    source_url: str
    tldr: str | None = None  # Semantic Scholar TLDR
    raw: dict = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def _normalize_publication_date(cls, data):
        """旧客户端只读取完整日期。年月和年份按 Crossref 的约定留给搜索投影。"""
        if not isinstance(data, dict) or "publication_date" not in data:
            return data
        value = data["publication_date"]
        result = {**data, "publication_date": _coerce_date(value)}
        raw = data.get("raw", {})
        if isinstance(raw, dict) and isinstance(value, str) and len(value.strip()) in (4, 7):
            partial = SearchMetadata.publication_precision(value.strip())
            if partial:
                result["raw"] = {**raw, "publication_date_raw": partial}
        return result


def paper_date(paper: Any) -> date | str | None:
    return getattr(paper, "publication_date", None) or getattr(paper, "raw", {}).get(
        "publication_date_raw"
    )


def publication_parts(year: int | None, month: object, day: object = None) -> str | None:
    """按上游实际提供的连续日期分量生成年、年月或年月日。"""
    if not year:
        return None
    result = f"{year:04d}"
    part = str(month or "").strip().lower()
    months = "jan feb mar apr may jun jul aug sep oct nov dec".split()
    if part in months:
        part = str(months.index(part) + 1)
    if not re.fullmatch(r"[0-9]{1,2}", part):
        return result
    result += "-" + part.zfill(2)
    part = str(day or "").strip()
    if re.fullmatch(r"[0-9]{1,2}", part):
        result += "-" + part.zfill(2)
    return result


def decode_doi_link(value: str) -> str:
    """只解码解析器链接的路径。裸 DOI 中的百分号、问号和井号属于编号。"""
    if link := re.match(r"https?://(?:dx\.)?doi\.org/([^?#]*)", value, re.I):
        if re.search(r"%(?![0-9a-fA-F]{2})", link[1]):
            raise ValueError("DOI 链接的百分号编码无效")
        value = unquote(link[1], errors="strict")
        if not value.startswith("10.") or value != value.strip():
            raise ValueError("DOI 链接的路径无效")
    return value


def doi_url(doi: str) -> str:
    """从裸编号构造链接，先转义字面百分号，再转义查询串和片段分隔符。"""
    return "https://doi.org/" + doi.replace("%", "%25").replace("?", "%3F").replace("#", "%23")


def paper_doi(doi: object, *, max_length: int = 512) -> str | None:
    """识别裸 DOI、doi: 和 DOI 解析器链接，保留编号的原始大小写。"""
    if isinstance(doi, str):
        match = re.fullmatch(
            r"(?:doi:\s*|https?://(?:dx\.)?doi\.org/)?(10\.[0-9]{4,9}/[^\s\x00-\x1f\x7f]+)",
            doi.strip(),
            re.I,
        )
        if match and len(match[1]) <= max_length:
            return match[1]
    return None


def paper_identifiers(scheme: str, value: str, doi: object) -> tuple[SearchIdentifier, ...]:
    """保留原站主键。只有可识别的可选 DOI 才参与跨源去重。"""
    native = SearchIdentifier(scheme=scheme, value=value)
    if identifier := paper_doi(doi):
        return native, SearchIdentifier(scheme="doi", value=identifier)
    return (native,)


ResourceAccessStatus = Literal[
    "metadata_only",
    "preview",
    "borrow",
    "open_access",
    "public_domain",
    "restricted",
    "unknown",
]


class BookIdentifier(BaseModel):
    """A typed bibliographic identifier; schemes are never collapsed into one string."""

    model_config = ConfigDict(extra="forbid")

    scheme: Literal["isbn10", "isbn13", "lccn", "oclc", "olid", "doi", "source_record_id"]
    value: str

    @field_validator("value")
    @classmethod
    def _validate_value(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("book identifier value 不能为空")
        return normalized


class ResourceAccess(BaseModel):
    """Explicit access semantics for a catalog resource, without inferring download rights."""

    model_config = ConfigDict(extra="forbid")

    status: ResourceAccessStatus = "unknown"
    rights: str | None = None
    license_url: str | None = None
    region: str | None = None
    notes: str | None = None
    machine_download: bool | None = None


class ResourceLink(BaseModel):
    """A source-provided resource link, such as a cover or external catalog record.

    ``is_link_only`` records a source's file-link classification.  It is metadata,
    not a statement that SouWen has verified download access.
    """

    model_config = ConfigDict(extra="forbid")

    url: str
    relation: str
    label: str | None = None
    file_name: str | None = None
    size_bytes: int | None = Field(default=None, ge=0)
    media_type: str | None = None
    format: str | None = None
    is_link_only: bool | None = None
    source: str
    access: ResourceAccess = Field(default_factory=ResourceAccess)


class ResearchOutputIdentifier(BaseModel):
    """A source-declared identifier without collapsing its scheme or relation."""

    model_config = ConfigDict(extra="forbid")

    scheme: str
    value: str
    url: str | None = None


class ResearchContributor(BaseModel):
    """A creator or contributor with the role and affiliation supplied by a repository."""

    model_config = ConfigDict(extra="forbid")

    name: str
    given_name: str | None = None
    family_name: str | None = None
    name_type: str | None = None
    contributor_type: str | None = None
    affiliations: list[str] = Field(default_factory=list)
    identifiers: list[ResearchOutputIdentifier] = Field(default_factory=list)


class ResearchOutputDate(BaseModel):
    """A repository date retained as text because DataCite dates need not be ISO dates."""

    model_config = ConfigDict(extra="forbid")

    value: str
    date_type: str | None = None
    information: str | None = None


class ResearchOutputSubject(BaseModel):
    """A subject together with its optional vocabulary provenance."""

    model_config = ConfigDict(extra="forbid")

    subject: str
    scheme: str | None = None
    scheme_uri: str | None = None
    value_uri: str | None = None
    language: str | None = None
    classification_code: str | None = None


class ResearchOutputDescription(BaseModel):
    """A typed description; content may remain upstream HTML and is not rendered as trusted HTML."""

    model_config = ConfigDict(extra="forbid")

    value: str
    description_type: str | None = None
    language: str | None = None


class FundingReference(BaseModel):
    """Funding metadata with award provenance, independent from publication rights."""

    model_config = ConfigDict(extra="forbid")

    funder_name: str | None = None
    funder_identifier: str | None = None
    funder_identifier_type: str | None = None
    award_number: str | None = None
    award_uri: str | None = None
    award_title: str | None = None


class RightsStatement(BaseModel):
    """One repository-provided rights or license statement; it does not imply downloadable access."""

    model_config = ConfigDict(extra="forbid")

    rights: str | None = None
    rights_uri: str | None = None
    rights_identifier: str | None = None
    rights_identifier_scheme: str | None = None
    scheme_uri: str | None = None
    language: str | None = None


class RelatedIdentifier(BaseModel):
    """A typed relation to another record, retaining the source relation name."""

    model_config = ConfigDict(extra="forbid")

    value: str
    identifier_type: str | None = None
    relation_type: str | None = None
    resource_type_general: str | None = None
    related_metadata_scheme: str | None = None
    scheme_uri: str | None = None
    scheme_type: str | None = None
    relation_type_information: str | None = None


class ResearchOutputResult(BaseModel):
    """A normalized non-paper research output with type, rights and repository provenance intact."""

    model_config = ConfigDict(extra="forbid")

    source: str
    source_record_id: str
    title: str
    titles: list[str] = Field(default_factory=list)
    creators: list[ResearchContributor] = Field(default_factory=list)
    contributors: list[ResearchContributor] = Field(default_factory=list)
    publisher: str | None = None
    publication_year: int | None = None
    dates: list[ResearchOutputDate] = Field(default_factory=list)
    subjects: list[ResearchOutputSubject] = Field(default_factory=list)
    descriptions: list[ResearchOutputDescription] = Field(default_factory=list)
    funding_references: list[FundingReference] = Field(default_factory=list)
    resource_type_general: str | None = None
    resource_type: str | None = None
    rights_list: list[RightsStatement] = Field(default_factory=list)
    related_identifiers: list[RelatedIdentifier] = Field(default_factory=list)
    geo_locations: list[dict[str, Any]] = Field(default_factory=list)
    identifiers: list[ResearchOutputIdentifier] = Field(default_factory=list)
    language: str | None = None
    version: str | None = None
    landing_url: str | None = None
    content_urls: list[str] = Field(default_factory=list)
    resources: list[ResourceLink] = Field(default_factory=list)
    access: ResourceAccess = Field(default_factory=lambda: ResourceAccess(status="metadata_only"))
    source_url: str
    retrieved_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class BookEdition(BaseModel):
    """Bounded edition metadata attached to a work-level book record."""

    model_config = ConfigDict(extra="forbid")

    olid: str | None = None
    publishers: list[str] = Field(default_factory=list)
    publication_date: str | None = None
    formats: list[str] = Field(default_factory=list)
    languages: list[str] = Field(default_factory=list)
    page_count: int | None = None
    identifiers: list[BookIdentifier] = Field(default_factory=list)
    resources: list[ResourceLink] = Field(default_factory=list)


class BookAudioSection(BaseModel):
    """One bounded audiobook section with its upstream reader and audio-link metadata."""

    model_config = ConfigDict(extra="forbid")

    source_section_id: str
    section_number: int | None = None
    title: str | None = None
    readers: list[Author] = Field(default_factory=list)
    duration_seconds: int | None = Field(default=None, ge=0)
    resource: ResourceLink | None = None


class BookResult(BaseModel):
    """A work-level normalized book catalog record with explicit provenance and access state."""

    model_config = ConfigDict(extra="forbid")

    source: str
    source_record_id: str
    title: str
    authors: list[Author] = Field(default_factory=list)
    contributors: list[Author] = Field(default_factory=list)
    readers: list[Author] = Field(default_factory=list)
    languages: list[str] = Field(default_factory=list)
    subjects: list[str] = Field(default_factory=list)
    collections: list[str] = Field(default_factory=list)
    publishers: list[str] = Field(default_factory=list)
    funding: list[str] = Field(default_factory=list)
    first_publish_year: int | None = None
    copyright_year: int | None = None
    description: str | None = None
    identifiers: list[BookIdentifier] = Field(default_factory=list)
    editions: list[BookEdition] = Field(default_factory=list)
    audio_sections: list[BookAudioSection] = Field(default_factory=list)
    resources: list[ResourceLink] = Field(default_factory=list)
    access: ResourceAccess = Field(default_factory=lambda: ResourceAccess(status="metadata_only"))
    source_url: str
    retrieved_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class Applicant(BaseModel):
    """专利申请人或权利人。"""

    name: str
    country: str | None = None


class PatentResult(BaseModel):
    """专利来源的解析结果。公开号与申请号、申请日与公布日分别保留。"""

    model_config = ConfigDict(extra="forbid")
    source: str
    title: str
    patent_id: str  # 公开号 / 申请号
    application_number: str | None = None
    publication_date: date | None = None
    filing_date: date | None = None
    applicants: list[Applicant] = Field(default_factory=list)
    inventors: list[str] = Field(default_factory=list)
    abstract: str | None = None
    claims: str | None = None
    ipc_codes: list[str] = Field(default_factory=list)
    cpc_codes: list[str] = Field(default_factory=list)
    family_id: str | None = None
    legal_status: str | None = None
    pdf_url: str | None = None
    source_url: str
    raw: dict = Field(default_factory=dict)

    @field_validator("publication_date", "filing_date", mode="before")
    @classmethod
    def _normalize_dates(cls, value):
        return _coerce_date(value)


class WebSearchResult(BaseModel):
    """网页搜索记录。只有经过筛选的 metadata 可以进入统一结果。"""

    source: str
    title: str
    url: str
    snippet: str = ""
    engine: str  # 引擎标识: duckduckgo / yahoo / brave
    raw: dict = Field(default_factory=dict)
    metadata: SearchMetadata | None = None


class SearchResponse(BaseModel):
    """统一搜索响应"""

    model_config = ConfigDict(extra="forbid")
    query: str
    source: str
    total_results: int | None = None
    total_relation: Literal["eq", "gte", "estimate"] = "eq"
    incomplete_results: bool = Field(default=False, exclude=True)
    dropped_records: int = Field(default=0, ge=0, exclude=True)
    results: (
        list[PaperResult]
        | list[PatentResult]
        | list[BookResult]
        | list[ResearchOutputResult]
        | list[WebSearchResult]
    )
    page: int = 1
    per_page: int = 10


WebSearchResponse = SearchResponse  # 网页搜索使用相同的响应包装


# ── 内容抓取模型 (Fetch / Extract) ─────────────────────────


class FetchResult(BaseModel):
    """单个 URL 的内容抓取结果"""

    url: str
    final_url: str  # 重定向后的最终 URL（无重定向时与 url 相同）
    title: str = ""
    content: str = ""  # 提取的正文（优先 markdown）
    content_format: Literal["markdown", "text", "html"] = "markdown"
    content_truncated: bool = False  # 内容是否因 max_length 被截断
    next_start_index: int | None = None  # 续读起点（仅在截断时设置）
    source: str = ""  # 提供者标识: builtin / jina_reader / wayback
    snippet: str = ""  # 截断的摘要（前 500 字）
    published_date: str | None = None
    author: str | None = None
    error: str | None = None
    raw: dict = Field(default_factory=dict)


class FetchResponse(BaseModel):
    """内容抓取聚合响应"""

    model_config = ConfigDict(extra="forbid")
    urls: list[str]
    results: list[FetchResult]
    total: int = 0
    total_ok: int = 0
    total_failed: int = 0
    providers: list[str] = Field(default_factory=list)
    strategy: str = "fallback"
    provider: str | None = Field(
        default=None,
        description=(
            "Deprecated single-provider summary field. Use providers plus "
            "meta.selected_provider for per-URL attribution."
        ),
        json_schema_extra={
            "deprecated": True,
            "x-souwen-sunset": "2.1.0 GA",
        },
    )
    meta: dict = Field(default_factory=dict)

    @model_validator(mode="after")
    def _normalize_provider_fields(self) -> "FetchResponse":
        """Keep deprecated ``provider`` and canonical ``providers`` compatible."""
        if not self.providers and self.provider:
            self.providers = [self.provider]
        elif self.provider is None and len(self.providers) == 1:
            self.provider = self.providers[0]
        return self


class WaybackSnapshot(BaseModel):
    """Wayback Machine 单个历史快照记录（CDX 格式）"""

    model_config = ConfigDict(extra="allow")
    timestamp: str  # YYYYMMDDHHMMSS 格式
    url: str  # 原始 URL
    archive_url: str  # 快照 URL（web.archive.org/web/...）
    status_code: int = 200  # HTTP 状态码
    mime_type: str = ""  # MIME 类型
    digest: str = ""  # 内容摘要（SHA-1）
    length: int = 0  # 内容长度（字节）
    published_date: str | None = None  # 格式化后的日期 YYYY-MM-DD


class WaybackCDXResponse(BaseModel):
    """Wayback Machine CDX Server API 响应"""

    model_config = ConfigDict(extra="allow")
    url: str  # 查询的 URL
    snapshots: list[WaybackSnapshot] = Field(default_factory=list)
    total: int = 0  # 快照总数
    from_date: str | None = None  # 查询起始日期（YYYYMMDD）
    to_date: str | None = None  # 查询结束日期（YYYYMMDD）
    filter_status: list[int] | None = None  # 过滤的状态码
    filter_mime: str | None = None  # 过滤的 MIME 类型
    error: str | None = None


class WaybackAvailability(BaseModel):
    """Wayback Machine Availability API 响应（archive.org/wayback/available）"""

    model_config = ConfigDict(extra="allow")
    url: str  # 查询的目标 URL
    available: bool = False  # 是否有可用存档
    snapshot_url: str | None = None  # 最近快照 URL（web.archive.org/web/...）
    timestamp: str | None = None  # 快照时间戳（YYYYMMDDHHMMSS）
    published_date: str | None = None  # 格式化日期（YYYY-MM-DD）
    status_code: int | None = None  # 快照原始 HTTP 状态码
    error: str | None = None


class WaybackSaveResult(BaseModel):
    """Wayback Machine Save Page Now 触发存档结果"""

    model_config = ConfigDict(extra="allow")
    url: str  # 请求保存的目标 URL
    success: bool = False  # 是否成功触发存档
    snapshot_url: str | None = None  # 存档后的快照 URL
    timestamp: str | None = None  # 快照时间戳（YYYYMMDDHHMMSS）
    error: str | None = None
