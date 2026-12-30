"""保留原有紧凑响应。detailed 使用与原生 SDK 和 CLI 一致的公开模型。"""

from __future__ import annotations

import logging
import math
import time
from hashlib import sha256
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import Field, StrictBool, TypeAdapter, model_validator
from typing_extensions import NotRequired, TypedDict

from souwen.agent import AgentRuntime, AgentSourceStatus
from souwen.common_runtime.observability.request_context import FetchStages, fetch_stages
from souwen.inputs import FetchInput, SearchInput
from souwen.modules.search.application.projection import project_search_page
from souwen.platform.provider_spi import ProviderError, ProviderErrorCode
from souwen.results import ErrorInfo, FetchResult, PageContent, SearchResult
from souwen.results import fetch_page, fetch_result, search_result, search_run
from souwen.server.auth import check_target_user_auth
from souwen.server.limiter import rate_limit_target_data
from souwen.server.schemas import ErrorResponse

_PROVIDER_ERROR_STATUS = {
    ProviderErrorCode.INVALID_REQUEST: 400,
    ProviderErrorCode.RATE_LIMITED: 429,
    ProviderErrorCode.DEADLINE_EXCEEDED: 504,
    ProviderErrorCode.POLICY_BLOCKED: 403,
    ProviderErrorCode.PAYLOAD_TOO_LARGE: 413,
    ProviderErrorCode.UNSUPPORTED_MEDIA_TYPE: 415,
}
_TRY_INT = TypeAdapter(Annotated[int | str, Field(union_mode="left_to_right")])
_TRY_BOOL = TypeAdapter(Annotated[bool | str, Field(union_mode="left_to_right")])
# 跨入口参数和已知错拼保留原键交给模型报错，不能当作宿主上下文丢弃。
_OPTIONS = {k.replace("_", "") for k in (*SearchInput.model_fields, *FetchInput.model_fields)}
_OPTIONS.update({"detailed", "diagnostics", "signal", "cursor", "filter", "filters"})
_OPTIONS.update({"detaled", "yearform", "maxchar"})


def _compact_input(cls, data: Any) -> Any:
    if isinstance(data, dict) and data.get("detailed", False) is False:
        data = data.copy()
        for k in data.keys() - cls.model_fields.keys():
            if isinstance(k, str) and k.replace("_", "").replace("-", "").lower() not in _OPTIONS:
                del data[k]
        for key in ("limit", "max_chars", "start", "diagnostics"):
            if key in cls.model_fields and isinstance(value := data.get(key), str):
                data[key] = (_TRY_BOOL if key == "diagnostics" else _TRY_INT).validate_python(value)
    return data


class SearchPayload(SearchInput):
    _compat = model_validator(mode="before")(_compact_input)
    diagnostics: StrictBool = Field(False, description="为紧凑结果增加逐源条数或错误码。")
    detailed: StrictBool = Field(False, description="返回详细结果，与 diagnostics 二选一。")

    @model_validator(mode="after")
    def check_output(self) -> SearchPayload:
        if self.detailed and self.diagnostics:
            raise ValueError("详细结果已含逐源统计，请只选 detailed 或 diagnostics")
        return self


class FetchPayload(FetchInput):
    _compat = model_validator(mode="before")(_compact_input)
    detailed: StrictBool = Field(False, description="同时返回提取质量、正文来源、缓存状态和消息。")


class CompactItem(TypedDict):
    title: str
    url: str | None
    snippet: str | None
    year: NotRequired[int]
    authors: NotRequired[list[str]]


class CompactSearch(TypedDict):
    results: list[CompactItem]
    sources: list[str]
    partial: bool
    provider_outcomes: NotRequired[dict[str, int | str]]


class CompactFetch(TypedDict):
    title: str | None
    url: str
    content: str
    total_chars: int
    start: int
    next_start: int | None
    truncated: NotRequired[Literal[True]]
    egress: str
    sources: list[str]


class SourceSummary(TypedDict):
    id: str
    kind: str
    domain: str | None
    availability: str
    reason: str


class CompactSources(TypedDict):
    sources: list[SourceSummary]


class DetailedSources(TypedDict):
    sources: list[AgentSourceStatus]
    returned: int


class DetailedError(ErrorInfo):
    detail: str


class DiagnosticError(TypedDict):
    error: str
    provider_outcomes: dict[str, int | str]


def _error_schemas(*, search: bool = False, sources: bool = False) -> dict[int, dict[str, Any]]:
    errors: dict[int, dict[str, Any]] = {
        401: {"model": ErrorResponse, "description": "需要有效的服务凭据。"},
        422: {
            "model": ErrorResponse if sources else DetailedError | ErrorResponse,
            "description": "请求参数未通过校验。",
        },
        429: {
            "model": ErrorResponse,
            "description": "请求频率过高。有等待时间时请按 Retry-After 重试。",
            "headers": {"Retry-After": {"schema": {"type": "integer", "minimum": 1}}},
        },
    }
    if sources:
        return errors
    upstream = DetailedError | ErrorResponse
    if search:
        upstream = upstream | DiagnosticError
    for status in (*_PROVIDER_ERROR_STATUS.values(), 502):
        errors.setdefault(status, {})["model"] = upstream
    errors[413]["description"] = "来源响应超过可读取的大小。"
    return errors


def _detailed_error(exc: ProviderError) -> JSONResponse:
    response = _http_error(exc)
    info = DetailedError(detail=response.detail, **ErrorInfo.from_error(exc).model_dump())
    return JSONResponse(
        info.model_dump(mode="json"), status_code=response.status_code, headers=response.headers
    )


def create_agent_api_router(
    runtime: AgentRuntime,
    *,
    require_user=check_target_user_auth,
    rate_limit=rate_limit_target_data,
) -> APIRouter:
    router = APIRouter(dependencies=[Depends(require_user), Depends(rate_limit)])

    @router.post(
        "/search",
        operation_id="agentSearch",
        response_model=SearchResult | CompactSearch,
        responses=_error_schemas(search=True),
    )
    async def search(payload: SearchPayload):
        """紧凑模式兼容 limit、diagnostics 的旧字符串写法并忽略宿主上下文。detailed 包含去重前后条数、逐源命中量、失败与未完成的候选。"""
        details: dict[str, int | str] = {}
        try:
            if payload.detailed:
                return await search_result(runtime, payload)
            if payload.diagnostics or payload.filters:
                run = await search_run(runtime, payload)
                summary = project_search_page(run.page)
                details.update((row.provider, row.returned) for row in run.counts)
                details.update((item.provider, item.code) for item in run.page.meta.failed)
            else:
                summary = await runtime.search(
                    payload.query,
                    domain=payload.domain,
                    limit=payload.limit,
                    providers=payload.providers,
                )
        except ProviderError as exc:
            if payload.detailed:
                return _detailed_error(exc)
            response = _http_error(exc)
            if not payload.diagnostics:
                raise response from None
            details.update((item.provider, item.code) for item in exc.failures)
            if exc.provider_id:
                details[exc.provider_id] = exc.code.value
            return JSONResponse(
                {"error": exc.code.value, "provider_outcomes": details},
                status_code=response.status_code,
                headers=response.headers,
            )
        results = [
            {
                "title": item.title,
                "url": item.url,
                "snippet": item.snippet,
                **({"year": item.year} if item.year is not None else {}),
                **({"authors": list(item.authors)} if item.authors else {}),
            }
            for item in summary.results
        ]
        return {
            "results": results,
            "sources": list(summary.sources),
            "partial": summary.partial,
            **({"provider_outcomes": details} if payload.diagnostics else {}),
        }

    @router.post(
        "/fetch",
        operation_id="agentFetch",
        response_model=FetchResult | CompactFetch,
        responses=_error_schemas(),
    )
    async def fetch(payload: FetchPayload, request: Request):
        """紧凑模式兼容 start、max_chars 的旧字符串写法并忽略宿主上下文。detailed 还说明提取质量、存档时间和截断原因。"""
        probe = not payload.detailed and request.headers.get("user-agent") == "SouWen-Census/1"
        stages: FetchStages | None = {"archive": 0} if probe else None
        token = fetch_stages.set(stages)
        started = time.monotonic() if probe else 0.0
        try:
            if payload.detailed:
                return await fetch_result(runtime, payload)
            page = await fetch_page(runtime, payload)
        except ProviderError as exc:
            if payload.detailed:
                return _detailed_error(exc)
            error = _http_error(exc)
            if stages is not None:
                # 沿用存档阶段记录的键和采集格式。0 表示没有观测到该阶段的 HTTP 响应。
                rejection = stages.get("rejection")
                suffix = f"_{rejection[1]}" if rejection and rejection[0] == exc.provider_id else ""
                logging.getLogger(__name__).info(
                    "archive_fetch key=%s stage=fetch result=%d_%s_static%d_browser%d_archive%d%s ms=%d",
                    sha256(payload.url.encode()).hexdigest()[:12],
                    error.status_code,
                    exc.code.value,
                    stages.get("static", 0),
                    stages.get("browser", 0),
                    stages["archive"],
                    suffix,
                    (time.monotonic() - started) * 1000,
                )
            raise error from None
        finally:
            fetch_stages.reset(token)
        return PageContent.from_page(page).model_dump(
            exclude=set() if page.truncated else {"truncated"}
        )

    @router.get(
        "/sources",
        operation_id="agentSources",
        response_model=DetailedSources | CompactSources,
        responses=_error_schemas(sources=True),
    )
    async def sources(detailed: bool = False) -> dict[str, Any]:
        """只看配置。detailed 还列出每个来源的统计和筛选能力。"""
        items = runtime.sources()
        if detailed:
            return {"sources": list(items), "returned": len(items)}
        return {
            "sources": [
                {
                    "id": item.id,
                    "kind": item.kind,
                    "domain": item.domain,
                    "availability": item.availability,
                    "reason": item.reason,
                }
                for item in items
            ]
        }

    return router


def _http_error(exc: ProviderError) -> HTTPException:
    status = _PROVIDER_ERROR_STATUS.get(exc.code, 502)
    detail = exc.code.value
    if exc.provider_id:
        detail = f"{exc.provider_id}: {detail}"
    headers = None
    if (
        status == 429
        and exc.retry_after_seconds is not None
        and math.isfinite(exc.retry_after_seconds)
    ):
        headers = {"Retry-After": str(max(1, math.ceil(exc.retry_after_seconds)))}
    return HTTPException(status_code=status, detail=detail, headers=headers)


__all__ = ["create_agent_api_router"]
