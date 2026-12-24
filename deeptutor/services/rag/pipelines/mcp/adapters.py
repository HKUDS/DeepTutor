"""Bounded live retrieval. Never accept tool names or repository qualifiers from the model."""

from __future__ import annotations

import asyncio
import json
import re
from urllib.parse import urlparse

from deeptutor.services.mcp.manager import MCPResponse

from .source import Source, SourceError


def _data(response: MCPResponse):
    if response.data is not None:
        return response.data
    try:
        return json.loads(response.text)
    except ValueError:
        return response.text


def _text(response: MCPResponse) -> str:
    if response.text != "(no output)":
        return response.text.strip()
    return json.dumps(response.data, ensure_ascii=False) if response.data else ""


def _chunk(title: str, url: str, text: str) -> dict:
    return {"title": title[:200], "source": url, "url": url, "content": text.strip()[:5000]}


async def deepwiki(source: Source, repository: str, query: str) -> list[dict]:
    answer = await source.call(
        source.tools[0], question=query, **{source.repo_parameter: repository}
    )
    text = _text(answer)
    return [_chunk(repository, f"https://deepwiki.com/{repository}", text)] if text else []


async def github(source: Source, repository: str, query: str) -> list[dict]:
    # Keep search terms literal and enforce scope again against returned links.
    terms = [w for w in re.findall(r"[\w.-]+", query) if w.upper() not in {"OR", "AND", "NOT"}]
    if not terms:
        return []
    q = f"repo:{repository} " + " ".join(terms)
    data = _data(await source.call("search_code", query=q[:256], perPage=5))
    items = data.get("items") if isinstance(data, dict) else data
    if not isinstance(items, list):
        raise SourceError("Unexpected GitHub search response.")
    owner, repo = repository.split("/")

    async def read(item):
        url = str(item.get("html_url") or "")
        path = item.get("path")
        if not path or not url.lower().startswith(f"https://github.com/{repository.lower()}/blob/"):
            return None
        matches = item.get("text_matches") or []
        text = "\n".join(m.get("fragment", "") for m in matches if isinstance(m, dict))
        if not text and "get_file_contents" in source.tools:
            result = await source.call("get_file_contents", owner=owner, repo=repo, path=path)
            text = _text(result)
        return _chunk(path, url, text) if text else None

    chunks = await asyncio.gather(*(read(i) for i in items[:3] if isinstance(i, dict)))
    return [c for c in chunks if c]


async def notion(source: Source, repository: str, query: str) -> list[dict]:
    response = await source.call("notion-search", query=query)
    data = _data(response)
    items = data.get("results") if isinstance(data, dict) else data
    if isinstance(items, str):
        text = _text(response)
        return [_chunk(source.name, "https://www.notion.so/", text)] if text else []
    if not isinstance(items, list):
        raise SourceError("Unexpected Notion search response.")

    async def read(item):
        url = str(item.get("url") or "")
        parsed = urlparse(url)
        if parsed.scheme != "https" or parsed.hostname not in {
            "notion.so",
            "www.notion.so",
            "notion.com",
            "www.notion.com",
        }:
            return None
        text = item.get("highlight") or item.get("snippet") or ""
        if "notion-fetch" in source.tools and item.get("id"):
            text = _text(await source.call("notion-fetch", id=item["id"])) or text
        return _chunk(item.get("title") or source.name, url, text) if text else None

    chunks = await asyncio.gather(*(read(i) for i in items[:3] if isinstance(i, dict)))
    return [c for c in chunks if c]


ADAPTERS = {"github": github, "notion": notion, "deepwiki": deepwiki}
