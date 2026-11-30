from __future__ import annotations

import logging
from typing import Any

import aiohttp

log = logging.getLogger(__name__)


class SupabaseError(RuntimeError):
    def __init__(self, message: str, *, status: int | None = None, body: str | None = None):
        super().__init__(message)
        self.status = status
        self.body = body


class Supabase:
    """Small async wrapper around the Supabase PostgREST API.

    Uses the service-role key, therefore it must only ever run server-side.
    """

    def __init__(self, url: str, service_key: str, session: aiohttp.ClientSession):
        self.url = url.rstrip("/")
        self.key = service_key
        self.session = session

    @property
    def _headers(self) -> dict[str, str]:
        return {
            "apikey": self.key,
            "Authorization": f"Bearer {self.key}",
            "Content-Type": "application/json",
        }

    async def _request(
        self,
        method: str,
        table: str,
        *,
        params: dict[str, str] | None = None,
        json: Any = None,
        prefer: str | None = None,
    ) -> Any:
        headers = self._headers
        if prefer:
            headers["Prefer"] = prefer
        url = f"{self.url}/rest/v1/{table}"
        try:
            async with self.session.request(
                method, url, params=params, json=json, headers=headers, timeout=aiohttp.ClientTimeout(total=15)
            ) as response:
                text = await response.text()
                if response.status >= 400:
                    log.error("Supabase %s %s failed (%s): %s", method, table, response.status, text[:500])
                    raise SupabaseError(
                        f"Supabase request failed with HTTP {response.status}",
                        status=response.status,
                        body=text,
                    )
                if not text:
                    return None
                try:
                    return await response.json(content_type=None)
                except Exception:
                    return text
        except aiohttp.ClientError as exc:
            raise SupabaseError(f"Could not reach Supabase: {exc}") from exc

    async def select(
        self,
        table: str,
        *,
        columns: str = "*",
        params: dict[str, str] | None = None,
        limit: int | None = None,
        order: str | None = None,
    ) -> list[dict[str, Any]]:
        query: dict[str, str] = {"select": columns}
        if params:
            query.update(params)
        if limit is not None:
            query["limit"] = str(limit)
        if order:
            query["order"] = order
        data = await self._request("GET", table, params=query)
        return data or []

    async def select_one(self, table: str, **kwargs: Any) -> dict[str, Any] | None:
        rows = await self.select(table, **kwargs)
        return rows[0] if rows else None

    async def insert(
        self,
        table: str,
        row: dict[str, Any] | list[dict[str, Any]],
        *,
        upsert: bool = False,
        on_conflict: str | None = None,
    ) -> list[dict[str, Any]]:
        prefer = "return=representation"
        params = None
        if upsert:
            prefer += ",resolution=merge-duplicates"
            if on_conflict:
                params = {"on_conflict": on_conflict}
        data = await self._request("POST", table, json=row, prefer=prefer, params=params)
        return data or []

    async def update(
        self, table: str, params: dict[str, str], row: dict[str, Any]
    ) -> list[dict[str, Any]]:
        data = await self._request(
            "PATCH", table, params=params, json=row, prefer="return=representation"
        )
        return data or []

    async def delete(self, table: str, params: dict[str, str]) -> list[dict[str, Any]]:
        data = await self._request(
            "DELETE", table, params=params, prefer="return=representation"
        )
        return data or []

    async def rpc(self, function: str, args: dict[str, Any] | None = None) -> Any:
        return await self._request("POST", f"rpc/{function}", json=args or {})
