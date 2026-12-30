"""为各源注入的客户端统一异步调用和关闭操作。"""

from __future__ import annotations

import inspect
from typing import Any


class _RuntimeClientAdapter:
    """Give injected existing clients one explicit, idempotent adapter-owned close surface."""

    def __init__(self, client: Any) -> None:
        self._client = client

    async def search(self, *args, **kwargs):
        return await self._client.search(*args, **kwargs)

    async def get_by_doi(self, doi: str):
        return await self._client.get_by_doi(doi)

    async def search_patents(self, *args, **kwargs):
        return await self._client.search_patents(*args, **kwargs)

    async def search_applications(self, *args, **kwargs):
        return await self._client.search_applications(*args, **kwargs)

    async def get_fulltext(self, *args, **kwargs):
        return await self._client.get_fulltext(*args, **kwargs)

    async def contents(self, *args, **kwargs):
        return await self._client.contents(*args, **kwargs)

    async def extract(self, *args, **kwargs):
        return await self._client.extract(*args, **kwargs)

    async def scrape(self, *args, **kwargs):
        return await self._client.scrape(*args, **kwargs)

    async def fetch(self, *args, **kwargs):
        return await self._client.fetch(*args, **kwargs)

    async def reader(self, *args, **kwargs):
        return await self._client.reader(*args, **kwargs)

    async def close(self) -> None:
        closer = getattr(self._client, "close", None)
        if closer is None:
            closer = getattr(getattr(self._client, "_client", None), "close", None)
        if closer is None:
            return
        result = closer()
        if inspect.isawaitable(result):
            await result
