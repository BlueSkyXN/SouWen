"""Canonical Search orchestration through injected Provider v2 ports.

Owner: Search Core. Inputs: canonical Search request/context/execution values.
Outputs: one canonical SearchPage or a safe typed ProviderError. Dependencies:
the Search Provider SPI only; concrete providers, legacy registry, and delivery
frameworks are intentionally outside this module.
"""

from __future__ import annotations

import asyncio
import math
import time
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Literal, Protocol

from souwen.platform.provider_spi import (
    ExecutionContext,
    ProviderError,
    ProviderErrorCode,
    ProviderFailure,
    ProviderRef,
    Provenance,
    RequestContext,
    SearchAttributes,
    SearchFilters,
    SearchItem,
    SearchMeta,
    SearchPage,
    SearchRequest,
    SourceFailure,
)


RRF_K = 60
DEFAULT_BATCH_SIZE = 3
DEFAULT_PROVIDER_TIMEOUT_SECONDS = 10.0
DEFAULT_FAILURES_BEFORE_DEMOTION = 3
DEFAULT_DEMOTION_SECONDS = 600.0
DEFAULT_REQUEST_BUDGET_SECONDS = 25.0


@dataclass(frozen=True, slots=True)
class SearchProviderSelection:
    """One selected search adapter and its YAML ordering priority."""

    provider: ProviderRef
    adapter_id: str
    yaml_priority: int

    def __post_init__(self) -> None:
        if self.provider.kind != "search":
            raise ValueError("Search provider selection must use kind='search'")
        if not self.adapter_id:
            raise ValueError("adapter_id must not be blank")


@dataclass(frozen=True, slots=True)
class ProviderCount:
    """单源去重前的本页条数，以及有依据时的检索命中总数。"""

    provider: str
    returned: int
    matched: int | None
    status: Literal["reported", "unknown", "unsupported"]
    relation: Literal["eq", "gte", "estimate"] | None = None


@dataclass(frozen=True, slots=True)
class SearchRun:
    """同一轮搜索的合并页和各源原始计数。"""

    page: SearchPage
    counts: tuple[ProviderCount, ...]
    unique_count: int | None = None
    cancelled: tuple[str, ...] = ()
    retry_after_seconds: dict[str, float] = field(default_factory=dict)
    attempted: tuple[str, ...] = ()
    incomplete_sources: tuple[str, ...] = ()
    dropped_records: dict[str, int] = field(default_factory=dict)
    exclusions: dict[str, dict[str, int]] = field(default_factory=dict)


class SearchProviderSelector(Protocol):
    """Resolve public provider refs to eligible adapter selections.

    The selector is the single boundary for the YAML domain/capability ordered
    default. ``select_default`` returns the whole ordered candidate list.
    """

    def select_default(self, request: SearchRequest) -> tuple[SearchProviderSelection, ...]:
        """Return every candidate for the domain, YAML priority first."""

    def select_explicit(
        self, providers: tuple[ProviderRef, ...]
    ) -> tuple[SearchProviderSelection, ...]:
        """Resolve only the caller's explicitly requested provider IDs."""


class OrderedSearchProviderSelector:
    """Immutable projection of YAML domain/capability provider priority."""

    def __init__(
        self,
        selections_by_domain: Mapping[str, tuple[SearchProviderSelection, ...]],
        *,
        explicit_selections: tuple[SearchProviderSelection, ...] = (),
    ) -> None:
        ordered: dict[str, tuple[SearchProviderSelection, ...]] = {}
        by_provider: dict[str, SearchProviderSelection] = {}
        for domain, selections in selections_by_domain.items():
            if not domain:
                raise ValueError("each Search domain must have at least one provider selection")
            if not selections:
                # 领域暂时没有可用源（体检判死且无候选）：跳过而非报错，P2 领域收敛会从 domain 取值里去掉
                continue
            ranked = tuple(
                selection
                for _index, selection in sorted(
                    enumerate(selections),
                    key=lambda item: (item[1].yaml_priority, item[0]),
                )
            )
            provider_ids = tuple(selection.provider.id for selection in ranked)
            if len(provider_ids) != len(set(provider_ids)):
                raise ValueError("provider selection IDs must be unique within a domain")
            ordered[domain] = ranked
            for selection in ranked:
                existing = by_provider.get(selection.provider.id)
                if existing is not None and existing != selection:
                    raise ValueError(
                        "a provider ID must resolve to one immutable adapter selection"
                    )
                by_provider[selection.provider.id] = selection
        explicit_ids = tuple(selection.provider.id for selection in explicit_selections)
        if len(explicit_ids) != len(set(explicit_ids)):
            raise ValueError("explicit-only provider selection IDs must be unique")
        for selection in explicit_selections:
            existing = by_provider.get(selection.provider.id)
            if existing is not None and existing != selection:
                raise ValueError("a provider ID must resolve to one immutable adapter selection")
            by_provider[selection.provider.id] = selection
        self._by_domain = ordered
        self._by_provider = by_provider

    def select_default(self, request: SearchRequest) -> tuple[SearchProviderSelection, ...]:
        if len(request.domains) != 1:
            raise ProviderError(ProviderErrorCode.INVALID_REQUEST)
        selections = self._by_domain.get(request.domains[0], ())
        if not selections:
            raise ProviderError(ProviderErrorCode.PROVIDER_UNAVAILABLE)
        return selections

    def select_explicit(
        self, providers: tuple[ProviderRef, ...]
    ) -> tuple[SearchProviderSelection, ...]:
        selections: list[SearchProviderSelection] = []
        for provider in providers:
            selection = self._by_provider.get(provider.id)
            if selection is None or provider.kind != "search":
                raise ProviderError(ProviderErrorCode.PROVIDER_UNAVAILABLE)
            selections.append(selection)
        return tuple(selections)


class SearchProviderManager(Protocol):
    """Minimal manager port used by Search Core; concrete construction stays Platform-owned."""

    async def execute(
        self,
        adapter_id: str,
        request: SearchRequest,
        request_context: RequestContext,
        execution: ExecutionContext,
    ) -> SearchPage:
        """Call the selected adapter solely through the Provider Manager."""


@dataclass(slots=True)
class _Aggregate:
    item: SearchItem
    score: float
    yaml_priority: int
    local_rank: int
    canonical_id: str
    provenance: list[Provenance] = field(default_factory=list)
    duplicates: list[SearchItem] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class _ProviderOutcome:
    selection: SearchProviderSelection
    page: SearchPage | None = None
    error: ProviderError | None = None


class SearchModuleService:
    """Concrete canonical SearchModule implementing primary selection and explicit fanout."""

    def __init__(
        self,
        manager: SearchProviderManager,
        selector: SearchProviderSelector,
        *,
        reported_totals: frozenset[str] = frozenset(),
        provider_timeout: float = DEFAULT_PROVIDER_TIMEOUT_SECONDS,
        request_budget: float = DEFAULT_REQUEST_BUDGET_SECONDS,
        provider_timeouts: Mapping[str, float] | None = None,
        demote_after: int = DEFAULT_FAILURES_BEFORE_DEMOTION,
        demote_seconds: float = DEFAULT_DEMOTION_SECONDS,
    ) -> None:
        self._manager = manager
        self._reported_totals = reported_totals
        self._selector = selector
        self._provider_timeout = provider_timeout
        self._provider_timeouts = provider_timeouts or {}
        self._request_budget = request_budget
        self._demote_after = demote_after
        self._demote_seconds = demote_seconds
        self._consecutive_failures: dict[str, int] = {}
        self._demoted_until: dict[str, float] = {}
        self._retry_at: dict[str, float] = {}

    async def search(
        self,
        request: SearchRequest,
        context: RequestContext,
        execution: ExecutionContext,
    ) -> SearchPage:
        return (await self.search_with_counts(request, context, execution)).page

    async def search_with_counts(
        self,
        request: SearchRequest,
        context: RequestContext,
        execution: ExecutionContext,
    ) -> SearchRun:
        """保留合并前的计数。未声明上游总数字段的源可能仅返回本页条数。"""

        execution.raise_if_cancelled_or_expired()
        selections = self._select(request)
        outcomes: list[_ProviderOutcome] = []
        cancelled: list[str] = []
        attempted: list[str] = []
        # 降级源排在健康源后面，仍共用每批的三个并发名额。
        if request.providers is not None:
            batches = [selections]
            ready_count = len(selections)
        else:
            now = time.monotonic()
            ready = [s for s in selections if self._demoted_until.get(s.provider.id, 0) <= now]
            deferred = [s for s in selections if self._demoted_until.get(s.provider.id, 0) > now]
            ordered = tuple(ready + deferred)
            ready_count = len(ready)
            batches = [
                ordered[i : i + DEFAULT_BATCH_SIZE]
                for i in range(0, len(ordered), DEFAULT_BATCH_SIZE)
            ]
        batched = len(batches) > 1
        wanted = request.page.limit if request.page is not None else 8
        deadline = min(time.monotonic() + self._request_budget, execution.deadline_monotonic)
        unrun: list[SearchProviderSelection] = []
        for index, batch in enumerate(batches):
            if time.monotonic() >= deadline:
                unrun.extend(selection for later in batches[index:] for selection in later)
                break
            execution.raise_if_cancelled_or_expired()
            current, stopped = await self._run_batch(
                batch,
                request,
                context,
                execution,
                deadline,
                outcomes,
                ready_count - index * DEFAULT_BATCH_SIZE,
                attempted,
            )
            outcomes.extend(current)
            cancelled.extend(stopped)
            self._remember(current)
            # 是否继续下一批按去重后的唯一结果数判断：多个源返回同一 URL/标题
            # 时原始条目数会虚高，按原始条数提前停止会留下不足 limit 的结果。
            got = len(_aggregate_items(_successful_pages(outcomes))) if batched else 0
            if not batched or got >= wanted:
                break
        outcomes.extend(
            _ProviderOutcome(
                selection=selection,
                error=ProviderError(ProviderErrorCode.DEADLINE_EXCEEDED),
            )
            for selection in unrun
        )

        successes: list[tuple[SearchProviderSelection, SearchPage]] = []
        failures: list[ProviderFailure] = []
        errors: list[ProviderError] = []
        for outcome in outcomes:
            if outcome.page is not None:
                successes.append((outcome.selection, outcome.page))
                continue
            error = outcome.error or ProviderError(ProviderErrorCode.PROVIDER_UNAVAILABLE)
            errors.append(error)
            failures.append(
                ProviderFailure(
                    provider=outcome.selection.provider.id,
                    code=_canonical_failure_code(error.code),
                )
            )

        if not successes:
            raise _all_fail_error(errors, failures)

        merged_items = _merge_items(successes)
        items = merged_items[:wanted]
        first_page = successes[0][1].page
        # A provider cursor is meaningful only for that provider. Explicit
        # fanout deliberately does not expose one provider's continuation as a
        # canonical multi-provider cursor.
        page = (
            first_page
            if len(successes) == 1
            else first_page.model_copy(
                update={"next_cursor": None, "total": None, "total_relation": None}
            )
        )
        merged = SearchPage(
            items=items,
            page=page,
            meta=SearchMeta(
                partial=bool(failures),
                requested=tuple(selection.provider.id for selection in selections),
                succeeded=tuple(selection.provider.id for selection, _page in successes),
                failed=tuple(failures),
            ),
            context=context,
        )

        counts: list[ProviderCount] = []
        for selection, result in successes:
            provider = selection.provider.id
            if provider in self._reported_totals:
                matched = result.page.total
                status = "reported" if matched is not None else "unknown"
            else:
                matched, status = None, "unsupported"
            relation = (result.page.total_relation or "eq") if matched is not None else None
            counts.append(ProviderCount(provider, len(result.items), matched, status, relation))
        retry_after = {
            failure.provider: error.retry_after_seconds
            for failure, error in zip(failures, errors, strict=True)
            if error.retry_after_seconds is not None and math.isfinite(error.retry_after_seconds)
        }
        return SearchRun(
            merged,
            tuple(counts),
            len(merged_items),
            tuple(cancelled),
            retry_after,
            tuple(attempted),
            tuple(s.provider.id for s, p in successes if p.incomplete_results),
            {s.provider.id: p.dropped_records for s, p in successes if p.dropped_records},
            {s.provider.id: p.exclusions for s, p in successes if p.exclusions},
        )

    async def _run_batch(
        self,
        batch: tuple[SearchProviderSelection, ...],
        request: SearchRequest,
        context: RequestContext,
        execution: ExecutionContext,
        deadline: float,
        previous: list[_ProviderOutcome],
        ready_count: int,
        attempted: list[str],
    ) -> tuple[list[_ProviderOutcome], tuple[str, ...]]:
        """每个源独立计时，超时或上层取消时回收全部未完成任务。"""

        async def run(selection: SearchProviderSelection) -> _ProviderOutcome:
            remaining = self._retry_at.get(selection.provider.id, 0.0) - time.monotonic()
            if remaining > 0:
                return _ProviderOutcome(
                    selection,
                    error=ProviderError(
                        ProviderErrorCode.RATE_LIMITED,
                        provider_id=selection.provider.id,
                        retry_after_seconds=remaining,
                    ),
                )
            timeout = self._provider_timeouts.get(selection.provider.id, self._provider_timeout)
            attempted.append(selection.provider.id)
            try:
                return await asyncio.wait_for(
                    self._execute_selection(selection, request, context, execution), timeout
                )
            except asyncio.TimeoutError:
                return _ProviderOutcome(
                    selection, error=ProviderError(ProviderErrorCode.DEADLINE_EXCEEDED)
                )

        # 同批既有健康源又有降级源时，先给健康源一秒独占时间。提前收齐则
        # 取消补查，健康源挂起时也不必等它超时才开始第二个十秒的等待。
        initial = ready_count if 0 < ready_count < len(batch) else len(batch)
        reserve = batch[initial:]
        launch_at = time.monotonic() + min(1.0, self._provider_timeout / 3)
        tasks = [asyncio.create_task(run(selection)) for selection in batch[:initial]]
        pending = set(tasks)
        wanted = request.page.limit if request.page else 8
        satisfied = False
        try:
            while pending or reserve:
                now = time.monotonic()
                if reserve and (not pending or now >= launch_at):
                    if now >= deadline:
                        break
                    for selection in reserve:
                        task = asyncio.create_task(run(selection))
                        tasks.append(task)
                        pending.add(task)
                    reserve = ()
                until = min(launch_at, deadline) if reserve else deadline
                done, pending = await asyncio.wait(
                    pending,
                    timeout=max(0.0, until - time.monotonic()),
                    return_when=asyncio.FIRST_COMPLETED,
                )
                if not done and time.monotonic() >= deadline:
                    break
                if (pending or reserve) and request.providers is None:
                    finished = [
                        task.result() for task in tasks if task.done() and not task.cancelled()
                    ]
                    if len(_aggregate_items(_successful_pages(previous + finished))) >= wanted:
                        satisfied = True
                        reserve = ()
                        deadline = min(deadline, time.monotonic() + 0.5)
        finally:
            for task in tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        # 因结果已足够而取消的任务，与根本未启动的后续候选及超时失败分开报告。
        cancelled = tuple(
            batch[index].provider.id
            for index, task in enumerate(tasks)
            if satisfied and task in pending
        )
        results = [
            _ProviderOutcome(selection, error=ProviderError(ProviderErrorCode.DEADLINE_EXCEEDED))
            if task.cancelled() or task in pending
            else task.result()
            for selection, task in zip(batch[: len(tasks)], tasks, strict=True)
            if not (satisfied and task in pending)
        ] + [
            _ProviderOutcome(selection, error=ProviderError(ProviderErrorCode.DEADLINE_EXCEEDED))
            for selection in reserve
        ]
        return results, cancelled

    async def _execute_selection(
        self,
        selection: SearchProviderSelection,
        request: SearchRequest,
        context: RequestContext,
        execution: ExecutionContext,
    ) -> _ProviderOutcome:
        execution.raise_if_cancelled_or_expired()
        try:
            page = await self._manager.execute(selection.adapter_id, request, context, execution)
            if request.filters:
                page = _filter_page(page, request.filters)
        except ProviderError as error:
            delay = error.retry_after_seconds
            if error.code is ProviderErrorCode.RATE_LIMITED and delay and math.isfinite(delay):
                # 从收到响应起计时，其他源仍在执行时也要遵守这次限流。
                key = selection.provider.id
                self._retry_at[key] = max(self._retry_at.get(key, 0), time.monotonic() + delay)
            return _ProviderOutcome(selection=selection, error=error)
        except Exception:
            # Platform diagnostics remain Platform-owned; Core exposes only a safe outcome.
            return _ProviderOutcome(
                selection=selection,
                error=ProviderError(ProviderErrorCode.PROVIDER_UNAVAILABLE),
            )
        return _ProviderOutcome(selection=selection, page=page)

    def _remember(self, outcomes: list[_ProviderOutcome]) -> None:
        now = time.monotonic()
        for outcome in outcomes:
            provider_id = outcome.selection.provider.id
            if outcome.page is not None:
                if not outcome.page.items:
                    continue
                self._consecutive_failures.pop(provider_id, None)
                self._demoted_until.pop(provider_id, None)
                continue
            if outcome.error is not None and outcome.error.code is ProviderErrorCode.RATE_LIMITED:
                continue
            failures = self._consecutive_failures.get(provider_id, 0) + 1
            self._consecutive_failures[provider_id] = failures
            if failures >= self._demote_after:
                self._demoted_until[provider_id] = now + self._demote_seconds
                self._consecutive_failures[provider_id] = 0

    def _select(self, request: SearchRequest) -> tuple[SearchProviderSelection, ...]:
        if request.providers is None:
            try:
                selections = self._selector.select_default(request)
            except ProviderError:
                raise
            except Exception as exc:
                raise ProviderError(ProviderErrorCode.PROVIDER_UNAVAILABLE) from exc
            if not selections:
                raise ProviderError(ProviderErrorCode.PROVIDER_UNAVAILABLE)
            return selections

        try:
            selections = self._selector.select_explicit(request.providers)
        except ProviderError:
            raise
        except Exception as exc:
            raise ProviderError(ProviderErrorCode.PROVIDER_UNAVAILABLE) from exc
        expected = tuple(provider.id for provider in request.providers)
        selected = tuple(selection.provider.id for selection in selections)
        if len(selections) != len(expected) or set(selected) != set(expected):
            raise ProviderError(ProviderErrorCode.PROVIDER_UNAVAILABLE)
        return selections


def _filter_page(page: SearchPage, filters: SearchFilters) -> SearchPage:
    """先核验各来源的记录，避免其他来源补齐字段后看起来符合筛选。"""
    kept = []
    excluded: Counter[str] = Counter()
    for item in page.items:
        attrs = item.attributes or SearchAttributes()
        conditions = (
            (filters.year_from, attrs.year, lambda x, y: x >= y),
            (filters.year_to, attrs.year, lambda x, y: x <= y),
            (filters.language, attrs.language, lambda x, y: x.lower() == y),
            (filters.open_access, attrs.open_access, lambda x, y: x == y),
            (filters.resource_type, attrs.resource_type, lambda x, y: x == y),
        )
        unknown = False
        for expected, actual, accepts in conditions:
            if expected is None:
                continue
            if actual is None:
                unknown = True
            elif not accepts(actual, expected):
                excluded["filter_mismatch"] += 1
                break
        else:
            if unknown:
                excluded["filter_unverified"] += 1
            else:
                kept.append(item)
    return page.model_copy(update={"items": tuple(kept), "exclusions": dict(excluded)})


def _successful_pages(
    outcomes: list[_ProviderOutcome],
) -> list[tuple[SearchProviderSelection, SearchPage]]:
    """Provider pages that succeeded, in the order the providers ran."""

    return [(outcome.selection, outcome.page) for outcome in outcomes if outcome.page is not None]


def _aggregate_items(
    pages: list[tuple[SearchProviderSelection, SearchPage]],
) -> list[_Aggregate]:
    aggregates: list[_Aggregate] = []
    for selection, page in pages:
        for position, item in enumerate(page.items, start=1):
            local_rank = item.rank if item.rank is not None else position
            aggregate = next(
                (candidate for candidate in aggregates if _same_result(candidate.item, item)), None
            )
            contribution = 1 / (RRF_K + local_rank)
            if aggregate is None:
                aggregates.append(
                    _Aggregate(
                        item=item,
                        score=contribution,
                        yaml_priority=selection.yaml_priority,
                        local_rank=local_rank,
                        canonical_id=item.id,
                        provenance=list(item.provenance),
                    )
                )
                continue
            # 首条记录缺少 DOI 时也保留后续补齐的标识符，避免第三条跨 DOI 误合并。
            if item.attributes and item.attributes.identifiers:
                attrs = aggregate.item.attributes or SearchAttributes()
                merged = tuple(dict.fromkeys((*attrs.identifiers, *item.attributes.identifiers)))
                aggregate.item = aggregate.item.model_copy(
                    update={"attributes": attrs.model_copy(update={"identifiers": merged})}
                )
            aggregate.duplicates.append(item)
            aggregate.score += contribution
            aggregate.yaml_priority = min(aggregate.yaml_priority, selection.yaml_priority)
            aggregate.local_rank = min(aggregate.local_rank, local_rank)
            aggregate.provenance = _merge_provenance(aggregate.provenance, item.provenance)

    return aggregates


def _complete_item(aggregate: _Aggregate, rank: int) -> SearchItem:
    """先确认同一条记录，再按选源顺序补缺。补来的年份、作者不得改变后续去重。"""
    first = aggregate.item
    attrs = first.attributes
    snippet, url = first.snippet, first.url
    supplied: dict[str, str] = {}
    citations: dict[str, int] = {}
    for item in (first, *aggregate.duplicates):
        provider = next((p.provider for p in item.provenance if p.outcome == "success"), None)
        if not provider:
            continue
        if url is None and item.url is not None:
            url = item.url
            supplied["url"] = provider
        if not (snippet or "").strip() and (item.snippet or "").strip():
            snippet = item.snippet
            supplied["snippet"] = provider
        other = item.attributes
        if other is None:
            continue
        if other.citation_count is not None:
            citations.setdefault(provider, other.citation_count)
        if item is first:
            continue
        attrs = attrs or SearchAttributes()
        year = attrs.year if attrs.year is not None else other.year
        published = attrs.published_date or other.published_date
        conflict = year is not None and published and int(published[:4]) != year
        updates = {}
        for name in SearchAttributes.model_fields:
            if name == "identifiers" or (conflict and name in {"year", "published_date"}):
                continue
            value, candidate = getattr(attrs, name), getattr(other, name)
            # 引用量 0 和非开放获取 False 均为有效观测，作者列表取完整的一组。
            if value in (None, (), "") and candidate not in (None, (), ""):
                updates[name] = candidate
                supplied[name] = provider
        if updates:
            attrs = attrs.model_copy(update=updates)
    return first.model_copy(
        update={
            "rank": rank,
            "provenance": tuple(aggregate.provenance),
            "url": url,
            "snippet": snippet,
            "attributes": attrs,
            "field_sources": supplied,
            "citation_counts": citations,
        }
    )


def _merge_items(
    pages: list[tuple[SearchProviderSelection, SearchPage]],
) -> tuple[SearchItem, ...]:
    ordered = sorted(
        _aggregate_items(pages),
        key=lambda aggregate: (
            -aggregate.score,
            aggregate.yaml_priority,
            aggregate.local_rank,
            aggregate.canonical_id,
        ),
    )
    return tuple(_complete_item(aggregate, index) for index, aggregate in enumerate(ordered, 1))


def _same_result(left: SearchItem, right: SearchItem) -> bool:
    """Apply the approved stable-ID, URL, then normalized title/year deduplication order."""

    left_identifiers = _stable_identifiers(left)
    right_identifiers = _stable_identifiers(right)
    # DOI 冲突优先于相同题名、年份和期刊落地链接。
    left_dois = {value for scheme, value in left_identifiers if scheme == "doi"}
    right_dois = {value for scheme, value in right_identifiers if scheme == "doi"}
    if left_dois and right_dois:
        return bool(left_dois & right_dois)
    if left_identifiers & right_identifiers:
        return True
    if left.url is not None and right.url is not None and str(left.url) == str(right.url):
        return True
    if left.url and right.url and not (left.attributes and left.attributes.year):
        return False
    if (
        left.attributes
        and right.attributes
        and left.attributes.authors
        and right.attributes.authors
    ):
        if left.attributes.authors[0].casefold() != right.attributes.authors[0].casefold():
            return False
    return _normalized_title_year(left) == _normalized_title_year(right)


def _stable_identifiers(item: SearchItem) -> frozenset[tuple[str, str]]:
    if item.attributes is None:
        return frozenset()
    return frozenset(
        (identifier.scheme.casefold(), identifier.value.strip().casefold())
        for identifier in item.attributes.identifiers
    )


def _normalized_title_year(item: SearchItem) -> tuple[str, int | None]:
    year = item.attributes.year if item.attributes is not None else None
    normalized_title = " ".join(item.title.casefold().split())
    return normalized_title, year


def _merge_provenance(
    current: list[Provenance], incoming: tuple[Provenance, ...]
) -> list[Provenance]:
    seen = {(item.provider, item.attempt, item.outcome, item.retrieved_at) for item in current}
    for item in incoming:
        key = (item.provider, item.attempt, item.outcome, item.retrieved_at)
        if key not in seen:
            current.append(item)
            seen.add(key)
    return current


def _canonical_failure_code(code: ProviderErrorCode) -> str:
    return {
        ProviderErrorCode.INVALID_REQUEST: "invalid_request",
        ProviderErrorCode.INVALID_CONFIG: "provider_unavailable",
        ProviderErrorCode.CANCELLED: "provider_timeout",
        ProviderErrorCode.DEADLINE_EXCEEDED: "provider_timeout",
        ProviderErrorCode.RATE_LIMITED: "rate_limited",
        ProviderErrorCode.PROVIDER_UNAVAILABLE: "provider_unavailable",
        ProviderErrorCode.INVALID_UPSTREAM_RESPONSE: "provider_unavailable",
        ProviderErrorCode.POLICY_BLOCKED: "policy_blocked",
    }.get(code, "provider_unavailable")


def _all_fail_error(errors: list[ProviderError], failures: list[ProviderFailure]) -> ProviderError:
    # 单源失败时其 code 与 provider_id 已足够描述，无需再带失败列表。
    if len(errors) == 1:
        error = errors[0]
        if not error.provider_id and failures:
            return ProviderError(
                error.code,
                provider_id=failures[0].provider,
                retry_after_seconds=error.retry_after_seconds,
            )
        return error
    # 混合失败时整次请求没有统一等待时间，各限流源仍保留自己的值。
    failures = [
        SourceFailure(**failure.model_dump(), retry_after_seconds=wait)
        if (wait := error.retry_after_seconds) is not None and math.isfinite(wait)
        else failure
        for error, failure in zip(errors, failures, strict=True)
    ]
    if errors and all(error.code is ProviderErrorCode.RATE_LIMITED for error in errors):
        retry_values = [
            error.retry_after_seconds for error in errors if error.retry_after_seconds is not None
        ]
        return ProviderError(
            ProviderErrorCode.RATE_LIMITED,
            retry_after_seconds=max(retry_values) if retry_values else None,
            failures=tuple(failures),
        )
    if errors and all(error.code is ProviderErrorCode.POLICY_BLOCKED for error in errors):
        return ProviderError(ProviderErrorCode.POLICY_BLOCKED, failures=tuple(failures))
    if errors and all(
        error.code in {ProviderErrorCode.CANCELLED, ProviderErrorCode.DEADLINE_EXCEEDED}
        for error in errors
    ):
        return ProviderError(ProviderErrorCode.DEADLINE_EXCEEDED, failures=tuple(failures))
    return ProviderError(ProviderErrorCode.PROVIDER_UNAVAILABLE, failures=tuple(failures))


__all__ = [
    "RRF_K",
    "OrderedSearchProviderSelector",
    "SearchModuleService",
    "SearchProviderManager",
    "SearchProviderSelection",
    "SearchProviderSelector",
]
