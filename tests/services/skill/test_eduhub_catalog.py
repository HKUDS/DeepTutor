"""EduHub catalog search, lesson loading and the two chat tools."""

from __future__ import annotations

import asyncio
import base64
import json

import httpx
import pytest

from deeptutor.services.skill import eduhub_catalog as module
from deeptutor.services.skill.hub import ClawHubProvider, HubError, get_hub_provider
from deeptutor.tools import eduhub as eduhub_tool
from deeptutor.tools.eduhub import RESOURCES_META_KEY, EduHubPresentTool, EduHubSearchTool

ORIGIN = "https://hub.example/eduhub"
LESSON = "<!doctype html><title>波</title>"
WAVE = {
    "slug": "wave-lab",
    "owner": "HKUDS",
    "name": "Wave interference",
    "name_zh": "波的干涉",
    "summary": "Slide two waves out of phase.",
    "summary_zh": "改变两列波的相位差。",
    "category": "stem",
    "tags": ["physics", "waves", "物理"],
    "version": "1.0.0",
}
CALCULUS = {
    "slug": "calculus-teacher",
    "owner": "deeptutor",
    "owner_display_name": "DeepTutor",
    "name": "Calculus teacher",
    "summary": "Step-by-step calculus.",
    "summaries": {"zh": "一步步学微积分。"},
    "tags": ["math"],
    "version": "2.0.0",
}
WAVE_ID = "interactive:HKUDS/wave-lab"
CALCULUS_ID = "skill:deeptutor/calculus-teacher"


class Site:
    def __init__(self) -> None:
        self.files: dict[str, object] = {
            "/eduhub/catalog.json": {
                "skills": [CALCULUS, {"slug": "../evil", "owner": "x"}, "junk"],
                "interactives": [WAVE],
            },
            "/eduhub/interactives/HKUDS/wave-lab/lesson.json": {
                "content": base64.b64encode(LESSON.encode()).decode()
            },
        }
        self.requests: list[str] = []
        self.posted: list[tuple[str, object]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            self.posted.append((request.url.path, json.loads(request.content)))
            return httpx.Response(204)
        self.requests.append(request.url.path)
        body = self.files.get(request.url.path)
        return httpx.Response(404) if body is None else httpx.Response(200, json=body)


@pytest.fixture
def site(monkeypatch: pytest.MonkeyPatch) -> Site:
    site = Site()
    provider = ClawHubProvider(
        "eduhub",
        base_url=f"{ORIGIN}/api/v1",
        client=httpx.Client(transport=httpx.MockTransport(site)),
    )
    monkeypatch.setattr(module, "get_hub_provider", lambda _name: provider)
    monkeypatch.setattr(module, "_cache", {})
    return site


def _ids(query: str, **kwargs) -> list[str]:
    return [r.id for r in module.search_catalog(module.load_catalog(), query, **kwargs)]


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("learn calculus", [CALCULUS_ID]),
        ("我想学习微积分", [CALCULUS_ID]),
        ("how do I study wave physics", [WAVE_ID]),
        ("波的干涉", [WAVE_ID]),
        ("kubernetes", []),
        ("learn 学习", []),
    ],
)
def test_search_matches_topic_words_in_both_languages(site, query, expected) -> None:
    assert _ids(query) == expected


def test_search_can_be_limited_to_one_kind(site) -> None:
    assert _ids("waves calculus", kind="skill") == [CALCULUS_ID]


def test_invalid_rows_are_dropped_and_the_catalog_is_cached(site) -> None:
    assert len(module.load_catalog().resources) == 2
    module.load_catalog()
    assert site.requests == ["/eduhub/catalog.json"]


def test_stale_catalog_outlives_a_failed_refresh(site, monkeypatch) -> None:
    first = module.load_catalog()
    site.files.clear()
    monkeypatch.setattr(module, "CATALOG_TTL_SECONDS", 0.0)
    assert module.load_catalog() is first


def test_older_site_release_still_serves_skills(site) -> None:
    del site.files["/eduhub/catalog.json"]
    site.files["/eduhub/index.json"] = {"skills": [CALCULUS]}
    assert [r.id for r in module.load_catalog().resources] == [CALCULUS_ID]


def test_lesson_html_is_decoded_and_references_are_checked(site) -> None:
    assert module.fetch_lesson_html("HKUDS", "wave-lab") == LESSON
    before = len(site.requests)
    with pytest.raises(HubError):
        module.fetch_lesson_html("HKUDS", "../../api")
    assert len(site.requests) == before
    with pytest.raises(HubError):
        module.fetch_lesson_html("HKUDS", "missing")


@pytest.mark.asyncio
async def test_search_tool_lists_candidates_without_cards(site) -> None:
    result = await EduHubSearchTool().execute(query="waves")
    assert result.success and WAVE_ID in result.content
    assert RESOURCES_META_KEY not in result.metadata


@pytest.mark.asyncio
async def test_present_tool_emits_resources_without_lesson_html(site) -> None:
    result = await EduHubPresentTool().execute(ids=[CALCULUS_ID, WAVE_ID])
    payload = result.metadata[RESOURCES_META_KEY]
    skill, lesson = payload["items"]
    assert skill["web_url"] == f"{ORIGIN}/skills/deeptutor/calculus-teacher"
    assert skill["summary_zh"] == "一步步学微积分。"
    assert lesson["preview_url"] == f"{ORIGIN}/interactives/HKUDS/wave-lab/preview.webp"
    assert LESSON not in result.content


@pytest.mark.asyncio
async def test_a_search_credits_what_it_found_without_the_query(site) -> None:
    await EduHubSearchTool().execute(query="kubernetes")
    await EduHubSearchTool().execute(query="waves")
    await asyncio.gather(*eduhub_tool._reports)
    assert site.posted == [("/eduhub/api/v1/search-hits", {"resources": [WAVE_ID]})]


@pytest.mark.asyncio
async def test_present_tool_shows_nothing_for_an_invented_id(site) -> None:
    result = await EduHubPresentTool().execute(ids=[WAVE_ID, "skill:nobody/nothing"])
    assert not result.success and not result.metadata


@pytest.mark.asyncio
async def test_tools_report_an_unreachable_hub(site) -> None:
    site.files.clear()
    result = await EduHubSearchTool().execute(query="waves")
    assert not result.success and "unavailable" in result.content


def test_settings_naming_the_retired_registry_use_the_current_catalog(monkeypatch) -> None:
    from deeptutor.services.skill import hub

    monkeypatch.setattr(
        hub,
        "_load_hub_settings",
        lambda: {"eduhub": {"type": "clawhub", "base_url": "https://eduhub.deeptutor.info/api/v1"}},
    )
    assert get_hub_provider("eduhub").web_origin == "https://deeptutor.info/eduhub"
