"""Read a vendor's model list: where it lives, how to sign it, how its pages chain.

The address a vendor lists models at is often not the chat address plus
``/models``. Vendor rules apply on the vendor's own host only, so a relay keeps
the path the user typed and never receives a request meant for someone else.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any, Literal
from urllib.parse import SplitResult, urlsplit, urlunsplit

import aiohttp

from deeptutor.services.provider_registry import effective_backend, find_by_name

from .utils import build_auth_headers

_MAX_PAGES = 30
_DASHSCOPE_BINDINGS = frozenset({"dashscope", "aliyun", "bailian"})
_SILICONFLOW_KINDS = (
    "chat",
    "embedding",
    "reranker",
    "text-to-image",
    "image-to-image",
    "speech-to-text",
    "text-to-video",
)
# Listed, but no longer callable.
_GONE = frozenset({"offline", "shutdown", "retired"})


@dataclass(frozen=True)
class Catalog:
    """A list that describes models without saying which ones a key can call."""

    url: str
    params: dict[str, str | int]
    # What every row of this particular list has in common.
    stamp: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Listing:
    url: str
    params: dict[str, str | int]
    # Tried when the first address is missing or answers with something else.
    fallback: str = ""
    # ``bearer``, ``anthropic``, ``azure`` or ``google``.
    auth: str = "bearer"
    catalogs: tuple[Catalog, ...] = ()


@dataclass
class ListingResult:
    status: str
    rows: list[dict[str, Any]] = field(default_factory=list)
    http_status: int | None = None
    partial: bool = False


def auth_binding(binding: str, api_format: str) -> str:
    """The header style ``/models`` needs: Anthropic Messages endpoints take
    ``x-api-key`` whatever vendor name the profile carries."""
    if effective_backend(find_by_name(binding), api_format) == "anthropic":
        return "anthropic"
    return binding


def _on(host: str, *domains: str) -> bool:
    return any(host == domain or host.endswith(f".{domain}") for domain in domains)


def plan_listing(
    binding: str, base_url: str, *, api_format: str = "auto", api_version: str = ""
) -> Listing:
    """Where *binding* lists its models, given the address saved for it."""
    name = (binding or "").strip().lower()
    parsed = urlsplit(base_url)
    host = (parsed.hostname or "").lower()
    path = parsed.path.rstrip("/")

    def at(new_path: str) -> str:
        return _with_path(parsed, new_path)

    if name in {"azure", "azure_openai"}:
        params: dict[str, str | int] = {"api-version": api_version} if api_version else {}
        return Listing(at(f"{path}/models"), params, auth="azure")
    if name == "ollama":
        return Listing(at(path.removesuffix("/v1") + "/api/tags"), {})
    if name == "lm_studio":
        root = path.removesuffix("/v1").removesuffix("/api")
        return Listing(at(f"{root}/api/v1/models"), {}, fallback=at(f"{root}/v1/models"))
    if _on(host, "aliyuncs.com") and (name in _DASHSCOPE_BINDINGS or host.startswith("dashscope")):
        # The native catalog states what each model does; the compatible one does not.
        native = path.split("/services/", 1)[0]
        for prefix in ("/compatible-mode/v1", "/apps/anthropic"):
            native = native.replace(prefix, "/api/v1")
        return Listing(at(f"{native}/models"), {"page_no": 1, "page_size": 100})
    if _on(host, "generativelanguage.googleapis.com"):
        root = path.split("/openai", 1)[0].split("/models", 1)[0] or "/v1beta"
        return Listing(at(f"{root}/models"), {"pageSize": 1000}, auth="google")
    if _on(host, "cohere.com", "cohere.ai"):
        return Listing(at("/v1/models"), {"page_size": 1000})
    if _on(host, "modelgo.ai"):
        return Listing(at("/v1/models"), {})
    if _on(host, "modelflare.dev"):
        # Asked this way, each row also says whether it is a text, image or video model.
        return Listing(at("/v1/models"), {"scope": "authorized"})
    if host == "opencode.ai" and path in {"/inference/openai/v1", "/inference/go/openai/v1"}:
        # Model discovery is shared across the gateway's wire protocols.
        return Listing(at(path.removesuffix("/openai/v1") + "/v1/models"), {})
    if _on(host, "novita.ai"):
        return Listing(at("/openai/v1/models"), {}, fallback=at("/openai/models"))
    if _on(host, "requesty.ai"):
        return Listing(at("/v1/models/all"), {}, fallback=at("/v1/models"))
    if _on(host, "aihubmix.com"):
        return Listing(at("/v1/models"), {}, catalogs=(Catalog(at("/api/v1/models"), {}),))
    if _on(host, "opper.ai"):
        everything = Catalog(at("/v3/models"), {"limit": 0, "output_modalities": "all"})
        return Listing(at("/v3/compat/models"), {}, catalogs=(everything,))
    if _on(host, "siliconflow.cn", "siliconflow.com"):
        return Listing(
            at("/v1/models"),
            {},
            catalogs=tuple(
                Catalog(at("/v1/models"), {"sub_type": kind}, {"sub_type": kind})
                for kind in _SILICONFLOW_KINDS
            ),
        )

    models = at(f"{path}/models")
    if auth_binding(name, api_format) == "anthropic":
        # The Messages client adds /v1 to its base address itself.
        versioned = at(f"{path.removesuffix('/v1')}/v1/models")
        return Listing(
            versioned, {}, fallback=models if models != versioned else "", auth="anthropic"
        )
    if name in {"openrouter", "fluence"} or _on(host, "openrouter.ai", "api.fluence.cloud"):
        # Both list text models only unless asked for the rest.
        return Listing(models, {"output_modalities": "all"})
    return Listing(models, {})


def _with_path(parsed: SplitResult, path: str) -> str:
    return urlunsplit(parsed._replace(path=path, query="", fragment=""))


def listing_headers(
    listing: Listing, api_key: str | None, extra_headers: dict[str, str] | None = None
) -> dict[str, str]:
    if listing.auth == "google":
        headers = {"x-goog-api-key": api_key} if api_key else {}
    else:
        headers = build_auth_headers(api_key, listing.auth)
        headers.pop("Content-Type", None)
    if _on((urlsplit(listing.url).hostname or "").lower(), "novita.ai"):
        # Documented as required, although the request has no body.
        headers["Content-Type"] = "application/json"
    headers.update(extra_headers or {})
    return headers


def _entries(payload: Any) -> list[Any] | None:
    """The rows of one page, or ``None`` when this is not a model list."""
    if isinstance(payload, list):
        return payload
    if not isinstance(payload, dict) or payload.get("success") is False:
        return None
    output = payload.get("output")
    for holder in (output if isinstance(output, dict) else {}, payload):
        for key in ("data", "models"):
            if isinstance(holder.get(key), list):
                return holder[key]
    return None


def _row(entry: Any, listing: Listing) -> dict[str, Any] | None:
    row = {"id": entry} if isinstance(entry, str) else entry
    if not isinstance(row, dict):
        return None
    model_id = next(
        (
            value.strip()
            for key in ("id", "model", "model_id", "key", "name")
            if isinstance(value := row.get(key), str) and value.strip()
        ),
        "",
    )
    if listing.auth == "google":
        model_id = model_id.removeprefix("models/")
    if not model_id:
        return None
    row = {**row, "id": model_id}
    if "loaded_instances" in row:
        # LM Studio: what the model could hold, not what it was loaded with.
        row.pop("max_context_length", None)
    return row


def _is_offered(row: dict[str, Any]) -> bool:
    if str(row.get("status") or "").lower() in _GONE or row.get("available") is False:
        return False
    # DeepTutor also lists models it cannot serve right now.
    info = row.get("deeptutor")
    return not (isinstance(info, dict) and info.get("available") is False)


def _next_page(
    payload: Any, params: dict[str, str | int], consumed: int, listing: Listing
) -> dict[str, str | int] | None | Literal[False]:
    """Parameters of the next page, ``None`` at the end, ``False`` when it is lost."""
    if not isinstance(payload, dict):
        return None
    output = payload.get("output")
    if isinstance(output, dict):
        total = output.get("total")
        if not isinstance(total, (int, float)) or consumed >= total:
            return None
        return {**params, "page_no": int(output.get("page_no") or params.get("page_no", 1)) + 1}
    for key, param in (("nextPageToken", "pageToken"), ("next_page_token", "page_token")):
        if token := payload.get(key):
            return {**params, param: token} if params.get(param) != token else False
    if not payload.get("has_more"):
        return None
    offset = payload.get("next_offset")
    if isinstance(offset, int):
        return {**params, "offset": offset} if offset != params.get("offset") else False
    cursor = payload.get("last_id")
    param = "after_id" if listing.auth == "anthropic" else "after"
    if not isinstance(cursor, str) or not cursor or params.get(param) == cursor:
        return False
    return {**params, param: cursor}


class _Refused(Exception):
    """The address answered, but not with a model list."""

    def __init__(self, status: str, http_status: int | None = None) -> None:
        super().__init__(status)
        self.status, self.http_status = status, http_status


async def _get(
    session: aiohttp.ClientSession, url: str, headers: dict[str, str], params: dict[str, Any]
) -> Any:
    async with session.get(
        url, headers=headers, params=dict(params) or None, allow_redirects=False
    ) as response:
        code = response.status
        if code != 200:
            raise _Refused(
                "auth_error"
                if code in {401, 403}
                else "unavailable"
                if code in {404, 405, 501}
                else "rate_limited"
                if code == 429
                else "http_error",
                code,
            )
        try:
            return await response.json()
        except (ValueError, aiohttp.ContentTypeError):
            raise _Refused("unavailable") from None


async def _read_pages(
    session: aiohttp.ClientSession, listing: Listing, url: str, headers: dict[str, str]
) -> ListingResult:
    result = ListingResult("connected")
    params = dict(listing.params) if url == listing.url else {}
    seen: set[str] = set()
    consumed = 0
    for _page in range(_MAX_PAGES):
        try:
            payload = await _get(session, url, headers, params)
            entries = _entries(payload)
            if entries is None:
                raise _Refused("unavailable")
            rows = [row for entry in entries if (row := _row(entry, listing))]
            if entries and not rows:
                raise _Refused("unavailable")
        except (_Refused, TimeoutError, aiohttp.ClientError, OSError):
            if not seen:
                raise
            # A later page failed. The earlier ones are still good.
            result.partial = True
            return result
        names = {row["id"] for row in rows}
        if entries and names <= seen:
            result.partial = True
            return result
        consumed += len(entries)
        seen |= names
        result.rows.extend(rows)
        following = _next_page(payload, params, consumed, listing)
        if following is None:
            return result
        if following is False or not entries:
            result.partial = True
            return result
        params = following
    result.partial = True
    return result


async def _described(
    session: aiohttp.ClientSession, listing: Listing, headers: dict[str, str]
) -> dict[str, dict[str, Any]]:
    """What the vendor's catalogs add, keyed by every ID they know a model by."""

    async def read(catalog: Catalog) -> list[dict[str, Any]]:
        try:
            entries = _entries(await _get(session, catalog.url, headers, catalog.params))
        except (_Refused, TimeoutError, aiohttp.ClientError, OSError):
            return []
        return [
            {**row, **catalog.stamp} for entry in entries or [] if (row := _row(entry, listing))
        ]

    found: dict[str, dict[str, Any]] = {}
    for rows in await asyncio.gather(*(read(catalog) for catalog in listing.catalogs)):
        for row in rows:
            for alias in (row["id"], row.get("model_id"), row.get("name")):
                if isinstance(alias, str) and alias:
                    found.setdefault(alias, row)
    return found


async def read_listing(
    session: aiohttp.ClientSession,
    listing: Listing,
    api_key: str | None,
    extra_headers: dict[str, str] | None = None,
) -> ListingResult:
    """List what this key can use. Failures are a status, never an upstream message."""
    headers = listing_headers(listing, api_key, extra_headers)
    try:
        async with asyncio.timeout(30):
            try:
                result = await _read_pages(session, listing, listing.url, headers)
            except _Refused as refusal:
                if refusal.status != "unavailable" or not listing.fallback:
                    raise
                result = await _read_pages(session, listing, listing.fallback, headers)
            if result.rows and listing.catalogs:
                extra = await _described(session, listing, headers)
                result.rows = [{**extra.get(row["id"], {}), **row} for row in result.rows]
    except _Refused as refusal:
        return ListingResult(refusal.status, http_status=refusal.http_status)
    except TimeoutError:
        return ListingResult("timeout")
    except (aiohttp.ClientError, ValueError, OSError):
        return ListingResult("unreachable")
    result.rows = [row for row in result.rows if _is_offered(row)]
    return result


async def describe_ollama_models(
    session: aiohttp.ClientSession, tags_url: str, api_key: str | None, names: list[str]
) -> dict[str, list[str]]:
    """What Ollama says the named models can do. Reads their metadata, runs nothing."""
    headers = build_auth_headers(api_key)
    url = tags_url.removesuffix("/tags") + "/show"
    gate = asyncio.Semaphore(4)

    async def show(name: str) -> tuple[str, list[str]]:
        try:
            async with (
                gate,
                session.post(
                    url, headers=headers, json={"model": name}, allow_redirects=False
                ) as response,
            ):
                payload = await response.json() if response.status == 200 else None
        except (TimeoutError, aiohttp.ClientError, ValueError, OSError):
            payload = None
        abilities = payload.get("capabilities") if isinstance(payload, dict) else None
        return name, abilities if isinstance(abilities, list) else []

    return dict(await asyncio.gather(*(show(name) for name in names[:40])))


__all__ = [
    "Listing",
    "ListingResult",
    "auth_binding",
    "describe_ollama_models",
    "listing_headers",
    "plan_listing",
    "read_listing",
]
