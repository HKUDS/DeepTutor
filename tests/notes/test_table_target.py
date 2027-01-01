"""A table as what a conversation is about, and as what a suggestion replaces."""

import copy
import json
from types import SimpleNamespace

import pytest

from deeptutor.capabilities.notes.capability import NotesCapability
import deeptutor.capabilities.notes.tools as tools
from deeptutor.co_writer.storage import CoWriterStorage, RevisionConflict
from deeptutor.notes.proposals import propose, review
from deeptutor.notes.threads import anchor_thread, thread_anchor_context
from tests.notes.test_block_pages import Paths, block


@pytest.fixture
def store(tmp_path):
    return CoWriterStorage(Paths(tmp_path))


def text(value):
    return [{"type": "text", "text": value, "styles": {}}]


def styled(value, **props):
    return {
        "type": "tableCell",
        "props": {"colspan": 1, "rowspan": 1, **props},
        "content": text(value),
    }


def table(rows, **content):
    return {
        "id": "grid",
        "type": "table",
        "props": {"textColor": "default"},
        "content": {"type": "tableContent", "rows": [{"cells": row} for row in rows], **content},
        "children": [],
    }


def formatted():
    return table(
        [[styled("A"), styled("B")], [styled("c", backgroundColor="red"), styled("d")]],
        columnWidths=[120, None],
        headerRows=1,
    )


def from_markdown(rows):
    """What the editor parses a Markdown table into: plain cells, its own id."""
    return [{**table([[text(cell) for cell in row] for row in rows]), "id": "new"}]


def accept(store, doc, blocks):
    made = propose(store, doc.id, operation="replace", block_id="grid", markdown="| table |")
    return review(store, doc.id, made["id"], accept=True, blocks=blocks).blocks[0]


def values(result):
    return [
        [
            "".join(part["text"] for part in (cell["content"] if isinstance(cell, dict) else cell))
            for cell in row["cells"]
        ]
        for row in result["content"]["rows"]
    ]


def test_a_markdown_rewrite_of_the_same_grid_keeps_its_formatting(store):
    doc = store.create_document(blocks=[formatted(), block()])
    result = accept(store, doc, from_markdown([["A", "B"], ["better", "d"]]))
    assert result["id"] == "grid"
    assert values(result) == [["A", "B"], ["better", "d"]]
    assert result["content"]["columnWidths"] == [120, None]
    assert result["content"]["headerRows"] == 1
    assert result["content"]["rows"][1]["cells"][0]["props"]["backgroundColor"] == "red"
    assert store.load_document(doc.id).blocks[1]["id"] == "a"


def test_an_added_row_keeps_the_columns_but_guesses_no_cell_colors(store):
    doc = store.create_document(blocks=[formatted()])
    result = accept(store, doc, from_markdown([["A", "B"], ["new", "row"], ["c", "d"]]))
    assert values(result) == [["A", "B"], ["new", "row"], ["c", "d"]]
    assert result["content"]["columnWidths"] == [120, None]
    assert "red" not in json.dumps(result)


def test_a_different_number_of_columns_is_taken_as_written(store):
    doc = store.create_document(blocks=[formatted()])
    written = from_markdown([["A", "B", "C"]])
    result = accept(store, doc, copy.deepcopy(written))
    assert result == {**written[0], "id": "grid"}


def test_complete_blocks_are_taken_as_the_suggestion_has_them(store):
    doc = store.create_document(blocks=[formatted()])
    written = [{**table([[styled("A"), styled("B")], [styled("c"), styled("d")]]), "id": "new"}]
    made = propose(
        store, doc.id, operation="replace", block_id="grid", blocks=copy.deepcopy(written)
    )
    result = review(store, doc.id, made["id"], accept=True).blocks[0]
    assert result == {**written[0], "id": "grid"}


def test_merged_cells_are_not_replaced_from_markdown(store):
    merged = table([[styled("wide", colspan=2)], [text("c"), text("d")]])
    doc = store.create_document(blocks=[merged])
    with pytest.raises(ValueError, match="merged cells"):
        propose(store, doc.id, operation="replace", block_id="grid", markdown="| a | b |")
    propose(store, doc.id, operation="replace", block_id="grid", blocks=[copy.deepcopy(merged)])
    propose(store, doc.id, operation="insert", block_id="grid", markdown="Below")
    propose(store, doc.id, operation="comment", block_id="grid", explanation="Check this")
    assert store.load_document(doc.id).blocks == doc.blocks


def test_a_table_edited_since_is_not_replaced(store):
    doc = store.create_document(blocks=[formatted()])
    made = propose(store, doc.id, operation="replace", block_id="grid", markdown="| x |")
    edited = formatted()
    edited["content"]["rows"][0]["cells"][0]["content"] = text("typed")
    store.update_document(doc.id, blocks=[edited], expected_revision=0)
    with pytest.raises(RevisionConflict):
        review(store, doc.id, made["id"], accept=True, blocks=from_markdown([["x", "y"]]))


def test_the_model_is_told_the_conversation_is_about_the_whole_table(store):
    doc = store.create_document(blocks=[formatted(), block()])
    anchor_thread(store, doc.id, session_id="s", block_id="grid")
    english = thread_anchor_context(store, doc.id, "s", zh=False)
    assert "whole table" in english and "not known" in english
    assert '""' not in english and "better" not in english and "| c | d |" in english
    chinese = thread_anchor_context(store, doc.id, "s", zh=True)
    assert "整张表格" in chinese and "「」" not in chinese
    anchor_thread(store, doc.id, session_id="p", block_id="a")
    assert 'at block a of the page: "Hello".' in thread_anchor_context(store, doc.id, "p", zh=False)


@pytest.mark.asyncio
async def test_reading_the_page_names_the_block_filed_after_the_turn_began(store, monkeypatch):
    monkeypatch.setattr(tools, "get_co_writer_storage", lambda: store)
    doc = store.create_document(blocks=[formatted(), block()])
    capability = NotesCapability()
    context = SimpleNamespace(session_id="s", metadata={"note_document_id": doc.id})

    async def read(**arguments):
        kwargs = capability.augment_kwargs("note_read", arguments, context)
        return json.loads((await tools.NoteReadTool().execute(**kwargs)).content)

    # The prompt was built, and the page read, before the thread was filed.
    assert thread_anchor_context(store, doc.id, "s", zh=False) == ""
    assert "conversation" not in await read()
    anchor_thread(store, doc.id, session_id="s", block_id="grid", quote="c")
    expected = {"block_id": "grid", "selected_text": "c"}
    assert (await read())["conversation"] == expected
    assert (await read(block_id="a"))["conversation"] == expected
    # Another conversation's line is never offered, even if the model asks.
    context.session_id = "other"
    assert "conversation" not in await read(_session_id="s")
