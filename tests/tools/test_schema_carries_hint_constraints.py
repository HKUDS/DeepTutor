"""Native requests send no text tool manifest, only the function schemas.

The manifest rendered each tool's ``when_to_use`` and ``input_format`` hints
(``deeptutor/tools/prompting/hints``). Constraints that lived only there would
silently stop reaching the model, so the schemas must carry them.
"""

from __future__ import annotations

import pytest

from deeptutor.tools.builtin import (
    AskUserTool,
    PaperSearchToolWrapper,
    RAGTool,
    ReasonTool,
    WebSearchTool,
    ZoteroSearchToolWrapper,
)


def _schema(tool) -> dict:
    return tool.get_definition().to_openai_schema()["function"]


def _param(tool, name: str) -> str:
    return _schema(tool)["parameters"]["properties"][name]["description"]


def test_paper_search_query_is_a_short_keyword_phrase() -> None:
    description = _param(PaperSearchToolWrapper(), "query")
    assert "At most 3 English words" in description
    assert "No full sentences" in description


def test_reason_states_when_to_use_it() -> None:
    description = _schema(ReasonTool())["description"]
    assert "several steps must be synthesized" in description
    assert "not when retrieval or a calculation is enough" in description
    assert "focused" in _param(ReasonTool(), "query")


def test_ask_user_header_is_capped_at_12_chars() -> None:
    question = _schema(AskUserTool())["parameters"]["properties"]["questions"]
    assert "max 12 chars" in question["items"]["properties"]["header"]["description"]


@pytest.mark.parametrize(
    ("tool", "param", "phrase"),
    [
        (RAGTool(), "query", "Non-empty"),
        (WebSearchTool(), "query", "Natural-language"),
        (ZoteroSearchToolWrapper(), "user_id", "Never invent one"),
        (ZoteroSearchToolWrapper(), "api_key", "only when the user supplies one"),
    ],
)
def test_query_parameters_carry_their_input_format(tool, param: str, phrase: str) -> None:
    assert phrase in _param(tool, param)
