"""Search EduHub's skills and interactive HTML lessons, and load one lesson.

The EduHub site publishes a compact static directory (``catalog.json``). It is
small enough to cache and rank locally, which lets a multi-word or Chinese
query match: the hub's own ``/search`` endpoint only matches a whole phrase.
"""

from __future__ import annotations

import base64
import binascii
from dataclasses import dataclass
import re
from threading import Lock
import time
from typing import Any, Literal

from .hub import ClawHubProvider, HubError, get_hub_provider

Kind = Literal["interactive", "skill"]

CATALOG_TTL_SECONDS = 600.0
MAX_LESSON_BYTES = 4 * 1024 * 1024

_OWNER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,127}$")
_LATIN_RE = re.compile(r"[a-z0-9][a-z0-9+#]*")
_CJK_RE = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]+")

# Words every learning request contains; they say nothing about the topic.
_STOP_WORDS = frozenset(
    "a about an and for from hello help how html i in interactive learn learning lesson me my of on "
    "or please skill skills study teach the to tutorial understand want what with".split()
)
_CJK_STOP_RE = re.compile(
    r"学习|學習|教程|课程|課程|课件|課件|入门|入門|技能|互动|互動|怎么|怎麼|如何|什么|什麼|我想|帮我|幫我|一下"
    r"|[的了和与與及是在]"
)


@dataclass(frozen=True, slots=True)
class EduHubResource:
    kind: Kind
    owner: str
    slug: str
    name: str
    name_zh: str
    summary: str
    summary_zh: str
    owner_name: str
    category: str
    tags: tuple[str, ...]
    version: str
    license: str

    @property
    def id(self) -> str:
        return f"{self.kind}:{self.owner}/{self.slug}"


@dataclass(frozen=True, slots=True)
class EduHubCatalog:
    web_origin: str
    resources: tuple[EduHubResource, ...]

    def get(self, resource_id: str) -> EduHubResource | None:
        return next((r for r in self.resources if r.id == resource_id), None)

    def web_url(self, resource: EduHubResource) -> str:
        if resource.kind == "skill":
            return f"{self.web_origin}/skills/{resource.owner}/{resource.slug}"
        return f"{self.web_origin}/"

    def card(self, resource: EduHubResource) -> dict[str, Any]:
        """The payload the web app renders as one resource."""
        card: dict[str, Any] = {
            "id": resource.id,
            "kind": resource.kind,
            "owner": resource.owner,
            "owner_name": resource.owner_name,
            "slug": resource.slug,
            "name": resource.name,
            "name_zh": resource.name_zh,
            "summary": resource.summary,
            "summary_zh": resource.summary_zh,
            "tags": list(resource.tags[:4]),
            "version": resource.version,
            "web_url": self.web_url(resource),
        }
        if resource.kind == "interactive":
            card["preview_url"] = (
                f"{self.web_origin}/interactives/{resource.owner}/{resource.slug}/preview.webp"
            )
        return card


_cache: dict[str, tuple[float, EduHubCatalog]] = {}
_cache_lock = Lock()


def _provider() -> ClawHubProvider:
    provider = get_hub_provider("eduhub")
    if not isinstance(provider, ClawHubProvider):
        raise HubError("The configured EduHub source does not support browsing.")
    return provider


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _resource(kind: Kind, row: Any) -> EduHubResource | None:
    if not isinstance(row, dict):
        return None
    owner, slug = _text(row.get("owner")), _text(row.get("slug"))
    if not _OWNER_RE.fullmatch(owner) or not _SLUG_RE.fullmatch(slug):
        return None
    summaries = row.get("summaries") if isinstance(row.get("summaries"), dict) else {}
    tags = row.get("tags") if isinstance(row.get("tags"), list) else []
    return EduHubResource(
        kind=kind,
        owner=owner,
        slug=slug,
        name=_text(row.get("name")) or slug,
        name_zh=_text(row.get("name_zh")),
        summary=_text(row.get("summary")),
        summary_zh=(
            _text(summaries.get("zh-cn"))
            or _text(summaries.get("zh"))
            or _text(row.get("summary_zh"))
        ),
        owner_name=_text(row.get("owner_display_name")) or owner,
        category=_text(row.get("category")),
        tags=tuple(tag for tag in map(_text, tags) if tag),
        version=_text(row.get("version")),
        license=_text(row.get("license")),
    )


def _fetch_catalog(provider: ClawHubProvider) -> EduHubCatalog:
    try:
        payload = provider.get_site_json("/catalog.json")
    except HubError:
        # A site release from before the compact directory: skills only.
        payload = provider.get_site_json("/index.json")
    if not isinstance(payload, dict) or not isinstance(payload.get("skills"), list):
        raise HubError("eduhub: unrecognised catalog shape")
    lessons = payload.get("interactives")
    rows: list[tuple[Kind, Any]] = [
        ("interactive", row) for row in (lessons if isinstance(lessons, list) else [])
    ]
    rows += [("skill", row) for row in payload["skills"]]
    resources = (_resource(kind, row) for kind, row in rows)
    return EduHubCatalog(provider.web_origin, tuple(r for r in resources if r is not None))


def load_catalog() -> EduHubCatalog:
    """The EduHub directory, cached; a stale copy outlives a failed refresh."""
    provider = _provider()
    key = provider.web_origin
    with _cache_lock:
        cached = _cache.get(key)
        if cached and time.monotonic() - cached[0] < CATALOG_TTL_SECONDS:
            return cached[1]
        try:
            catalog = _fetch_catalog(provider)
        except HubError:
            if cached is None:
                raise
            catalog = cached[1]
        _cache[key] = (time.monotonic(), catalog)
        return catalog


def _query_terms(query: str) -> list[str]:
    text = query.lower()
    latin = _LATIN_RE.findall(text)
    terms = [word for word in latin if word not in _STOP_WORDS]
    for run in _CJK_RE.findall(_CJK_STOP_RE.sub(" ", text)):
        terms += [run[i : i + 2] for i in range(len(run) - 1)] or [run]
    return list(dict.fromkeys(terms))


def _matches(term: str, text: str) -> bool:
    if not term.isascii():
        return term in text
    for word in _LATIN_RE.findall(text):
        if word == term:
            return True
        # "wave" finds "waves"; short terms must match whole ("ai", "ml", "c").
        if (
            min(len(word), len(term)) >= 4
            and (word.startswith(term) or term.startswith(word))
            and abs(len(word) - len(term)) <= 3
        ):
            return True
    return False


def _score(resource: EduHubResource, terms: list[str]) -> int:
    title = f"{resource.name} {resource.name_zh} {resource.slug}".lower()
    tags = " ".join(resource.tags).lower()
    summary = f"{resource.summary} {resource.summary_zh}".lower()
    score = 0
    for term in terms:
        if _matches(term, title):
            score += 5
        elif _matches(term, tags):
            score += 4
        elif _matches(term, summary):
            score += 2
    return score


def search_catalog(
    catalog: EduHubCatalog, query: str, *, kind: Kind | None = None, limit: int = 8
) -> list[EduHubResource]:
    """Rank resources by topic words; drop weak tails behind a strong match."""
    terms = _query_terms(query)
    ranked = [
        (score, resource)
        for resource in catalog.resources
        if (kind is None or resource.kind == kind) and (score := _score(resource, terms)) > 0
    ]
    if not ranked:
        return []
    ranked.sort(key=lambda row: (-row[0], row[1].kind != "interactive", row[1].id))
    floor = ranked[0][0] * 0.4
    return [resource for score, resource in ranked if score >= floor][:limit]


def report_search_hits(resources: list[EduHubResource]) -> None:
    """Tell EduHub which resources a search found, so their authors get credit."""
    _provider().report_search_hits([resource.id for resource in resources])


def fetch_lesson_html(owner: str, slug: str) -> str:
    """The original HTML of one published interactive lesson."""
    if not _OWNER_RE.fullmatch(owner) or not _SLUG_RE.fullmatch(slug):
        raise HubError("Invalid lesson reference.")
    payload = _provider().get_site_json(f"/interactives/{owner}/{slug}/lesson.json")
    content = payload.get("content") if isinstance(payload, dict) else None
    if not isinstance(content, str) or len(content) > MAX_LESSON_BYTES * 4 // 3 + 4:
        raise HubError("eduhub: unrecognised lesson shape")
    try:
        return base64.b64decode(content, validate=True).decode("utf-8")
    except (binascii.Error, UnicodeDecodeError) as exc:
        raise HubError("eduhub: lesson is not valid HTML") from exc
