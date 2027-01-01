"""A temporarily unreachable page must not be treated as a deleted one (web sync)."""

from __future__ import annotations

from functools import partial
from pathlib import Path
from unittest.mock import AsyncMock

import httpx
import pytest

from deeptutor.knowledge.manager import KnowledgeBaseManager
from deeptutor.services.web_source import crawler, html_extractor, robots
from deeptutor.services.web_source.sync import sync_source

SEED = "https://example.com/docs/"


class Site:
    """An in-memory doc site: path -> links (200), status code, or response."""

    def __init__(self):
        self.pages: dict = {}
        self.dns_down = False

    def handler(self, request):
        page = self.pages.get(request.url.path, 404)
        if isinstance(page, Exception):
            raise page
        if isinstance(page, httpx.Response):
            return page
        if isinstance(page, int):
            return httpx.Response(page)
        links = "".join(f'<a href="{link}">{link}</a>' for link in page)
        return httpx.Response(200, text=f"<h1>{request.url.path}</h1>{links}")


@pytest.fixture
def kb(tmp_path, monkeypatch):
    site = Site()
    client = partial(httpx.AsyncClient, transport=httpx.MockTransport(site.handler))
    monkeypatch.setattr(
        crawler, "crawl_docs_site", partial(crawler.crawl_docs_site, client_factory=client)
    )
    monkeypatch.setattr(crawler, "_is_disallowed_host", lambda _: site.dns_down)
    monkeypatch.setattr(robots, "_is_disallowed_host", lambda _: False)
    monkeypatch.setattr(robots, "DEFAULT_REQUEST_INTERVAL_S", 0)
    monkeypatch.setattr(crawler, "_MAX_RETRIES", 0)
    monkeypatch.setattr(
        "deeptutor.knowledge.add_documents.add_documents", AsyncMock(return_value=1)
    )
    monkeypatch.setattr(
        "deeptutor.services.rag.service.RAGService.initialize", AsyncMock(return_value=True)
    )

    manager = KnowledgeBaseManager(base_dir=str(tmp_path / "kbs"))
    raw = manager.base_dir / "kb" / "raw"
    raw.mkdir(parents=True)
    manager.register_knowledge_base("kb")
    (manager.base_dir / "kb" / "metadata.json").write_text("{}", encoding="utf-8")
    manager.add_web_source("kb", SEED)

    async def sync(**kwargs):
        source = manager.get_web_sources("kb")[0]
        outcome = await sync_source("kb", source, base_dir=str(manager.base_dir), **kwargs)
        assert outcome.ok, outcome.error
        return outcome

    def stored():
        source = manager.get_web_sources("kb")[0]
        hashed = {Path(name).stem for name in source["page_hashes"]}
        assert hashed == {path.stem for path in raw.rglob("*.md")}
        return hashed

    return site, sync, stored


CHAIN = {"/docs/": ["/docs/a"], "/docs/a": ["/docs/b"], "/docs/b": []}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "failure",
    [
        408,
        429,
        500,
        503,
        520,
        httpx.ConnectTimeout("timed out"),
        httpx.Response(302),
        httpx.Response(302, headers={"location": "/docs/a"}),
    ],
    ids=["408", "429", "500", "503", "520", "timeout", "bad-redirect", "redirect-loop"],
)
async def test_unreachable_page_keeps_known_pages_until_a_complete_sync(kb, failure, caplog):
    site, sync, stored = kb
    site.pages = dict(CHAIN)
    await sync()
    assert stored() == {"docs", "a", "b"}

    site.pages = {"/docs/": ["/docs/a", "/docs/new"], "/docs/a": failure, "/docs/new": []}
    outcome = await sync()
    assert (outcome.pages_added, outcome.pages_updated, outcome.pages_removed) == (1, 1, 0)
    assert stored() == {"docs", "a", "b", "new"}
    assert "Partial crawl" in caplog.text

    site.pages = {"/docs/": ["/docs/a"], "/docs/a": [], "/docs/b": [], "/docs/new": []}
    outcome = await sync()
    assert outcome.pages_removed == 2
    assert stored() == {"docs", "a"}


@pytest.mark.asyncio
async def test_dns_failure_after_the_seed_keeps_known_pages(kb):
    site, sync, stored = kb
    site.pages = dict(CHAIN)
    await sync()

    class DnsDropsAfterSeed(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b'<h1>seed</h1><a href="/docs/a">a</a>'
            site.dns_down = True

    site.pages = {"/docs/": httpx.Response(200, stream=DnsDropsAfterSeed())}
    await sync()
    assert stored() == {"docs", "a", "b"}


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [404, 410])
async def test_gone_page_and_its_orphans_are_removed(kb, status):
    site, sync, stored = kb
    site.pages = dict(CHAIN)
    await sync()

    site.pages = {"/docs/": ["/docs/a"], "/docs/a": status, "/docs/b": []}
    assert (await sync()).pages_removed == 2
    assert stored() == {"docs"}


@pytest.mark.asyncio
async def test_partial_crawl_still_removes_a_page_the_server_says_is_gone(kb):
    site, sync, stored = kb
    site.pages = {
        "/docs/": ["/docs/a", "/docs/c", "/docs/moved"],
        "/docs/a": [],
        "/docs/c": [],
        "/docs/moved": [],
    }
    await sync()

    site.pages["/docs/a"] = 503
    site.pages["/docs/c"] = 404
    site.pages["/docs/moved"] = httpx.Response(301, headers={"location": "/docs/nowhere"})
    assert (await sync()).pages_removed == 2
    assert stored() == {"docs", "a"}


@pytest.mark.asyncio
async def test_page_limit_does_not_delete_pages_pushed_past_it(kb):
    site, sync, stored = kb
    site.pages = {"/docs/": ["/docs/a", "/docs/b"], "/docs/a": [], "/docs/b": []}
    await sync(max_pages=3)

    site.pages["/docs/"] = ["/docs/new", "/docs/a", "/docs/b"]
    site.pages["/docs/new"] = []
    assert (await sync(max_pages=3)).pages_removed == 0
    assert stored() == {"docs", "a", "b", "new"}


@pytest.mark.asyncio
async def test_unreachable_robots_on_a_redirect_origin_keeps_the_page(kb, monkeypatch):
    site, sync, stored = kb
    site.pages = dict(CHAIN)
    await sync()

    async def unreachable(self, url):
        return robots.RobotsPolicy(available="other.example" not in url)

    monkeypatch.setattr(robots.CrawlAccess, "_fetch_policy", unreachable)
    site.pages["/docs/a"] = httpx.Response(
        302, headers={"location": "https://other.example/docs/a"}
    )
    assert (await sync()).pages_removed == 0
    assert stored() == {"docs", "a", "b"}


@pytest.mark.asyncio
@pytest.mark.parametrize("reason", ["unlinked", "robots", "forbidden", "depth"])
async def test_complete_crawl_still_removes_pages_it_no_longer_reaches(kb, reason):
    site, sync, stored = kb
    site.pages = {"/docs/": ["/docs/a"], "/docs/a": []}
    await sync()

    kwargs = {}
    if reason == "unlinked":
        site.pages["/docs/"] = []
    elif reason == "robots":
        site.pages["/robots.txt"] = httpx.Response(200, text="User-agent: *\nDisallow: /docs/a")
    elif reason == "forbidden":
        site.pages["/docs/a"] = 403
    else:
        kwargs["max_depth"] = 0
    assert (await sync(**kwargs)).pages_removed == 1
    assert stored() == {"docs"}


def redirect(location, status=301):
    return httpx.Response(status, headers={"location": location})


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "hops,removed",
    [
        ((301,), 1),
        ((308,), 1),
        ((301, 308), 1),
        ((302,), 0),
        ((303,), 0),
        ((307,), 0),
        ((301, 302), 0),
    ],
)
async def test_partial_crawl_drops_only_permanently_moved_addresses(kb, hops, removed):
    site, sync, stored = kb
    site.pages = {"/docs/": ["/docs/old"], "/docs/old": []}
    await sync()

    path = ["/docs/old", "/docs/mid"][: len(hops)] + ["/docs/new"]
    site.pages = {"/docs/": ["/docs/old", "/docs/down"], "/docs/down": 503, "/docs/new": []}
    for source, target, status in zip(path, path[1:], hops):
        site.pages[source] = redirect(target, status)
    assert (await sync()).pages_removed == removed
    assert stored() == {"docs", "new"} | (set() if removed else {"old"})


@pytest.mark.asyncio
async def test_permanent_redirect_to_an_unreachable_target_keeps_the_page(kb):
    site, sync, stored = kb
    site.pages = {"/docs/": ["/docs/old"], "/docs/old": []}
    await sync()

    site.pages["/docs/old"] = redirect("/docs/new")
    site.pages["/docs/new"] = 503
    assert (await sync()).pages_removed == 0
    assert stored() == {"docs", "old"}


@pytest.mark.asyncio
async def test_404_on_a_variant_does_not_beat_a_temporary_failure(kb):
    site, sync, stored = kb
    site.pages = {"/docs/": ["/docs/a"], "/docs/a": []}
    await sync()

    site.pages = {"/docs/": ["/docs/a", "/docs/a/"], "/docs/a": 503, "/docs/a/": 404}
    assert (await sync()).pages_removed == 0
    assert stored() == {"docs", "a"}


@pytest.mark.asyncio
async def test_404_outside_the_crawled_site_does_not_remove_a_page(kb):
    site, sync, stored = kb
    site.pages = {"/docs/": ["/docs/b"], "/docs/b": ["/docs/a"], "/docs/a": []}
    await sync()

    site.pages = {
        "/docs/": ["/docs/b", "/docs/y"],
        "/docs/b": 503,
        "/docs/y": redirect("https://other.example/docs/a", 302),
    }
    assert (await sync()).pages_removed == 0
    assert stored() == {"docs", "a", "b"}


@pytest.mark.asyncio
async def test_dns_failure_after_a_response_keeps_known_pages(kb, monkeypatch):
    site, sync, stored = kb
    site.pages = dict(CHAIN)
    await sync()

    answers: list[bool] = []
    monkeypatch.setattr(
        crawler, "_is_disallowed_host", lambda _: answers.pop() if answers else False
    )

    class DnsDropsOnResponse(dict):
        def get(self, path, default=None):
            if path == "/docs/a":
                answers.append(True)
            return super().get(path, default)

    site.pages = DnsDropsOnResponse(CHAIN)
    assert (await sync()).pages_removed == 0
    assert stored() == {"docs", "a", "b"}


@pytest.mark.asyncio
async def test_page_that_fails_to_process_keeps_known_pages(kb, monkeypatch):
    site, sync, stored = kb
    site.pages = dict(CHAIN)
    await sync()

    extract_headings = html_extractor.extract_headings

    def fail_on_a(body):
        if "/docs/a" in body.splitlines()[0]:
            raise RuntimeError("cannot process")
        return extract_headings(body)

    monkeypatch.setattr(html_extractor, "extract_headings", fail_on_a)
    assert (await sync()).pages_removed == 0
    assert stored() == {"docs", "a", "b"}
