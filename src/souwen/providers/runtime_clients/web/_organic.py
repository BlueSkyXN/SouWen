"""搜索结果页共用的链接校验和去重。具体结果选择器由各源提供。"""

from __future__ import annotations

from collections.abc import Iterator
from urllib.parse import urlsplit

from bs4 import BeautifulSoup, Tag
from pydantic import AnyHttpUrl

from souwen.common_runtime.provider_support.scraper.base import BaseScraper
from souwen.common_runtime.transport.errors import SourceUnavailableError
from souwen.platform.provider_spec.search_scraper import canonical_public_url
from souwen.providers.runtime_clients.models import WebSearchResponse, WebSearchResult


def clean_text(tag: Tag | None) -> str:
    return " ".join(tag.get_text().split()) if tag else ""


class OrganicSearchClient(BaseScraper):
    """只返回结果卡片里的原站链接，不把引擎导航或推广入口当搜索结果。"""

    QUERY_KEY: str

    def records(self, doc: BeautifulSoup) -> Iterator[tuple[str, str, str]]:
        raise NotImplementedError

    def parse(self, html: str) -> list[WebSearchResult]:
        doc = BeautifulSoup(html, "lxml")
        seen = set()
        results = []
        for title, link, snippet in self.records(doc):
            try:
                url = canonical_public_url(link)
                host = AnyHttpUrl(url).host
            except ValueError:
                continue
            if not title or url in seen or host == urlsplit(self.BASE_URL).hostname:
                continue
            seen.add(url)
            results.append(
                WebSearchResult(
                    title=title[:2048],
                    url=url,
                    snippet=snippet[:1000],
                    source=self.ENGINE_NAME,
                    engine=self.ENGINE_NAME,
                )
            )
        return results

    def _validate_search_response(self, response) -> None:
        if response.status_code != 200:
            raise SourceUnavailableError("搜索页暂不可用")
        records = self.parse(response.text)
        if not records:
            raise SourceUnavailableError("搜索页没有可读取的原站结果")
        # 结果随本次响应传递，避免并发查询共享解析状态或重复解析整页。
        response.souwen_records = records

    async def search(self, query: str, max_results: int = 8) -> WebSearchResponse:
        response = await self._fetch(self.BASE_URL, params={self.QUERY_KEY: query})
        if not hasattr(response, "souwen_records"):
            self._validate_search_response(response)
        results = response.souwen_records[:max_results]
        return WebSearchResponse(
            query=query, source=self.ENGINE_NAME, results=results, total_results=len(results)
        )
