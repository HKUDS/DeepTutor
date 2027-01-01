"""Moonshot AI (Kimi) search provider.

API: https://platform.kimi.com/docs/api/tools-search
     https://platform.kimi.com/docs/api/tools-search-pro

This is the standalone search endpoint, usable with any chat model. It takes the
same key as Moonshot's chat models, hence the shared provider ID. The basic
search answers by default; ``mode="pro"`` adds site and time filters and returns
matching passages instead of page text.
"""

from __future__ import annotations

from typing import Any

from ..base import rows_of, text
from ..json_api import JsonSearchProvider
from ..types import SearchResult
from . import register_provider

_MODES = ("basic", "pro")
_PRO_ONLY = ("sites", "time_window")


@register_provider("moonshot")
class MoonshotProvider(JsonSearchProvider):
    """Moonshot's web search API."""

    description = "Moonshot AI web search (Kimi)"
    BASE_URL = "https://api.moonshot.cn/v1/tools/search"
    API_KEY_ENV_VARS = ("MOONSHOT_API_KEY", "SEARCH_API_KEY")
    OPTIONS = ("mode", "include_content", *_PRO_ONLY)

    def _endpoint(self, base_url: str, options: dict[str, Any]) -> str:
        mode = options.get("mode", "basic")
        if mode not in _MODES:
            raise ValueError(f"Moonshot search mode must be one of {list(_MODES)}, got {mode!r}.")
        # Pro is billed differently, so a filter never switches to it by itself.
        if mode == "basic" and any(options.get(key) for key in _PRO_ONLY):
            raise ValueError('Moonshot site and time filters need mode="pro".')
        # A chat account keeps its API root here, not the search address.
        root = base_url.rstrip("/").removesuffix("/tools/search")
        return f"{root}/tools/search{'_pro' if mode == 'pro' else ''}"

    def _body(self, query: str, count: int, options: dict[str, Any]) -> dict[str, Any]:
        body: dict[str, Any] = {"text_query": query, "limit": count}
        if options.get("mode") == "pro":
            return body | {key: options[key] for key in _PRO_ONLY if options.get(key)}
        return body | {"include_content": bool(options.get("include_content", False))}

    def _rows(self, data: dict[str, Any]) -> Any:
        return data.get("search_results")

    def _result(self, row: dict[str, Any]) -> SearchResult:
        passages = [text(chunk.get("text")) for chunk in rows_of(row.get("chunks"))]
        return SearchResult(
            title=text(row.get("title")),
            url=text(row.get("url")),
            snippet=text(row.get("snippet")),
            date=text(row.get("date")),
            source=text(row.get("site_name")),
            content=text(row.get("text")) or "\n".join(filter(None, passages)),
            attributes={"authority": row["authority"]} if row.get("authority") else {},
        )

    def _extra(self, row: dict[str, Any]) -> dict[str, Any]:
        return {"website": text(row.get("site_name")), "icon": text(row.get("icon"))}
