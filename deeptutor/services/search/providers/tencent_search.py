"""Tencent Cloud web search (联网搜索 API) provider.

API: https://cloud.tencent.com/document/product/1806/130615
"""

from __future__ import annotations

import json
from typing import Any

from ..base import text
from ..json_api import JsonSearchProvider
from ..types import SearchResult
from . import register_provider


@register_provider("tencent_search")
class TencentSearchProvider(JsonSearchProvider):
    """Tencent Cloud's SearchPro endpoint, in its API-key access mode."""

    description = "Tencent Cloud web search (腾讯云联网搜索)"
    BASE_URL = "https://api.wsa.cloud.tencent.com/SearchPro"
    API_KEY_ENV_VARS = ("TENCENT_SEARCH_API_KEY", "SEARCH_API_KEY")
    MAX_RESULTS = 50
    OPTIONS = ("freshness", "need_content")

    def _body(self, query: str, count: int, options: dict[str, Any]) -> dict[str, Any]:
        body: dict[str, Any] = {
            "Query": query,
            # Only whole tens are accepted; the extra rows are dropped again.
            "Cnt": -(-count // 10) * 10,
            "Switch": "open_summary",
            "NeedContent": bool(options.get("need_content", False)),
        }
        if options.get("freshness"):
            body["Freshness"] = options["freshness"]
        return body

    def _failed(self, data: dict[str, Any]) -> bool:
        return bool(data.get("Error") or self._envelope(data).get("Error"))

    def _failure(self, payload: Any, fallback: str = "") -> str:
        inner = self._envelope(payload) if isinstance(payload, dict) else {}
        return super()._failure(inner if inner.get("Error") else payload, fallback)

    def _rows(self, data: dict[str, Any]) -> Any:
        # Every page is a JSON document packed into a string.
        return [_page(item) for item in self._envelope(data).get("Pages") or []]

    def _result(self, row: dict[str, Any]) -> SearchResult:
        level = row.get("authority_level")
        return SearchResult(
            title=text(row.get("title")),
            url=text(row.get("url")),
            snippet=text(row.get("passage")),
            date=text(row.get("date")),
            source=text(row.get("site")),
            content=text(row.get("content")),
            score=float(row.get("score") or 0.0),
            attributes={} if level is None else {"authority_level": level},
        )

    def _extra(self, row: dict[str, Any]) -> dict[str, Any]:
        return {"website": text(row.get("site")), "icon": text(row.get("favicon"))}

    @staticmethod
    def _envelope(data: dict[str, Any]) -> dict[str, Any]:
        response = data.get("Response")
        return response if isinstance(response, dict) else {}


def _page(item: Any) -> Any:
    try:
        return json.loads(item) if isinstance(item, str) else item
    except ValueError:
        return None
