"""Flat agent HTTP surface: POST /search, POST /fetch, GET /sources (SPEC 2.4).

Responses are flat JSON mirroring the compact projection: /search returns
``results[]`` and ``sources[]``; /fetch returns one bounded page with the
``next_start`` continuation token. Auth and rate limiting reuse the existing
user-credential dependencies unchanged.
"""

from __future__ import annotations

import math
from typing import Any, Annotated

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse
from pydantic import AnyHttpUrl, BaseModel, Field, StringConstraints, field_validator

from souwen.agent import AgentRuntime
from souwen.modules.fetch.application.reader import DEFAULT_MAX_CHARS
from souwen.modules.search.application.projection import project_search_page
from souwen.platform.provider_spi import ProviderError, ProviderErrorCode, SearchDomain
from souwen.server.auth import check_target_user_auth
from souwen.server.limiter import rate_limit_target_data

_ProviderId = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")]

_PROVIDER_ERROR_STATUS = {
    ProviderErrorCode.INVALID_REQUEST: 400,
    ProviderErrorCode.RATE_LIMITED: 429,
    ProviderErrorCode.DEADLINE_EXCEEDED: 504,
    ProviderErrorCode.POLICY_BLOCKED: 403,
    ProviderErrorCode.PAYLOAD_TOO_LARGE: 413,
    ProviderErrorCode.UNSUPPORTED_MEDIA_TYPE: 415,
}


class SearchPayload(BaseModel):
    query: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4096)]
    domain: SearchDomain = "web"
    diagnostics: bool = False
    limit: int = Field(default=8, ge=1, le=50)
    providers: list[_ProviderId] | None = Field(default=None, min_length=1, max_length=10)

    @field_validator("providers")
    @classmethod
    def distinct_providers(cls, value):
        if value and len(set(value)) != len(value):
            raise ValueError("Use each provider only once")
        return value


class FetchPayload(BaseModel):
    url: str = Field(min_length=11, max_length=2048)
    max_chars: int = Field(default=DEFAULT_MAX_CHARS, ge=1, le=200_000)
    start: int = Field(default=0, ge=0)
    provider: _ProviderId | None = None

    @field_validator("url")
    @classmethod
    def validate_url(cls, value: str) -> str:
        AnyHttpUrl(value)
        return value


def create_agent_api_router(
    runtime: AgentRuntime,
    *,
    require_user=check_target_user_auth,
    rate_limit=rate_limit_target_data,
) -> APIRouter:
    router = APIRouter(dependencies=[Depends(require_user), Depends(rate_limit)])

    @router.post("/search", operation_id="agentSearch")
    async def search(payload: SearchPayload) -> dict[str, Any]:
        providers = tuple(payload.providers) if payload.providers is not None else None
        details: dict[str, int | str] = {}
        try:
            if payload.diagnostics:
                run = await runtime.search_detailed(
                    payload.query, domain=payload.domain, limit=payload.limit, providers=providers
                )
                summary = project_search_page(run.page)
                details.update((row.provider, row.returned) for row in run.counts)
                details.update((item.provider, item.code) for item in run.page.meta.failed)
            else:
                summary = await runtime.search(
                    payload.query, domain=payload.domain, limit=payload.limit, providers=providers
                )
        except ProviderError as exc:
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

    @router.post("/fetch", operation_id="agentFetch")
    async def fetch(payload: FetchPayload) -> dict[str, Any]:
        try:
            page = await runtime.fetch(
                payload.url,
                max_chars=payload.max_chars,
                start=payload.start,
                provider=payload.provider,
            )
        except ProviderError as exc:
            raise _http_error(exc) from None
        return {
            "title": page.title,
            "url": page.url,
            "content": page.content,
            "total_chars": page.total_chars,
            "start": page.start,
            "next_start": page.next_start,
            **({"truncated": True} if page.truncated else {}),
            "egress": page.egress,
            "sources": list(page.sources),
        }

    @router.get("/sources", operation_id="agentSources")
    async def sources() -> dict[str, Any]:
        return {
            "sources": [
                {
                    "id": item.id,
                    "kind": item.kind,
                    "domain": item.domain,
                    "availability": item.availability,
                    "reason": item.reason,
                }
                for item in runtime.sources()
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
