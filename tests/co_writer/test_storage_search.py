"""Searching the notebook's page list: the whole body, as it reads on screen."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from deeptutor.api.routers import co_writer
from deeptutor.co_writer.storage import CoWriterStorage
from tests.notes.test_block_pages import Paths, block

FILLER = "Opening text that fills the card preview. " * 10


@pytest.fixture
def storage(tmp_path):
    return CoWriterStorage(Paths(tmp_path))


@pytest.fixture
def client(storage, monkeypatch):
    monkeypatch.setattr(co_writer, "get_co_writer_storage", lambda: storage)
    app = FastAPI()
    app.include_router(co_writer.router, prefix="/api")
    return TestClient(app)


def found(storage, query):
    return [summary.title for summary in storage.list_documents(query)]


def text(value, **styles):
    return {"type": "text", "text": value, "styles": styles}


def test_finds_table_cells_past_the_preview(storage):
    table = {
        "id": "t",
        "type": "table",
        "props": {},
        "content": {
            "type": "tableContent",
            "rows": [
                {"cells": [[text("第一次红")], [text("a|b")]]},
                {"cells": [[text("第二"), text("次红", bold=True)], {"content": [text("Last")]}]},
            ],
        },
        "children": [],
    }
    storage.create_document(title="Table", blocks=[block(text=FILLER), table])
    storage.create_document(title="Other", blocks=[block(text=FILLER)])
    for query in ("第一次红", "第二次红", "a|b", "LAST"):
        assert found(storage, query) == ["Table"], query
    assert "第二次红" not in storage.list_documents("第二次红")[0].preview


@pytest.mark.parametrize(
    ("body", "hits", "misses"),
    [
        (
            "See [the source](https://example.com/hidden).",
            ["the source"],
            ["example.com", "hidden"],
        ),
        ("![My chart](/api/documents/a/assets/b.png)", ["my chart"], ["assets"]),
        ("Some **bo**ld and *ital*ic `co`de", ["bold", "italic", "code"], ["**bo**x"]),
        ("2*3 and a<b, c>d and __init__", ["2*3", "a<b, c>d", "__init__"], []),
        ("```python\nprint('shown')\n```", ["print('shown')"], ["python"]),
        ("Two   spaces", ["two spaces", "  TWO spaces  "], ["twospaces"]),
        ("| A | B |\n| --- | --- |\n| c | d |", ["c", "d"], ["---"]),
        ("Straße", ["STRASSE"], []),
        ("(.*)[unclosed", ["(.*)", "[unclosed"], [".+"]),
    ],
)
def test_matches_what_a_reader_sees(storage, body, hits, misses):
    storage.create_document(title="Page", content=f"{FILLER}\n\n{body}")
    for query in hits:
        assert found(storage, query) == ["Page"], query
    for query in misses:
        assert found(storage, query) == [], query


def test_blank_queries_list_every_page_and_order_is_kept(storage):
    first = storage.create_document(title="First", content="shared")
    storage.create_document(title="Second", content="shared")
    storage.update_document(first.id, content="shared again")
    for query in ("", "   ", "shared"):
        assert found(storage, query) == ["First", "Second"], repr(query)
    assert found(storage, "SECOND") == ["Second"]


def test_route_returns_the_list_shape_without_the_body(client, storage):
    storage.create_document(title="Hit", content=f"{FILLER}\n\nneedle")
    storage.create_document(title="Miss", content=FILLER)
    listed = client.get("/api/documents").json()["documents"]
    response = client.get("/api/documents", params={"q": " Needle "})
    assert response.status_code == 200, response.text
    assert set(response.json()) == {"documents"}
    (hit,) = response.json()["documents"]
    assert hit == next(row for row in listed if row["title"] == "Hit")
    assert "needle" not in response.text
    assert len(client.get("/api/documents", params={"q": " "}).json()["documents"]) == 2
    assert client.get("/api/documents", params={"q": "x" * 201}).status_code == 422


def test_search_stays_inside_its_own_store(tmp_path):
    mine, theirs = CoWriterStorage(Paths(tmp_path / "a")), CoWriterStorage(Paths(tmp_path / "b"))
    theirs.create_document(title="Theirs", content="secret")
    assert found(mine, "secret") == []
    assert found(theirs, "secret") == ["Theirs"]


@pytest.mark.asyncio
async def test_dashboard_can_still_call_the_route_directly(storage, monkeypatch):
    monkeypatch.setattr(co_writer, "get_co_writer_storage", lambda: storage)
    storage.create_document(title="Page", content="body")
    assert [row.title for row in (await co_writer.list_documents())["documents"]] == ["Page"]
