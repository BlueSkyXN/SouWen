"""TypeScript 对照样本的 Python 参考断言（共享样本见 fixtures/parity/search/）。

同一份合成输入和预期在 Python 与 TypeScript npm 包两端独立执行。本文件只在
HTTP 边界注入固定响应并做测试所需的薄转换，Python 业务行为保持原样；样本中的
题名、作者与 DOI 均为测试数据。
"""

from __future__ import annotations

import json
import re
from copy import deepcopy
from pathlib import Path

import httpx
import pytest
from pytest_httpx import HTTPXMock

from souwen.agent import AgentRuntime
from souwen.common_runtime.provider_support.scraper.base import BaseScraper
from souwen.config import SouWenConfig
from souwen.platform.provider_spi import ProviderError, ProviderErrorCode
from souwen.runtime import build_target_runtime

PARITY_DIR = Path(__file__).parent / "fixtures" / "parity" / "search"


def _p01() -> dict:
    return json.loads((PARITY_DIR / "crossref-paper.json").read_text(encoding="utf-8"))


def _search_cases():
    """Crossref 变体沿用 P01 请求，其余样本逐一列出每个来源的 HTTP 交换。"""

    base = _p01()
    yield base
    variants = json.loads((PARITY_DIR / "crossref-cases.json").read_text(encoding="utf-8"))
    for variant in variants:
        case = deepcopy(base)
        del case["expected"]
        case["exchanges"][0]["response"]["body"]["message"] = variant.pop("message")
        yield {**case, **variant}
    for group in ("openalex", "ietf", "github", "multi"):
        yield from json.loads((PARITY_DIR / f"{group}-cases.json").read_text(encoding="utf-8"))


def _item_dict(item) -> dict:
    attributes = item.attributes
    return {
        "id": item.id,
        "title": item.title,
        "url": str(item.url) if item.url is not None else None,
        # Crossref 缺摘要时 Python 给空串，TS 公开接口约定缺值为 null。
        "snippet": None if item.snippet == "" else item.snippet,
        "rank": item.rank,
        "sources": list(dict.fromkeys(entry.provider for entry in item.provenance)),
        "identifiers": [
            {"scheme": identifier.scheme, "value": identifier.value}
            for identifier in (attributes.identifiers if attributes is not None else ())
        ],
        "authors": list(attributes.authors) if attributes is not None else [],
        "year": attributes.year if attributes is not None else None,
    }


def _run_dict(run) -> dict:
    """SearchRun 到共享样本 expected 形状的薄转换。"""

    return {
        "items": [_item_dict(item) for item in run.page.items],
        "meta": {
            "requested": list(run.page.meta.requested),
            "succeeded": list(run.page.meta.succeeded),
            "failed": [
                {"provider": failure.provider, "code": failure.code}
                for failure in run.page.meta.failed
            ],
            "partial": run.page.meta.partial,
        },
        "counts": [
            {
                "provider": count.provider,
                "returned": count.returned,
                "matched": count.matched,
                "status": count.status,
                "relation": count.relation,
            }
            for count in run.counts
        ],
    }


@pytest.fixture
async def agent(tmp_path, monkeypatch):
    config = SouWenConfig(data_dir=str(tmp_path))
    monkeypatch.setattr("souwen.config.loader.load_config", lambda: config)
    runtime = AgentRuntime(build_target_runtime(config), config)
    try:
        yield runtime
    finally:
        await runtime.close()


async def _assert_case(agent: AgentRuntime, httpx_mock: HTTPXMock, case: dict) -> None:
    exchanges = case["exchanges"]
    for exchange in exchanges:
        response = exchange["response"]
        origin = exchange["request"]["origin"]
        # 不同主机可并发，同一主机按调用顺序消费（GitHub 查空后扩大范围）。
        httpx_mock.add_response(
            url=re.compile(rf"^{re.escape(origin)}/"),
            status_code=response["status"],
            headers=response["headers"],
            json=response["body"],
        )
    assert ("expected" in case) != ("expectedError" in case)
    inputs = case["input"]
    if exchanges:
        assert list(dict.fromkeys(e["provider"] for e in exchanges)) == inputs["providers"]
    search = agent.search_detailed(
        inputs["query"],
        domain=inputs["domain"],
        limit=inputs["limit"],
        providers=tuple(inputs["providers"]),
    )
    if "expectedError" in case:
        with pytest.raises(ProviderError) as error:
            await search
        assert error.value.code is ProviderErrorCode(case["expectedError"])
        assert error.value.provider_id == (
            inputs["providers"][0] if len(inputs["providers"]) == 1 else None
        )
        assert error.value.retry_after_seconds == case.get("expectedRetryAfterSeconds")
        assert [
            {"provider": failure.provider, "code": failure.code} for failure in error.value.failures
        ] == case.get("expectedFailures", [])
    else:
        assert _run_dict(await search) == case["expected"]

    requests = sorted(httpx_mock.get_requests(), key=lambda r: r.url.host)
    expected_requests = sorted((e["request"] for e in exchanges), key=lambda r: r["origin"])
    for actual, expected in zip(requests, expected_requests, strict=True):
        assert actual.method == expected["method"]
        assert str(actual.url.copy_with(query=None)) == expected["origin"] + expected["path"]
        assert sorted(actual.url.params.multi_items()) == sorted(expected["query"].items())
        assert "authorization" not in actual.headers.keys()
        for header, value in expected.get("headers", {}).items():
            assert actual.headers[header] == value


@pytest.mark.parametrize("case", list(_search_cases()), ids=lambda case: case["case"])
async def test_search_parity_sample(agent, httpx_mock, case):
    await _assert_case(agent, httpx_mock, case)


def _catalog_cases():
    catalog = json.loads((PARITY_DIR / "catalog.json").read_text(encoding="utf-8"))
    return [case for case in catalog if not case.get("configured")]


@pytest.mark.parametrize("case", _catalog_cases(), ids=lambda case: case["source"])
async def test_catalog_search_projection(agent, httpx_mock, case, monkeypatch):
    """同一批响应分别经过两端真实请求构造、解析、投影与统计。"""

    # 网页源可以自行切换传输。先替换公共入口，再由同一个 HTTPXMock 接管所有协议。
    async def fetch(self, url, method="GET", params=None, headers=None, data=None):
        async with httpx.AsyncClient(trust_env=False) as client:
            response = await client.request(method, url, params=params, headers=headers, data=data)
        self._validate_search_response(response)
        return response

    monkeypatch.setattr(BaseScraper, "_fetch", fetch)
    exchanges = [case] + ([case["next"]] if "next" in case else [])
    for sample in exchanges:
        body = sample["body"]
        httpx_mock.add_response(
            headers={
                "content-type": sample.get("media", "application/json"),
                **sample.get("headers", {}),
            },
            content=body if isinstance(body, str) else json.dumps(body),
        )
    source = case["source"]
    result = await agent.search_detailed(
        "optics", domain=case["domain"], limit=2, providers=(source,)
    )
    (item,) = result.page.items
    assert item.title == "Optics"
    assert str(item.url) == case["url"]
    assert item.attributes.year == case.get("year")
    if "id" in case:
        assert item.id == case["id"]
    (count,) = result.counts
    assert count.matched == case.get("matched")
    if count.matched is not None:
        assert count.relation == case.get("relation", "eq")
    for request, sample in zip(httpx_mock.get_requests(), exchanges, strict=True):
        assert str(request.url.copy_with(query=None, path=request.url.path)) == sample["endpoint"]
        assert request.method == ("POST" if "post" in sample else "GET")
        assert sorted(request.url.params.multi_items()) == sorted(
            (key, item)
            for key, value in sample["params"].items()
            for item in (value if isinstance(value, list) else [value])
        )
        if "post" in sample:
            expected = sample["post"]
            assert (
                request.content.decode()
                if isinstance(expected, str)
                else json.loads(request.content)
            ) == expected


async def test_crossref_parity_sample_is_load_bearing(agent, httpx_mock):
    """只删除 P01 的 DOI，投影应拒绝整页。"""

    case = _p01()
    del case["exchanges"][0]["response"]["body"]["message"]["items"][0]["DOI"]
    del case["expected"]
    case["expectedError"] = "invalid_upstream_response"
    await _assert_case(agent, httpx_mock, case)
