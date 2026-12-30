"""Regression test for #4168: empty page_label must fall back to page."""

from types import SimpleNamespace

import pytest


def _node(metadata):
    return SimpleNamespace(
        node=SimpleNamespace(text="chunk", metadata=metadata, node_id="n1"),
        score=0.9,
    )


def test_empty_page_label_falls_back_to_physical_page():
    pytest.importorskip("llama_index.core")
    from deeptutor.services.rag.pipelines.llamaindex.pipeline import (
        LlamaIndexPipeline,
    )

    result = LlamaIndexPipeline._nodes_to_result(
        None, "q", [_node({"file_name": "a.pdf", "page": 3, "page_label": ""})]
    )
    assert result["sources"][0]["page"] == 3


def test_page_label_still_wins_when_present():
    pytest.importorskip("llama_index.core")
    from deeptutor.services.rag.pipelines.llamaindex.pipeline import (
        LlamaIndexPipeline,
    )

    result = LlamaIndexPipeline._nodes_to_result(
        None, "q", [_node({"file_name": "a.pdf", "page": 3, "page_label": "iii"})]
    )
    assert result["sources"][0]["page"] == "iii"
