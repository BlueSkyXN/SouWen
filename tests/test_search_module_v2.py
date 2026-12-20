"""Deterministic Search Module v2 orchestration conformance tests."""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field

import pytest

from souwen.modules.search.api import SearchModuleService
from souwen.modules.search.application import (
    OrderedSearchProviderSelector,
    SearchProviderSelection,
)
from souwen.platform.provider_spi import (
    ExecutionContext,
    PageInfo,
    ProviderError,
    ProviderErrorCode,
    ProviderFailure,
    ProviderRef,
    Provenance,
    RequestContext,
    SearchAttributes,
    SearchIdentifier,
    SearchItem,
    SearchMeta,
    SearchPage,
    SearchPageRequest,
    SearchRequest,
)


def _context() -> RequestContext:
    return RequestContext(request_id="search-module-test")


def _execution() -> ExecutionContext:
    return ExecutionContext.with_timeout(30)


def _provider(provider_id: str) -> ProviderRef:
    return ProviderRef(id=provider_id, kind="search")


def _selection(provider_id: str, *, priority: int = 10) -> SearchProviderSelection:
    return SearchProviderSelection(
        provider=_provider(provider_id),
        adapter_id=f"{provider_id}-adapter",
        yaml_priority=priority,
    )


def _item(
    item_id: str,
    *,
    title: str | None = None,
    rank: int = 1,
    provider: str = "openalex",
    url: str | None = None,
    doi: str | None = None,
    year: int | None = None,
) -> SearchItem:
    identifiers = (SearchIdentifier(scheme="doi", value=doi),) if doi is not None else ()
    return SearchItem(
        id=item_id,
        title=title or item_id,
        rank=rank,
        url=url,
        provenance=(Provenance(provider=provider, outcome="success"),),
        attributes=SearchAttributes(identifiers=identifiers, year=year),
    )


def _page(context: RequestContext, *items: SearchItem) -> SearchPage:
    return SearchPage(
        items=items,
        page=PageInfo(limit=10),
        meta=SearchMeta(),
        context=context,
    )


@dataclass
class _Selector:
    default: tuple[SearchProviderSelection, ...]
    explicit: tuple[SearchProviderSelection, ...] = ()
    default_calls: int = 0
    explicit_calls: int = 0

    def select_default(self, request: SearchRequest) -> tuple[SearchProviderSelection, ...]:
        self.default_calls += 1
        return self.default

    def select_explicit(
        self, providers: tuple[ProviderRef, ...]
    ) -> tuple[SearchProviderSelection, ...]:
        self.explicit_calls += 1
        return self.explicit


@dataclass
class _Manager:
    outcomes: dict[str, SearchPage | BaseException]
    calls: list[str] = field(default_factory=list)

    async def execute(self, adapter_id, request, context, execution):  # noqa: ANN001
        self.calls.append(adapter_id)
        outcome = self.outcomes[adapter_id]
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


@pytest.mark.asyncio
async def test_default_search_falls_through_when_the_first_provider_fails() -> None:
    context = _context()
    first = _selection("bing", priority=1)
    second = _selection("yahoo", priority=2)
    selector = _Selector(default=(first, second))
    manager = _Manager(
        {
            first.adapter_id: ProviderError(ProviderErrorCode.PROVIDER_UNAVAILABLE),
            second.adapter_id: _page(context, _item("yahoo:1", provider="yahoo")),
        }
    )
    service = SearchModuleService(manager, selector)

    result = await service.search(
        SearchRequest(query="query", domains=("web",)), context, _execution()
    )

    assert manager.calls == [first.adapter_id, second.adapter_id]
    assert result.meta.succeeded == ("yahoo",)
    assert result.meta.failed == (
        ProviderFailure(provider="bing", code=ProviderErrorCode.PROVIDER_UNAVAILABLE),
    )
    assert result.items[0].id == "yahoo:1"


@pytest.mark.asyncio
async def test_default_search_times_out_a_hung_provider_and_keeps_the_next() -> None:
    context = _context()
    hung = _selection("bing", priority=1)
    later = _selection("yahoo", priority=2)

    class _HangingManager:
        def __init__(self) -> None:
            self.calls: list[str] = []

        async def execute(self, adapter_id, request, request_context, execution):  # noqa: ANN001
            self.calls.append(adapter_id)
            if adapter_id == hung.adapter_id:
                await asyncio.Event().wait()
            return _page(context, _item("yahoo:1", provider="yahoo"))

    manager = _HangingManager()
    result = await SearchModuleService(
        manager, _Selector(default=(hung, later)), provider_timeout=0.05
    ).search(SearchRequest(query="query", domains=("web",)), context, _execution())

    assert manager.calls == [hung.adapter_id, later.adapter_id]
    assert result.items[0].id == "yahoo:1"
    assert result.meta.failed == (ProviderFailure(provider="bing", code="provider_timeout"),)


@pytest.mark.asyncio
async def test_three_consecutive_failures_demote_a_provider_for_the_next_search() -> None:
    context = _context()
    failing = _selection("bing", priority=1)
    spare = _selection("yahoo", priority=2)
    manager = _Manager(
        {
            failing.adapter_id: ProviderError(ProviderErrorCode.PROVIDER_UNAVAILABLE),
            spare.adapter_id: _page(context, _item("yahoo:1", provider="yahoo")),
        }
    )
    service = SearchModuleService(manager, _Selector(default=(failing, spare)))
    request = SearchRequest(query="query", domains=("web",))

    for _ in range(3):
        manager.calls.clear()
        await service.search(request, context, _execution())
        assert manager.calls[0] == failing.adapter_id

    manager.calls.clear()
    result = await service.search(request, context, _execution())

    assert manager.calls == [spare.adapter_id, failing.adapter_id]
    assert result.items[0].id == "yahoo:1"


@pytest.mark.asyncio
async def test_request_budget_returns_the_first_batch_and_marks_the_rest_incomplete(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = {"now": 0.0}
    monkeypatch.setattr(
        "souwen.modules.search.application.orchestration.time.monotonic",
        lambda: clock["now"],
    )
    context = _context()
    selections = tuple(
        _selection(name, priority=index) for index, name in enumerate("abcd", start=1)
    )
    pages = {
        selection.adapter_id: _page(
            context, _item(f"{selection.provider.id}:1", provider=selection.provider.id)
        )
        for selection in selections[:3]
    }

    class _AdvancingManager(_Manager):
        async def execute(self, adapter_id, request, request_context, execution):  # noqa: ANN001
            clock["now"] = 2.0
            return await super().execute(adapter_id, request, request_context, execution)

    manager = _AdvancingManager(pages)
    result = await SearchModuleService(
        manager, _Selector(default=selections), request_budget=1.0
    ).search(SearchRequest(query="query", domains=("web",)), context, _execution())

    assert manager.calls == [selection.adapter_id for selection in selections[:3]]
    assert result.items
    assert result.meta.partial is True
    assert result.meta.failed == (ProviderFailure(provider="d", code="provider_timeout"),)


@pytest.mark.asyncio
async def test_absent_providers_selects_exactly_one_yaml_primary() -> None:
    context = _context()
    primary = _selection("openalex", priority=3)
    selector = _Selector(default=(primary,))
    manager = _Manager({primary.adapter_id: _page(context, _item("openalex:1"))})
    service = SearchModuleService(manager, selector)

    result = await service.search(
        SearchRequest(query="query", domains=("paper",)), context, _execution()
    )

    assert selector.default_calls == 1
    assert selector.explicit_calls == 0
    assert manager.calls == [primary.adapter_id]
    assert result.meta == SearchMeta(requested=("openalex",), succeeded=("openalex",))


def test_ordered_selector_projects_yaml_priority_and_explicit_identity() -> None:
    lower = _selection("lower", priority=20)
    primary = _selection("primary", priority=1)
    selector = OrderedSearchProviderSelector({"paper": (lower, primary)})

    assert selector.select_default(SearchRequest(query="query", domains=("paper",))) == (
        primary,
        lower,
    )
    assert selector.select_explicit((_provider("lower"), _provider("primary"))) == (
        lower,
        primary,
    )
    with pytest.raises(ProviderError) as multi_domain:
        selector.select_default(SearchRequest(query="query", domains=("paper", "web")))
    assert multi_domain.value.code is ProviderErrorCode.INVALID_REQUEST


@pytest.mark.asyncio
async def test_explicit_single_provider_never_fans_out() -> None:
    context = _context()
    selected = _selection("openalex")
    selector = _Selector(default=(), explicit=(selected,))
    manager = _Manager({selected.adapter_id: _page(context, _item("openalex:1"))})
    service = SearchModuleService(manager, selector)

    request = SearchRequest(query="query", domains=("paper",), providers=(_provider("openalex"),))
    await service.search(request, context, _execution())

    assert selector.default_calls == 0
    assert selector.explicit_calls == 1
    assert manager.calls == [selected.adapter_id]


@pytest.mark.asyncio
async def test_explicit_multiple_providers_uses_rrf_and_merges_provenance() -> None:
    context = _context()
    first = _selection("first", priority=10)
    second = _selection("second", priority=1)
    selector = _Selector(default=(), explicit=(first, second))
    manager = _Manager(
        {
            first.adapter_id: _page(
                context,
                _item("first-doi", title="Shared", provider="first", rank=1, doi="10.1/shared"),
                _item("first-only", provider="first", rank=2),
            ),
            second.adapter_id: _page(
                context,
                _item(
                    "second-doi", title="Different", provider="second", rank=2, doi="10.1/shared"
                ),
                _item("second-only", provider="second", rank=1),
            ),
        }
    )
    service = SearchModuleService(manager, selector)
    request = SearchRequest(
        query="query",
        domains=("paper",),
        providers=(_provider("first"), _provider("second")),
    )

    result = await service.search(request, context, _execution())

    assert manager.calls == [first.adapter_id, second.adapter_id]
    assert [item.id for item in result.items] == ["first-doi", "second-only", "first-only"]
    assert [entry.provider for entry in result.items[0].provenance] == ["first", "second"]
    assert result.meta == SearchMeta(
        requested=("first", "second"),
        succeeded=("first", "second"),
    )


@pytest.mark.asyncio
async def test_ties_use_yaml_priority_then_provider_local_rank_then_canonical_id() -> None:
    context = _context()
    high_priority = _selection("higher-priority", priority=1)
    low_priority = _selection("lower-priority", priority=9)
    selector = _Selector(default=(), explicit=(low_priority, high_priority))
    manager = _Manager(
        {
            low_priority.adapter_id: _page(
                context, _item("zeta", rank=1, provider="lower-priority")
            ),
            high_priority.adapter_id: _page(
                context, _item("beta", rank=1, provider="higher-priority")
            ),
        }
    )
    service = SearchModuleService(manager, selector)
    request = SearchRequest(
        query="query",
        domains=("paper",),
        providers=(_provider("lower-priority"), _provider("higher-priority")),
    )

    result = await service.search(request, context, _execution())

    assert [item.id for item in result.items] == ["beta", "zeta"]

    same_priority = _Selector(default=(), explicit=(low_priority, _selection("other", priority=9)))
    same_priority_manager = _Manager(
        {
            low_priority.adapter_id: _page(
                context, _item("zeta", rank=1, provider="lower-priority")
            ),
            "other-adapter": _page(context, _item("alpha", rank=1, provider="other")),
        }
    )
    canonical_result = await SearchModuleService(same_priority_manager, same_priority).search(
        SearchRequest(
            query="query",
            domains=("paper",),
            providers=(_provider("lower-priority"), _provider("other")),
        ),
        context,
        _execution(),
    )
    assert [item.id for item in canonical_result.items] == ["alpha", "zeta"]


@pytest.mark.asyncio
async def test_url_and_normalized_title_year_are_deduplication_fallbacks() -> None:
    context = _context()
    first = _selection("first")
    second = _selection("second")
    selector = _Selector(default=(), explicit=(first, second))
    manager = _Manager(
        {
            first.adapter_id: _page(
                context,
                _item("url-one", provider="first", url="https://example.com/same"),
                _item(
                    "title-one",
                    title=" A  normalized title ",
                    provider="first",
                    rank=2,
                    year=2024,
                ),
            ),
            second.adapter_id: _page(
                context,
                _item("url-two", provider="second", url="https://example.com/same"),
                _item(
                    "title-two",
                    title="a normalized title",
                    provider="second",
                    rank=2,
                    year=2024,
                ),
            ),
        }
    )
    request = SearchRequest(
        query="query",
        domains=("paper",),
        providers=(_provider("first"), _provider("second")),
    )

    result = await SearchModuleService(manager, selector).search(request, context, _execution())

    assert [item.id for item in result.items] == ["url-one", "title-one"]
    assert all(len(item.provenance) == 2 for item in result.items)


@pytest.mark.asyncio
async def test_any_success_returns_partial_page_with_safe_failed_provider_details() -> None:
    context = _context()
    healthy = _selection("healthy")
    failed = _selection("failed")
    selector = _Selector(default=(), explicit=(healthy, failed))
    manager = _Manager(
        {
            healthy.adapter_id: _page(context, _item("healthy-item", provider="healthy")),
            failed.adapter_id: ProviderError(ProviderErrorCode.DEADLINE_EXCEEDED),
        }
    )
    request = SearchRequest(
        query="query",
        domains=("paper",),
        providers=(_provider("healthy"), _provider("failed")),
    )

    result = await SearchModuleService(manager, selector).search(request, context, _execution())

    assert result.meta == SearchMeta(
        partial=True,
        requested=("healthy", "failed"),
        succeeded=("healthy",),
        failed=(ProviderFailure(provider="failed", code="provider_timeout"),),
    )


@pytest.mark.asyncio
async def test_explicit_multi_provider_dispatch_is_concurrent() -> None:
    context = _context()
    first = _selection("first")
    second = _selection("second")
    both_started = asyncio.Event()

    class ConcurrentManager:
        def __init__(self) -> None:
            self.started = 0

        async def execute(self, adapter_id, request, request_context, execution):  # noqa: ANN001
            self.started += 1
            if self.started == 2:
                both_started.set()
            await asyncio.wait_for(both_started.wait(), timeout=0.5)
            return _page(context, _item(adapter_id, provider=adapter_id))

    manager = ConcurrentManager()
    request = SearchRequest(
        query="query",
        domains=("paper",),
        providers=(_provider("first"), _provider("second")),
    )

    result = await SearchModuleService(
        manager, _Selector(default=(), explicit=(first, second))
    ).search(request, context, _execution())

    assert manager.started == 2
    assert len(result.items) == 2


@pytest.mark.asyncio
async def test_all_failures_raise_typed_canonical_provider_error() -> None:
    context = _context()
    first = _selection("first")
    second = _selection("second")
    manager = _Manager(
        {
            first.adapter_id: ProviderError(ProviderErrorCode.PROVIDER_UNAVAILABLE),
            second.adapter_id: ProviderError(ProviderErrorCode.INVALID_UPSTREAM_RESPONSE),
        }
    )
    request = SearchRequest(
        query="query",
        domains=("paper",),
        providers=(_provider("first"), _provider("second")),
    )

    with pytest.raises(ProviderError) as exc_info:
        await SearchModuleService(manager, _Selector(default=(), explicit=(first, second))).search(
            request, context, _execution()
        )
    assert exc_info.value.code is ProviderErrorCode.PROVIDER_UNAVAILABLE

    timeout_manager = _Manager(
        {
            first.adapter_id: ProviderError(ProviderErrorCode.DEADLINE_EXCEEDED),
            second.adapter_id: ProviderError(ProviderErrorCode.DEADLINE_EXCEEDED),
        }
    )
    with pytest.raises(ProviderError) as timeout_error:
        await SearchModuleService(
            timeout_manager, _Selector(default=(), explicit=(first, second))
        ).search(request, context, _execution())
    assert timeout_error.value.code is ProviderErrorCode.DEADLINE_EXCEEDED


@pytest.mark.asyncio
async def test_single_provider_failure_preserves_public_retry_metadata() -> None:
    context = _context()
    primary = _selection("crossref")
    upstream = ProviderError(
        ProviderErrorCode.RATE_LIMITED,
        provider_id="crossref",
        retry_after_seconds=17,
    )
    manager = _Manager({primary.adapter_id: upstream})

    with pytest.raises(ProviderError) as caught:
        await SearchModuleService(manager, _Selector(default=(primary,))).search(
            SearchRequest(query="query", domains=("paper",)),
            context,
            _execution(),
        )

    assert caught.value.code is ProviderErrorCode.RATE_LIMITED
    assert caught.value.provider_id == "crossref"
    assert caught.value.retry_after_seconds == 17


@pytest.mark.asyncio
async def test_empty_default_and_cancel_stop_before_manager_call() -> None:
    context = _context()
    first = _selection("first")
    manager = _Manager({first.adapter_id: _page(context, _item("first:1", provider="first"))})

    with pytest.raises(ProviderError) as selection_error:
        await SearchModuleService(manager, _Selector(default=())).search(
            SearchRequest(query="query", domains=("paper",)), context, _execution()
        )
    assert selection_error.value.code is ProviderErrorCode.PROVIDER_UNAVAILABLE
    assert manager.calls == []

    cancel_event = asyncio.Event()
    cancel_event.set()
    with pytest.raises(ProviderError) as cancelled:
        await SearchModuleService(manager, _Selector(default=(first,))).search(
            SearchRequest(query="query", domains=("paper",)),
            context,
            ExecutionContext.with_timeout(30, cancel_event=cancel_event),
        )
    assert cancelled.value.code is ProviderErrorCode.CANCELLED
    assert manager.calls == []

    with pytest.raises(ProviderError) as expired:
        await SearchModuleService(manager, _Selector(default=(first,))).search(
            SearchRequest(query="query", domains=("paper",)),
            context,
            ExecutionContext(deadline_monotonic=time.monotonic() - 1),
        )
    assert expired.value.code is ProviderErrorCode.DEADLINE_EXCEEDED
    assert manager.calls == []


# --- limit 是最终返回条数的上限，批次推进按去重后的数量判断（NEXT-SEARCH-LIMIT）---


def _limited_request(limit: int, providers: tuple[ProviderRef, ...] | None = None) -> SearchRequest:
    return SearchRequest(
        query="query",
        domains=("web",),
        page=SearchPageRequest(limit=limit),
        providers=providers,
    )


@pytest.mark.asyncio
async def test_merged_results_are_truncated_to_the_requested_limit() -> None:
    """三个源各 3 条不同结果、limit=3：返回排序后的前 3 条，而不是 9 条。"""
    context = _context()
    selections = tuple(_selection(f"p{index}", priority=index) for index in range(1, 4))
    manager = _Manager(
        {
            selection.adapter_id: _page(
                context,
                *(
                    _item(
                        f"{selection.provider.id}:{rank}",
                        provider=selection.provider.id,
                        rank=rank,
                    )
                    for rank in (1, 2, 3)
                ),
            )
            for selection in selections
        }
    )
    service = SearchModuleService(manager, _Selector(default=selections))

    result = await service.search(_limited_request(3), context, _execution())

    assert len(result.items) == 3
    # 截断发生在合并排序之后：保留 RRF 排序的前 3 条，序号从 1 重新编号。
    assert [item.rank for item in result.items] == [1, 2, 3]
    assert [item.id for item in result.items] == ["p1:1", "p2:1", "p3:1"]
    # 元信息不因截断伪造失败。
    assert result.meta.failed == ()
    assert result.meta.succeeded == ("p1", "p2", "p3")


@pytest.mark.asyncio
async def test_next_batch_runs_when_deduplication_leaves_too_few_unique_results() -> None:
    """第一批三源同一 URL（合并后 1 条），limit=3：第四源必须被调用并补足。"""
    context = _context()
    selections = tuple(_selection(f"p{index}", priority=index) for index in range(1, 5))
    shared_url = "https://example.com/same"
    outcomes: dict[str, SearchPage | BaseException] = {
        selection.adapter_id: _page(
            context,
            _item(
                f"{selection.provider.id}:dup",
                provider=selection.provider.id,
                url=shared_url,
            ),
        )
        for selection in selections[:3]
    }
    outcomes[selections[3].adapter_id] = _page(
        context,
        _item("p4:a", provider="p4", url="https://example.com/a"),
        _item("p4:b", provider="p4", url="https://example.com/b"),
    )
    manager = _Manager(outcomes)
    service = SearchModuleService(manager, _Selector(default=selections))

    result = await service.search(_limited_request(3), context, _execution())

    assert manager.calls == [selection.adapter_id for selection in selections]
    assert len(result.items) == 3
    assert result.meta.succeeded == ("p1", "p2", "p3", "p4")


@pytest.mark.asyncio
async def test_next_batch_is_not_called_once_enough_unique_results_exist() -> None:
    """第一批去重后已达 limit：后续批次不被调用。"""
    context = _context()
    selections = tuple(_selection(f"p{index}", priority=index) for index in range(1, 5))
    outcomes: dict[str, SearchPage | BaseException] = {
        selection.adapter_id: _page(
            context,
            *(
                _item(
                    f"{selection.provider.id}:{rank}",
                    provider=selection.provider.id,
                    url=f"https://example.com/{selection.provider.id}/{rank}",
                    rank=rank,
                )
                for rank in (1, 2)
            ),
        )
        for selection in selections
    }
    manager = _Manager(outcomes)
    service = SearchModuleService(manager, _Selector(default=selections))

    result = await service.search(_limited_request(3), context, _execution())

    assert manager.calls == [selection.adapter_id for selection in selections[:3]]
    assert len(result.items) == 3
    assert "p4" not in result.meta.succeeded


@pytest.mark.asyncio
async def test_limit_of_one_returns_a_single_item() -> None:
    context = _context()
    selection = _selection("only")
    manager = _Manager(
        {
            selection.adapter_id: _page(
                context,
                _item("only:1", provider="only", rank=1),
                _item("only:2", provider="only", rank=2),
                _item("only:3", provider="only", rank=3),
            )
        }
    )
    service = SearchModuleService(manager, _Selector(default=(selection,)))

    result = await service.search(_limited_request(1), context, _execution())

    assert [item.id for item in result.items] == ["only:1"]


@pytest.mark.asyncio
async def test_fewer_results_than_limit_are_returned_unchanged() -> None:
    context = _context()
    selection = _selection("only")
    manager = _Manager(
        {selection.adapter_id: _page(context, _item("only:1", provider="only", rank=1))}
    )
    service = SearchModuleService(manager, _Selector(default=(selection,)))

    result = await service.search(_limited_request(8), context, _execution())

    assert [item.id for item in result.items] == ["only:1"]
    assert result.meta.partial is False


@pytest.mark.asyncio
async def test_limit_is_applied_to_results_kept_after_a_provider_failure() -> None:
    """部分源失败时仍保留已有结果，并同样受 limit 限制。"""
    context = _context()
    good = _selection("good", priority=1)
    bad = _selection("bad", priority=2)
    manager = _Manager(
        {
            good.adapter_id: _page(
                context,
                *(_item(f"good:{rank}", provider="good", rank=rank) for rank in (1, 2, 3, 4)),
            ),
            bad.adapter_id: ProviderError(ProviderErrorCode.PROVIDER_UNAVAILABLE),
        }
    )
    service = SearchModuleService(manager, _Selector(default=(good, bad)))

    result = await service.search(_limited_request(2), context, _execution())

    assert len(result.items) == 2
    assert result.meta.partial is True
    assert result.meta.failed == (
        ProviderFailure(provider="bad", code=ProviderErrorCode.PROVIDER_UNAVAILABLE),
    )


@pytest.mark.asyncio
async def test_explicit_multi_provider_results_are_also_truncated() -> None:
    """显式点名多源的调用范围不变，最终结果同样受 limit 限制。"""
    context = _context()
    first = _selection("first")
    second = _selection("second")
    manager = _Manager(
        {
            first.adapter_id: _page(
                context,
                *(_item(f"first:{rank}", provider="first", rank=rank) for rank in (1, 2)),
            ),
            second.adapter_id: _page(
                context,
                *(_item(f"second:{rank}", provider="second", rank=rank) for rank in (1, 2)),
            ),
        }
    )
    selector = _Selector(default=(), explicit=(first, second))
    service = SearchModuleService(manager, selector)
    providers = (_provider("first"), _provider("second"))

    result = await service.search(_limited_request(2, providers), context, _execution())

    assert len(result.items) == 2
    assert [item.rank for item in result.items] == [1, 2]
    assert manager.calls == [first.adapter_id, second.adapter_id]


@pytest.mark.asyncio
async def test_batch_advance_counts_unique_results_with_the_merge_rules() -> None:
    """批次推进的计数与最终合并共用同一去重规则（URL、标题+年份、稳定 ID）。"""
    context = _context()
    selections = tuple(_selection(f"p{index}", priority=index) for index in range(1, 5))
    # 前三个源：同一 URL 一条 + 同一「标题+年份」一条，去重后只有 2 条唯一结果。
    outcomes: dict[str, SearchPage | BaseException] = {}
    for selection in selections[:3]:
        outcomes[selection.adapter_id] = _page(
            context,
            _item(
                f"{selection.provider.id}:url",
                provider=selection.provider.id,
                url="https://example.com/shared",
            ),
            _item(
                f"{selection.provider.id}:title",
                title="Same Title",
                year=2024,
                provider=selection.provider.id,
            ),
        )
    outcomes[selections[3].adapter_id] = _page(
        context,
        _item("p4:extra", provider="p4", url="https://example.com/extra"),
    )
    manager = _Manager(outcomes)
    service = SearchModuleService(manager, _Selector(default=selections))

    result = await service.search(_limited_request(3), context, _execution())

    assert manager.calls == [selection.adapter_id for selection in selections]
    assert len(result.items) == 3


async def test_title_match_does_not_bridge_conflicting_dois():
    context = _context()
    first, second, third = (_selection(key) for key in ("first", "second", "third"))
    manager = _Manager(
        {
            choice.adapter_id: _page(
                context,
                _item(
                    key,
                    title="Introduction",
                    provider=key,
                    year=2026,
                    doi=doi,
                    url=f"https://example.org/{key}",
                ),
            )
            for choice, key, doi in [
                (first, "one", None),
                (second, "two", "10.1/a"),
                (third, "three", "10.1/b"),
            ]
        }
    )
    page = await SearchModuleService(manager, _Selector((first, second, third))).search(
        SearchRequest(query="Introduction", domains=("paper",)), context, _execution()
    )
    assert len(page.items) == 2
    assert {item.attributes.identifiers[0].value for item in page.items} == {"10.1/a", "10.1/b"}


async def test_cancelled_search_drains_child_and_total_budget_caps_single_batch():
    started, stopped = asyncio.Event(), asyncio.Event()

    class Manager:
        async def execute(self, *args):
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                stopped.set()

    selector = _Selector((_selection("slow"),))
    request = SearchRequest(query="x", domains=("web",))
    service = SearchModuleService(Manager(), selector)
    task = asyncio.create_task(service.search(request, _context(), _execution()))
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert stopped.is_set()
    for options in ({"request_budget": 0.04}, {"provider_timeouts": {"slow": 0.04}}):
        stopped.clear()
        with pytest.raises(ProviderError) as exc:
            await asyncio.wait_for(
                SearchModuleService(Manager(), selector, **options).search(
                    request, _context(), _execution()
                ),
                1.0,
            )
        assert exc.value.code is ProviderErrorCode.DEADLINE_EXCEEDED
        assert stopped.is_set()


async def test_rate_limit_is_remembered_immediately_and_not_extended_by_later_calls(monkeypatch):
    from types import SimpleNamespace
    from souwen.modules.search.application import orchestration
    from souwen.platform.provider_spi import execution

    # 调度器和请求截止时间使用同一时钟，避免依赖测试机已经运行多久。
    now = 100.0
    clock = SimpleNamespace(monotonic=lambda: now)
    monkeypatch.setattr(orchestration, "time", clock)
    monkeypatch.setattr(execution, "time", clock)
    source = _selection("limited")
    manager = _Manager(
        {source.adapter_id: ProviderError(ProviderErrorCode.RATE_LIMITED, retry_after_seconds=12)}
    )
    service = SearchModuleService(manager, _Selector((source,)))
    request = _limited_request(1)
    for now, delay in ((100.0, 12.0), (109.0, 3.0)):
        with pytest.raises(ProviderError) as caught:
            await service.search(request, _context(), _execution())
        assert caught.value.retry_after_seconds == delay
    assert manager.calls == [source.adapter_id]
    now = 112.0
    manager.outcomes[source.adapter_id] = _page(_context(), _item("one", provider="limited"))
    assert (await service.search(request, _context(), _execution())).items
    assert manager.calls == [source.adapter_id, source.adapter_id]


async def test_healthy_result_does_not_call_demoted_source_when_already_full():
    healthy, spare = _selection("healthy"), _selection("spare")
    manager = _Manager({healthy.adapter_id: _page(_context(), _item("first", provider="healthy"))})
    service = SearchModuleService(manager, _Selector((spare, healthy)))
    service._demoted_until["spare"] = time.monotonic() + 60
    page = await service.search(_limited_request(1), _context(), _execution())
    assert manager.calls == [healthy.adapter_id]
    assert page.meta.succeeded == ("healthy",)
    assert not page.meta.partial


async def test_demoted_source_starts_before_slow_peer_times_out():
    healthy, spare = _selection("healthy"), _selection("spare")
    fallback_started = asyncio.Event()

    class Manager:
        async def execute(self, adapter_id, request, context, execution):
            if adapter_id == healthy.adapter_id:
                await fallback_started.wait()
            else:
                fallback_started.set()
            provider = adapter_id.removesuffix("-adapter")
            return _page(context, _item(provider, provider=provider))

    service = SearchModuleService(Manager(), _Selector((spare, healthy)), provider_timeout=0.3)
    service._demoted_until["spare"] = time.monotonic() + 60
    page = await service.search(_limited_request(2), _context(), _execution())
    assert {i.id for i in page.items} == {"healthy", "spare"}
    assert not page.meta.partial


async def test_later_batch_can_stop_when_initial_and_new_results_together_fill_limit():
    choices = tuple(_selection(x) for x in "abcde")
    stopped = asyncio.Event()

    class Manager:
        async def execute(self, adapter_id, request, context, execution):
            provider = adapter_id.removesuffix("-adapter")
            if provider == "e":
                try:
                    await asyncio.Event().wait()
                finally:
                    stopped.set()
            return _page(context, _item(provider, provider=provider))

    service = SearchModuleService(Manager(), _Selector(choices))
    page = await asyncio.wait_for(service.search(_limited_request(4), _context(), _execution()), 2)
    assert len(page.items) == 4 and not page.meta.partial
    assert stopped.is_set()
