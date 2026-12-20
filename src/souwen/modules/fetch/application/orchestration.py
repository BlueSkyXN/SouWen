"""Canonical Fetch batch orchestration through an injected Provider Manager port."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from typing import Protocol

from souwen.common_runtime.content import is_interstitial
from souwen.platform.provider_spi import (
    ErrorDetail,
    ExecutionContext,
    FetchBatch,
    FetchMeta,
    FetchRequest,
    FetchResult,
    FetchTargetRequest,
    ProviderError,
    ProviderErrorCode,
    Provenance,
    RequestContext,
)


BUILTIN_FETCH_ADAPTER_ID = "builtin-fetch"

# 正文短于这个长度时，静态抓取的结果不算可用；升级到 browser 级再试。
# 与冻结的体检通过线一致（scripts/census/queries.json: min_fetch_chars）。
_MIN_USABLE_BODY_CHARS = 500


def _body_may_improve(result: FetchResult) -> bool:
    """A successful static fetch whose body may still get better with rendering.

    Two cases: the shared quality gate already called it low, or the body is
    shorter than the usable threshold even though it cleared the 200-char
    quality bar (JS-shell remainder). Both should reach the browser level.
    """

    if result.content_metadata is None:
        return False
    if result.content_metadata.quality == "low":
        return True
    return len((result.content or "").strip()) < _MIN_USABLE_BODY_CHARS


def _body_rank(result: FetchResult) -> tuple[bool, int]:
    metadata = result.content_metadata
    return metadata is not None and metadata.quality == "high", len((result.content or "").strip())


@dataclass(frozen=True, slots=True)
class _TargetOutcome:
    result: FetchResult
    error: ProviderError | None = None


@dataclass(frozen=True, slots=True)
class _ProviderSelection:
    provider_id: str
    adapter_id: str


@dataclass(frozen=True, slots=True)
class SiteHandler:
    """One URL-matched handler that runs before the generic fetch (SPEC 4.1)."""

    provider_id: str
    adapter_id: str
    matches: Callable[[str], bool]


class FetchProviderManager(Protocol):
    async def execute(
        self,
        adapter_id: str,
        request: FetchTargetRequest,
        request_context: RequestContext,
        execution: ExecutionContext,
    ) -> FetchResult:
        """Execute one target through one selected Fetch adapter."""


class BrowserFetchExecutor(Protocol):
    async def fetch(
        self,
        request: FetchTargetRequest,
        request_context: RequestContext,
        execution: ExecutionContext,
    ) -> FetchResult:
        """Execute the browser fallback mode without selecting another business Provider."""


class FetchModuleService:
    """Execute canonical per-target fallback or explicit multi-provider fanout."""

    def __init__(
        self,
        manager: FetchProviderManager,
        configured_adapter_id: str = BUILTIN_FETCH_ADAPTER_ID,
        provider_adapter_ids: Mapping[str, str] | None = None,
        browser_executor: BrowserFetchExecutor | None = None,
        *,
        unavailable_adapters: frozenset[str] = frozenset(),
        provider_timeouts: Mapping[str, float] | None = None,
        site_handlers: tuple[SiteHandler, ...] = (),
        last_resort_providers: tuple[tuple[str, str], ...] = (),
    ) -> None:
        if not configured_adapter_id.strip():
            raise ValueError("configured_adapter_id must not be blank")
        self._manager = manager
        self._adapter_id = configured_adapter_id
        self._provider_adapter_ids = {
            configured_adapter_id: configured_adapter_id,
            **dict(provider_adapter_ids or {}),
        }
        if any(
            not provider_id.strip() or not adapter_id.strip()
            for provider_id, adapter_id in self._provider_adapter_ids.items()
        ):
            raise ValueError("provider and adapter IDs must not be blank")
        self._browser_executor = browser_executor
        self._unavailable_adapters = unavailable_adapters
        self._provider_timeouts = provider_timeouts or {}
        self._site_handlers = site_handlers
        self._last_resort = tuple(
            _ProviderSelection(provider_id, adapter_id)
            for provider_id, adapter_id in last_resort_providers
        )

    async def fetch(
        self,
        request: FetchRequest,
        context: RequestContext,
        execution: ExecutionContext,
    ) -> FetchBatch:
        execution.raise_if_cancelled_or_expired()
        selections = self._resolve_selections(request)
        if request.strategy == "fanout":
            outcomes = await asyncio.gather(
                *(
                    self._fetch_target(target, request, context, execution, selection)
                    for target in request.targets
                    for selection in selections
                )
            )
        else:
            outcomes = await asyncio.gather(
                *(
                    self._fetch_target_with_fallback(
                        target,
                        request,
                        context,
                        execution,
                        selections,
                    )
                    for target in request.targets
                )
            )
        items = [outcome.result for outcome in outcomes]
        execution.raise_if_cancelled_or_expired()
        if not any(item.status == "success" for item in items):
            raise _all_failed_error(outcomes)
        partial = any(
            item.status != "success"
            or item.content_metadata is None
            or item.content_metadata.quality == "low"
            for item in items
        )
        return FetchBatch(items=items, meta=FetchMeta(partial=partial), context=context)

    def _resolve_selections(self, request: FetchRequest) -> tuple[_ProviderSelection, ...]:
        if request.providers is None:
            return (_ProviderSelection(self._adapter_id, self._adapter_id),)
        selections: list[_ProviderSelection] = []
        for provider in request.providers:
            if provider.kind != "fetch":
                raise ProviderError(ProviderErrorCode.INVALID_REQUEST)
            adapter_id = self._provider_adapter_ids.get(provider.id, "")
            if not adapter_id:
                raise ProviderError(ProviderErrorCode.INVALID_REQUEST)
            selections.append(_ProviderSelection(provider.id, adapter_id))
        if not selections:
            raise ProviderError(ProviderErrorCode.INVALID_REQUEST)
        return tuple(selections)

    def _default_chain(self, target: str) -> tuple[_ProviderSelection, ...]:
        """Default per-target chain: matched site handlers → builtin → last resorts."""

        chain: list[_ProviderSelection] = []
        for handler in self._site_handlers:
            if handler.adapter_id not in self._unavailable_adapters and handler.matches(target):
                chain.append(_ProviderSelection(handler.provider_id, handler.adapter_id))
        builtin = _ProviderSelection(self._adapter_id, self._adapter_id)
        if self._adapter_id not in self._unavailable_adapters:
            chain.append(builtin)
        if not chain:
            # 没有可用的主抓取源时，返回本目标的失败，避免直接把 URL 发给存档服务。
            return (builtin,)
        chain.extend(s for s in self._last_resort if s.adapter_id not in self._unavailable_adapters)
        return tuple(chain)

    async def _fetch_target_with_fallback(
        self,
        target: object,
        request: FetchRequest,
        context: RequestContext,
        execution: ExecutionContext,
        selections: tuple[_ProviderSelection, ...],
    ) -> _TargetOutcome:
        provenance: list[Provenance] = []
        low_quality: _TargetOutcome | None = None
        last_outcome: _TargetOutcome | None = None
        chain = self._default_chain(str(target)) if request.providers is None else selections
        for selection in chain:
            if low_quality is not None and selection in self._last_resort:
                # SPEC 4.4：wayback/jina 只在页面不可达时兜底；已拿到低质量正文时不启用
                break
            execution.raise_if_cancelled_or_expired()
            outcome = await self._fetch_target(target, request, context, execution, selection)
            provenance.extend(outcome.result.provenance)
            result = outcome.result.model_copy(update={"provenance": tuple(provenance)})
            outcome = _TargetOutcome(result=result, error=outcome.error)
            last_outcome = outcome
            if outcome.error is not None and outcome.error.code in {
                ProviderErrorCode.INVALID_REQUEST,
                ProviderErrorCode.POLICY_BLOCKED,
                ProviderErrorCode.PAYLOAD_TOO_LARGE,
                ProviderErrorCode.UNSUPPORTED_MEDIA_TYPE,
            }:
                if low_quality is not None:
                    return _TargetOutcome(
                        result=low_quality.result.model_copy(
                            update={"provenance": tuple(provenance)}
                        )
                    )
                return outcome
            if result.status != "success":
                continue
            if result.content_metadata is None or result.content_metadata.quality != "low":
                return _TargetOutcome(result=result)
            if low_quality is None:
                low_quality = _TargetOutcome(result=result)

        if low_quality is not None:
            return _TargetOutcome(
                result=low_quality.result.model_copy(update={"provenance": tuple(provenance)})
            )
        if last_outcome is None:  # pragma: no cover - guarded by _resolve_selections.
            raise ProviderError(ProviderErrorCode.INVALID_REQUEST)
        return last_outcome

    async def _fetch_target(
        self,
        target: object,
        request: FetchRequest,
        context: RequestContext,
        execution: ExecutionContext,
        selection: _ProviderSelection,
    ) -> _TargetOutcome:
        adapter_id = selection.adapter_id
        target_request = FetchTargetRequest(
            target=target,
            content=request.content,
            policy=request.policy,
        )
        if adapter_id in self._unavailable_adapters:
            error = ProviderError(
                ProviderErrorCode.PROVIDER_UNAVAILABLE, provider_id=selection.provider_id
            )
            return _TargetOutcome(
                _failed_result(target_request, context, selection.provider_id, error), error
            )
        # 同一源的静态请求和浏览器渲染共用截止时间，后续源保留原请求的剩余预算。
        timeout = self._provider_timeouts.get(selection.provider_id)
        if (
            timeout is None
            and request.providers is None
            and request.strategy != "fanout"
            and adapter_id == self._adapter_id
            and any(p.adapter_id not in self._unavailable_adapters for p in self._last_resort)
        ):
            # 只在确有后备来源的默认链上预留时间。总截止时间和显式配置不变。
            remaining = execution.remaining_seconds
            timeout = remaining - min(8.0, remaining / 3)
        if timeout is not None:
            execution = replace(
                execution,
                deadline_monotonic=min(execution.deadline_monotonic, time.monotonic() + timeout),
            )
        try:
            attempt = self._manager.execute(adapter_id, target_request, context, execution)
            if timeout is None:
                builtin_result = await attempt
            else:
                builtin_result = await asyncio.wait_for(attempt, execution.remaining_seconds)
            builtin_error = None
        except asyncio.TimeoutError:
            builtin_error = ProviderError(
                ProviderErrorCode.DEADLINE_EXCEEDED, provider_id=selection.provider_id
            )
            builtin_result = _failed_result(
                target_request, context, selection.provider_id, builtin_error
            )
        except ProviderError as exc:
            builtin_error = exc
            builtin_result = _failed_result(target_request, context, selection.provider_id, exc)
        except Exception:
            builtin_error = ProviderError(ProviderErrorCode.PROVIDER_UNAVAILABLE)
            builtin_result = _failed_result(
                target_request,
                context,
                selection.provider_id,
                builtin_error,
            )

        if builtin_result.status == "success" and is_interstitial(
            builtin_result.content, builtin_result.title
        ):
            builtin_error = ProviderError(
                ProviderErrorCode.INVALID_UPSTREAM_RESPONSE, provider_id=selection.provider_id
            )
            builtin_result = _failed_result(
                target_request, context, selection.provider_id, builtin_error
            )

        if adapter_id != self._adapter_id or not self._should_try_browser(
            target_request, builtin_result
        ):
            return _TargetOutcome(builtin_result, builtin_error)
        try:
            # 给结果选优和返回留出余量，浏览器超时后仍可交付已有静态正文。
            remaining = execution.remaining_seconds - 0.05
            if remaining <= 0 or execution.cancelled:
                return _TargetOutcome(builtin_result, builtin_error)
            browser_result = await asyncio.wait_for(
                self._browser_executor.fetch(target_request, context, execution), timeout=remaining
            )
            if browser_result.status == "success" and is_interstitial(
                browser_result.content, browser_result.title
            ):
                raise ProviderError(ProviderErrorCode.INVALID_UPSTREAM_RESPONSE)
            browser_error = None
        except asyncio.TimeoutError:
            browser_error = ProviderError(ProviderErrorCode.DEADLINE_EXCEEDED)
            browser_result = _failed_result(
                target_request, context, selection.provider_id, browser_error
            )
        except ProviderError as exc:
            browser_error = exc
            browser_result = _failed_result(
                target_request,
                context,
                selection.provider_id,
                exc,
            )
        except Exception:
            browser_error = ProviderError(ProviderErrorCode.WORKER_UNAVAILABLE)
            browser_result = _failed_result(
                target_request,
                context,
                selection.provider_id,
                browser_error,
            )
        provenance = builtin_result.provenance + browser_result.provenance
        if builtin_result.status == "success" and (
            browser_result.status != "success"
            or _body_rank(builtin_result) > _body_rank(browser_result)
        ):
            return _TargetOutcome(builtin_result.model_copy(update={"provenance": provenance}))
        return _TargetOutcome(
            browser_result.model_copy(update={"provenance": provenance}),
            browser_error,
        )

    def _should_try_browser(
        self,
        request: FetchTargetRequest,
        result: FetchResult,
    ) -> bool:
        if self._browser_executor is None:
            return False
        if request.policy is not None and request.policy.respect_robots is True:
            return False
        if result.status == "success":
            if result.content_metadata is None:
                return False
            return _body_may_improve(result)
        return result.error is not None and result.error.code in {
            "provider_timeout",
            "provider_unavailable",
        }


def _failed_result(
    request: FetchTargetRequest,
    context: RequestContext,
    provider_id: str,
    error: ProviderError,
) -> FetchResult:
    code = _canonical_error_code(error.code)
    return FetchResult(
        target=request.target,
        final_url=None,
        status="blocked" if error.code is ProviderErrorCode.POLICY_BLOCKED else "failed",
        provenance=(Provenance(provider=provider_id, outcome="failed"),),
        error=ErrorDetail(
            code=code,
            message=_safe_error_message(code),
            retryable=error.retryable,
            request_id=context.request_id,
            provider=provider_id,
        ),
    )


def _canonical_error_code(code: ProviderErrorCode) -> str:
    return {
        ProviderErrorCode.INVALID_REQUEST: "invalid_request",
        ProviderErrorCode.CANCELLED: "provider_timeout",
        ProviderErrorCode.DEADLINE_EXCEEDED: "provider_timeout",
        ProviderErrorCode.RATE_LIMITED: "rate_limited",
        ProviderErrorCode.POLICY_BLOCKED: "policy_blocked",
        ProviderErrorCode.PAYLOAD_TOO_LARGE: "payload_too_large",
        ProviderErrorCode.UNSUPPORTED_MEDIA_TYPE: "unsupported_media_type",
        ProviderErrorCode.WORKER_UNAVAILABLE: "worker_unavailable",
        ProviderErrorCode.WORKER_NOT_READY: "worker_not_ready",
        ProviderErrorCode.WORKER_OVERLOADED: "worker_overloaded",
        ProviderErrorCode.WORKER_TIMEOUT: "worker_timeout",
        ProviderErrorCode.WORKER_PROTOCOL_MISMATCH: "worker_protocol_mismatch",
    }.get(code, "provider_unavailable")


def _safe_error_message(code: str) -> str:
    return {
        "invalid_request": "Fetch request is invalid",
        "provider_timeout": "Fetch provider timed out",
        "rate_limited": "Fetch provider was rate limited",
        "policy_blocked": "Fetch target was blocked by policy",
        "payload_too_large": "Fetch response exceeded the size limit",
        "unsupported_media_type": "Fetch response media type is unsupported",
        "worker_unavailable": "Browser Worker is unavailable",
        "worker_not_ready": "Browser Worker is not ready",
        "worker_overloaded": "Browser Worker is overloaded",
        "worker_timeout": "Browser Worker timed out",
        "worker_protocol_mismatch": "Browser Worker protocol does not match",
        "provider_unavailable": "Fetch provider is unavailable",
    }[code]


def _all_failed_error(outcomes: list[_TargetOutcome]) -> ProviderError:
    errors = [outcome.error for outcome in outcomes if outcome.error is not None]
    codes = {error.code for error in errors}
    provider_code = next(iter(codes)) if len(codes) == 1 else ProviderErrorCode.PROVIDER_UNAVAILABLE
    retry_after = None
    if provider_code is ProviderErrorCode.RATE_LIMITED:
        retry_values = [
            error.retry_after_seconds for error in errors if error.retry_after_seconds is not None
        ]
        retry_after = max(retry_values) if retry_values else None
    return ProviderError(
        provider_code,
        provider_id=(
            outcomes[0].result.provenance[-1].provider
            if len(outcomes) == 1 and outcomes[0].result.provenance
            else None
        ),
        retry_after_seconds=retry_after,
    )


__all__ = [
    "BUILTIN_FETCH_ADAPTER_ID",
    "BrowserFetchExecutor",
    "FetchModuleService",
    "FetchProviderManager",
]
