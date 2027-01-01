"""Language Reading API workflows with real scoped stores."""

import asyncio
import json
from unittest.mock import AsyncMock

from fastapi import FastAPI
from fastapi.testclient import TestClient
import httpx
import pytest

from deeptutor.api.routers import language_reading
from deeptutor.language import imports, llm, translator
from deeptutor.language.seed import EXAMPLE_ID
from deeptutor.language.storage import LanguageReadingStore
from deeptutor.multi_user import learning_access
from deeptutor.multi_user.models import CurrentUser, UserScope
from deeptutor.multi_user.paths import user_context
from deeptutor.reading.catalog_store import ReadingCatalogStore
from deeptutor.reading.store import ReadingStore
from deeptutor.tools import web_fetch
from deeptutor.tools.web_fetch import FetchOutcome, fetch_url_as_markdown

API = "/api/language/reading"
AID = f"{EXAMPLE_ID}-1"
DETAIL = f"{API}/documents/{EXAMPLE_ID}/articles/{AID}"
IMMERSIVE = f"{API}/articles/{AID}/immersive-translation"
PARAS = ["The night train left on time.", "Two hours later, dawn broke."]


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.delenv("DEEPTUTOR_WORKSPACE_ROOT", raising=False)
    user = CurrentUser("reader", "reader", "admin", UserScope("admin", "reader", tmp_path))
    app = FastAPI()
    app.include_router(language_reading.router, prefix=API)
    with user_context(user), TestClient(app) as browser:
        yield browser


@pytest.fixture
def split_model(monkeypatch):
    async def answer(*, prompt, **kwargs):
        paragraphs = json.loads(prompt)["paragraphs"]
        return json.dumps(
            {
                "articles": [
                    {
                        "title": f"Part {p['index'] + 1}",
                        "start_paragraph": p["index"],
                        "end_paragraph": p["index"],
                    }
                    for p in paragraphs
                ]
            }
        )

    model = AsyncMock(side_effect=answer)
    monkeypatch.setattr(llm, "complete", model)
    return model


def imported_content(client, response, kind):
    assert response.status_code == 201, response.text
    doc = response.json()
    assert doc["source_type"] == kind and doc["goal_prompt"] == "Follow the journey"
    articles = [
        client.get(f"{API}/documents/{doc['document_id']}/articles/{a['article_id']}").json()[
            "article"
        ]["content"]
        for a in doc["articles"]
    ]
    assert (
        next(
            d
            for d in client.get(API + "/documents").json()
            if d["document_id"] == doc["document_id"]
        )
        == doc
    )
    return articles


def test_url_import_reads_public_page_and_strips_navigation(client, monkeypatch, split_model):
    html = "<html><head><title>Night train</title></head><body><nav>Site menu</nav><article>" + (
        "<h1>Night train</h1><p>The <strong>night</strong> train left on time.</p>"
        "<p>Two hours later, <a href='/sun'>dawn</a> broke.</p></article></body></html>"
    )

    monkeypatch.setattr(
        web_fetch.socket, "getaddrinfo", lambda *_: [(0, 0, 0, "", ("93.184.216.34", 0))]
    )
    calls = []

    def serve(request):
        calls.append(request.url.host)
        return httpx.Response(200, text=html, headers={"content-type": "text/html"})

    async def fetch(url, **kwargs):
        return await fetch_url_as_markdown(
            url,
            **kwargs,
            backend="local",
            client_factory=lambda **_: httpx.AsyncClient(transport=httpx.MockTransport(serve)),
        )

    monkeypatch.setattr(imports, "fetch_url_as_markdown", fetch)
    res = client.post(
        API + "/documents/url",
        json={"url": "https://example.org/story", "goal_prompt": "Follow the journey"},
    )
    assert imported_content(client, res, "url") == PARAS
    assert calls == ["example.org"]
    assert res.json()["title"] == "Night train"
    split_model.assert_awaited_once()


@pytest.mark.parametrize("redirect", [False, True])
def test_url_import_rejects_private_hosts_and_redirects(client, monkeypatch, split_model, redirect):
    def resolve(host, *_):
        ip = "93.184.216.34" if host == "example.org" else "127.0.0.1"
        return [(0, 0, 0, "", (ip, 0))]

    visited = []

    def serve(request):
        visited.append(request.url.host)
        return httpx.Response(302, headers={"location": "https://private.example.org/story"})

    async def fetch(url, **kwargs):
        return await fetch_url_as_markdown(
            url,
            **kwargs,
            backend="local",
            client_factory=lambda **_: httpx.AsyncClient(transport=httpx.MockTransport(serve)),
        )

    monkeypatch.setattr(web_fetch.socket, "getaddrinfo", resolve)
    monkeypatch.setattr(imports, "fetch_url_as_markdown", fetch)
    host = "example.org" if redirect else "private.example.org"
    response = client.post(API + "/documents/url", json={"url": f"https://{host}/story"})
    assert response.status_code == 422
    assert visited == (["example.org"] if redirect else [])
    assert len(client.get(API + "/documents").json()) == 1
    split_model.assert_not_awaited()


@pytest.mark.parametrize(
    "outcome",
    [
        FetchOutcome(ok=False, error="Unavailable"),
        FetchOutcome(ok=True, markdown="part", truncated=True),
        FetchOutcome(ok=True, markdown="# Only title", title="Only title"),
    ],
)
def test_failed_web_source_does_not_leave_a_document(client, monkeypatch, split_model, outcome):
    monkeypatch.setattr(imports, "fetch_url_as_markdown", AsyncMock(return_value=outcome))
    assert (
        client.post(API + "/documents/url", json={"url": "https://example.org/story"}).status_code
        == 422
    )
    assert client.post(API + "/documents/url", json={"url": "not a URL"}).status_code == 422
    assert len(client.get(API + "/documents").json()) == 1
    split_model.assert_not_awaited()


def test_paste_import_normalizes_paragraphs_before_splitting(client, split_model):
    res = client.post(
        API + "/documents/text",
        json={
            "title": "Night train",
            "text": "\r\n \r\n".join(PARAS),
            "goal_prompt": "Follow the journey",
        },
    )
    assert imported_content(client, res, "text") == PARAS
    assert [
        p["head"] for p in json.loads(split_model.await_args.kwargs["prompt"])["paragraphs"]
    ] == PARAS
    assert client.delete(API + "/documents/" + res.json()["document_id"]).status_code == 204


def test_library_import_lists_ready_aliases_and_legacy_materials_without_writing(
    client, split_model
):
    source = ReadingStore()
    assert client.get(API + "/library/materials").json() == []
    assert not (source.root / "_catalog.sqlite3").exists()
    legacy = source.ingest_units("ab123456", filename="legacy.txt", units=["Earlier reading"])
    stored = source.ingest_units("aa123456", filename="train.txt", units=PARAS)
    catalog = ReadingCatalogStore(source.root)

    def register(mid, status, mode):
        catalog.upsert_material(
            content_id=stored.material_id,
            material_id=mid,
            filename="train.txt",
            title="Library train",
            source_kind="file",
            status=status,
            render_mode=mode,
        )

    alias = "rm_a12bc34de567"
    queued = "rm_b12bc34de567"
    register(alias, "ready", "text")
    register(queued, "queued", "text")
    register("rm_c12bc34de567", "ready", "video")
    before = catalog.db_path.read_bytes()
    listed = client.get(API + "/library/materials").json()
    assert {v["material_id"] for v in listed} == {alias, legacy.material_id}
    response = client.post(
        API + "/documents/library", json={"material_id": alias, "goal_prompt": "Follow the journey"}
    )
    assert imported_content(client, response, "library") == PARAS
    split_model.assert_awaited_once()
    for mid in [stored.material_id, queued, "rm_c12bc34de567", "rm_deadbeefd00d"]:
        assert client.post(API + "/documents/library", json={"material_id": mid}).status_code == 404
    assert client.delete(API + "/documents/" + response.json()["document_id"]).status_code == 204
    assert source.unit_text(alias, 1) == PARAS[0]
    assert before == catalog.db_path.read_bytes()


def test_library_and_imports_obey_account_grants(client, monkeypatch, split_model):
    manifest = ReadingStore().ingest_units("abcdef1234", filename="private.txt", units=PARAS)
    policy = {"reading": {"allow_upload": False, "material_ids": [], "extensions": []}}
    monkeypatch.setattr(learning_access, "current_learning_policy", lambda: policy)
    assert client.get(API + "/library/materials").json() == []
    for path, body in [
        ("url", {"url": "https://example.org/story"}),
        ("text", {"title": "A", "text": "B"}),
        ("library", {"material_id": manifest.material_id}),
    ]:
        assert client.post(f"{API}/documents/{path}", json=body).status_code == 403
    policy["reading"]["allow_upload"] = True
    assert (
        client.post(
            API + "/documents/library", json={"material_id": manifest.material_id}
        ).status_code
        == 403
    )
    split_model.assert_not_awaited()


def test_older_material_without_character_count_can_be_reused(client, split_model):
    source = ReadingStore()
    material = source.ingest_units("ab12ab12", filename="early.txt", units=PARAS)
    manifest_file = source.root / material.material_id / "manifest.json"
    manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
    manifest.pop("char_count")
    manifest_file.write_text(json.dumps(manifest), encoding="utf-8")
    response = client.post(
        API + "/documents/library",
        json={"material_id": material.material_id, "goal_prompt": "Follow the journey"},
    )
    assert imported_content(client, response, "library") == PARAS


def test_assigned_library_copy_follows_the_source_grant(client, monkeypatch, split_model):
    original = ReadingStore().ingest_units("abc123de", filename="assigned.txt", units=PARAS)
    policy = {
        "reading": {
            "material_ids": [original.material_id],
            "allow_upload": True,
            "extensions": ["translation"],
        }
    }
    monkeypatch.setattr(learning_access, "current_learning_policy", lambda: policy)
    response = client.post(API + "/documents/library", json={"material_id": original.material_id})
    assert response.status_code == 201
    doc = response.json()
    url = f"{API}/documents/{doc['document_id']}/articles/{doc['articles'][0]['article_id']}"
    assert client.get(url).json()["article"]["content"] == PARAS[0]
    assert [d["document_id"] for d in client.get(API + "/documents").json()] == [doc["document_id"]]
    policy["reading"]["material_ids"] = []
    assert client.get(API + "/documents").json() == []
    assert client.get(url).status_code == 403


def translations(count):
    return {
        "paragraphs": [
            {"index": i, "translation": f"第{i + 1}段的中文译文。"} for i in range(count)
        ]
    }


def test_bilingual_result_persists_and_obeys_translation_grant(client, monkeypatch):
    detail = client.get(DETAIL).json()
    assert detail["immersive_translation"] is None
    source = detail["article"]["content"].split("\n\n")
    expected = translations(len(source))
    model = AsyncMock(return_value=json.dumps(expected))
    monkeypatch.setattr(llm, "complete", model)
    assert client.post(IMMERSIVE).json() == expected
    assert json.loads(model.await_args.kwargs["prompt"])["paragraphs"] == [
        {"index": i, "text": p} for i, p in enumerate(source)
    ]
    assert client.post(IMMERSIVE).json() == expected
    assert client.get(DETAIL).json()["immersive_translation"] == expected
    assert LanguageReadingStore().immersive_translation(AID).model_dump() == expected
    model.assert_awaited_once()
    monkeypatch.setattr(
        learning_access,
        "current_learning_policy",
        lambda: {"reading": {"material_ids": ["*"], "extensions": []}},
    )
    assert client.post(IMMERSIVE).status_code == 403
    assert client.get(DETAIL).json()["immersive_translation"] is None


@pytest.mark.parametrize("problem", ["missing", "duplicate", "reordered", "wrong_type", "blank"])
def test_bad_paragraph_alignment_retries_and_never_caches_partial_output(
    client, monkeypatch, problem
):
    count = len(client.get(DETAIL).json()["article"]["content"].split("\n\n"))
    invalid = translations(count)["paragraphs"]
    if problem == "missing":
        invalid.pop()
    if problem == "duplicate":
        invalid[-1]["index"] = 0
    if problem == "reordered":
        invalid.reverse()
    if problem == "wrong_type":
        invalid[0]["index"] = "0"
    if problem == "blank":
        invalid[0]["translation"] = " "
    bad = json.dumps({"paragraphs": invalid})
    expected = translations(count)
    model = AsyncMock(side_effect=[bad, bad, bad, json.dumps(expected)])
    monkeypatch.setattr(llm, "complete", model)
    assert client.post(IMMERSIVE).status_code == 502
    assert client.get(DETAIL).json()["immersive_translation"] is None
    assert client.post(IMMERSIVE).json() == expected
    assert model.await_count == 4


@pytest.mark.asyncio
async def test_two_cold_requests_share_one_bilingual_generation(tmp_path, monkeypatch):
    store = LanguageReadingStore(tmp_path)
    article = store.article(AID)
    model = AsyncMock(return_value=json.dumps(translations(len(article.content.split("\n\n")))))
    monkeypatch.setattr(llm, "complete", model)
    a, b = await asyncio.gather(
        *(translator.translate_paragraphs(store, article) for _ in range(2))
    )
    assert a == b
    model.assert_awaited_once()
