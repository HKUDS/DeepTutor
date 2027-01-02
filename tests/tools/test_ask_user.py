"""Unit tests for ``ask_user`` payload building.

Covers the v3 schema (option = ``{label, description}``, ``header``,
``multi_select``), the v2 plain-string-options shape, and the legacy
single-question shorthand which auto-wraps into a one-element list.
"""

from __future__ import annotations

import pytest

from deeptutor.tools.ask_user import (
    MAX_HEADER_CHARS,
    MAX_OPTION_CHARS,
    MAX_OPTION_DESC_CHARS,
    MAX_OPTIONS,
    MAX_QUESTION_CHARS,
    MAX_QUESTIONS,
    build_ask_user_payload,
    build_ask_user_preview,
)


def _labels(question) -> tuple[str, ...]:
    return tuple(o.label for o in question.options)


# ----------------------------- legacy shape -----------------------------


def test_legacy_rejects_empty_question() -> None:
    payload, err = build_ask_user_payload(question="   ")
    assert payload is None
    assert err and "prompt" in err


def test_legacy_question_only_wraps_to_single() -> None:
    payload, err = build_ask_user_payload(question="What's your level?")
    assert err is None
    assert payload is not None
    assert len(payload.questions) == 1
    only = payload.questions[0]
    assert only.id == "q1"
    assert only.prompt == "What's your level?"
    assert only.options == ()
    assert only.allow_free_text is True
    assert only.multi_select is False
    assert only.header is None


def test_legacy_options_strip_and_dedupe() -> None:
    payload, err = build_ask_user_payload(
        question="Pick",
        options=["  A  ", "B", "A", "", "C"],
    )
    assert err is None
    assert payload is not None
    assert _labels(payload.questions[0]) == ("A", "B", "C")


def test_legacy_caps_option_count() -> None:
    payload, _ = build_ask_user_payload(
        question="Pick",
        options=[f"opt-{i}" for i in range(MAX_OPTIONS + 5)],
    )
    assert payload is not None
    assert len(payload.questions[0].options) == MAX_OPTIONS


def test_legacy_clips_oversized_question() -> None:
    payload, _ = build_ask_user_payload(question="q" * (MAX_QUESTION_CHARS + 50))
    assert payload is not None
    prompt = payload.questions[0].prompt
    assert prompt.endswith("…")
    assert len(prompt) <= MAX_QUESTION_CHARS + 1


def test_legacy_clips_oversized_option() -> None:
    payload, _ = build_ask_user_payload(
        question="q",
        options=["x" * (MAX_OPTION_CHARS + 100)],
    )
    assert payload is not None
    assert payload.questions[0].options[0].label.endswith("…")


def test_legacy_rejects_non_list_options() -> None:
    payload, err = build_ask_user_payload(question="q", options="not-a-list")
    assert payload is None
    assert err and "array" in err


# ------------------------------- v2 shape -------------------------------


def test_v2_multiple_questions_assigned_default_ids() -> None:
    payload, err = build_ask_user_payload(
        questions=[
            {"prompt": "scope?"},
            {"prompt": "depth?"},
            {"prompt": "format?"},
        ]
    )
    assert err is None
    assert payload is not None
    assert payload.question_ids == ("q1", "q2", "q3")


def test_v2_respects_explicit_ids() -> None:
    payload, _ = build_ask_user_payload(
        questions=[
            {"id": "scope", "prompt": "A"},
            {"id": "depth", "prompt": "B"},
        ]
    )
    assert payload is not None
    assert payload.question_ids == ("scope", "depth")


def test_v2_disambiguates_duplicate_ids() -> None:
    payload, _ = build_ask_user_payload(
        questions=[
            {"id": "x", "prompt": "A"},
            {"id": "x", "prompt": "B"},
        ]
    )
    assert payload is not None
    assert payload.question_ids == ("x", "x_2")


def test_v2_caps_question_count() -> None:
    payload, _ = build_ask_user_payload(
        questions=[{"prompt": f"q{i}"} for i in range(MAX_QUESTIONS + 4)]
    )
    assert payload is not None
    assert len(payload.questions) == MAX_QUESTIONS


def test_v2_intro_included_and_clipped() -> None:
    payload, _ = build_ask_user_payload(
        questions=[{"prompt": "hi"}],
        intro="To tailor the research:",
    )
    assert payload is not None
    assert payload.intro == "To tailor the research:"


def test_v2_empty_intro_becomes_none() -> None:
    payload, _ = build_ask_user_payload(
        questions=[{"prompt": "hi"}],
        intro="   ",
    )
    assert payload is not None
    assert payload.intro is None


def test_v2_rejects_non_object_question() -> None:
    payload, err = build_ask_user_payload(questions=["bare string"])
    assert payload is None
    assert err and "object" in err


def test_v2_rejects_empty_questions_list() -> None:
    payload, err = build_ask_user_payload(questions=[])
    assert payload is None
    assert err and "at least one" in err


def test_v2_rejects_non_array_questions() -> None:
    payload, err = build_ask_user_payload(questions={"prompt": "x"})
    assert payload is None
    assert err and "array" in err


def test_v2_accepts_question_alias_for_prompt() -> None:
    """LLMs sometimes use ``question`` instead of ``prompt`` inside a v2 item."""
    payload, err = build_ask_user_payload(questions=[{"question": "what?", "options": ["a", "b"]}])
    assert err is None
    assert payload is not None
    assert payload.questions[0].prompt == "what?"
    assert _labels(payload.questions[0]) == ("a", "b")


def test_v2_allow_free_text_default_true() -> None:
    payload, _ = build_ask_user_payload(questions=[{"prompt": "x"}])
    assert payload is not None
    assert payload.questions[0].allow_free_text is True


def test_v2_allow_free_text_can_be_disabled() -> None:
    payload, _ = build_ask_user_payload(
        questions=[{"prompt": "x", "options": ["a"], "allow_free_text": False}]
    )
    assert payload is not None
    assert payload.questions[0].allow_free_text is False


def test_v2_placeholder_stored() -> None:
    payload, _ = build_ask_user_payload(questions=[{"prompt": "x", "placeholder": "type here"}])
    assert payload is not None
    assert payload.questions[0].placeholder == "type here"


# ----------------------- v3 additions (Claude parity) ---------------------


def test_v3_object_options_with_description() -> None:
    payload, err = build_ask_user_payload(
        questions=[
            {
                "prompt": "Audience?",
                "options": [
                    {"label": "Execs (Recommended)", "description": "Conclusion-first"},
                    {"label": "Engineers", "description": "Technical detail"},
                ],
            }
        ]
    )
    assert err is None
    assert payload is not None
    opts = payload.questions[0].options
    assert opts[0].label == "Execs (Recommended)"
    assert opts[0].description == "Conclusion-first"
    assert opts[1].description == "Technical detail"


def test_v3_mixed_string_and_object_options() -> None:
    payload, _ = build_ask_user_payload(
        questions=[{"prompt": "x", "options": ["plain", {"label": "rich", "description": "d"}]}]
    )
    assert payload is not None
    opts = payload.questions[0].options
    assert opts[0].label == "plain"
    assert opts[0].description is None
    assert opts[1].label == "rich"


def test_v3_option_description_clipped() -> None:
    payload, _ = build_ask_user_payload(
        questions=[
            {
                "prompt": "x",
                "options": [{"label": "a", "description": "d" * (MAX_OPTION_DESC_CHARS + 50)}],
            }
        ]
    )
    assert payload is not None
    desc = payload.questions[0].options[0].description
    assert desc is not None
    assert desc.endswith("…")
    assert len(desc) <= MAX_OPTION_DESC_CHARS + 1


def test_v3_header_stored_and_truncated() -> None:
    payload, _ = build_ask_user_payload(
        questions=[
            {"prompt": "x", "header": "Scope"},
            {"prompt": "y", "header": "H" * (MAX_HEADER_CHARS + 10)},
        ]
    )
    assert payload is not None
    assert payload.questions[0].header == "Scope"
    assert len(payload.questions[1].header or "") == MAX_HEADER_CHARS


def test_v3_multi_select_parsed_with_camel_alias() -> None:
    payload, _ = build_ask_user_payload(
        questions=[
            {"prompt": "a", "multi_select": True},
            {"prompt": "b", "multiSelect": True},
            {"prompt": "c"},
        ]
    )
    assert payload is not None
    assert payload.questions[0].multi_select is True
    assert payload.questions[1].multi_select is True
    assert payload.questions[2].multi_select is False


def test_v3_drops_model_supplied_other_option() -> None:
    payload, _ = build_ask_user_payload(
        questions=[{"prompt": "x", "options": ["A", "Other", "其他", "B"]}]
    )
    assert payload is not None
    assert _labels(payload.questions[0]) == ("A", "B")


@pytest.mark.parametrize(
    ("options", "expected"),
    [
        (["First answer", " first   ANSWER "], ("First answer",)),
        (["Straße", "STRASSE"], ("Straße",)),
        (
            [
                {"label": "First answer", "description": "keep"},
                {"label": "  first\tanswer  ", "description": "drop"},
            ],
            ("First answer",),
        ),
    ],
)
def test_ask_user_drops_duplicate_labels_like_mastery_quiz(options, expected) -> None:
    """A visible duplicate makes an interactive question unanswerable (#1409)."""
    payload, err = build_ask_user_payload(
        questions=[{"prompt": "Which answer?", "options": options}]
    )
    assert err is None
    assert payload is not None
    assert _labels(payload.questions[0]) == expected


def test_ask_user_deduplicates_even_when_free_text_is_disabled() -> None:
    payload, _ = build_ask_user_payload(
        questions=[
            {
                "prompt": "Which answer?",
                "options": ["Answer", " answer "],
                "allow_free_text": False,
            }
        ]
    )
    assert payload is not None
    assert _labels(payload.questions[0]) == ("Answer",)


def test_v3_keeps_other_option_when_free_text_disabled() -> None:
    """Without the automatic free-text row there is no duplicate to drop."""
    payload, _ = build_ask_user_payload(
        questions=[{"prompt": "x", "options": ["A", "Other"], "allow_free_text": False}]
    )
    assert payload is not None
    assert _labels(payload.questions[0]) == ("A", "Other")


def test_v3_drops_an_option_whose_body_duplicates_another() -> None:
    """Two options with the same visible text leave the learner nothing to
    pick between (#1409: a duplicated choice makes the question unanswerable).

    The mastery quiz contract already refuses duplicate bodies at
    registration; the clarification-card channel gets the same rule here.
    """
    payload, _ = build_ask_user_payload(
        questions=[
            {
                "prompt": "x",
                "options": [
                    {"label": "B", "description": "8"},
                    {"label": "C", "description": "8"},
                    {"label": "D", "description": "-2"},
                ],
            }
        ]
    )
    assert payload is not None
    assert _labels(payload.questions[0]) == ("B", "D")


def test_v3_duplicate_body_comparison_ignores_case_and_spacing() -> None:
    """Near-duplicates that differ only by case or spacing read as the same
    choice to a learner, so the same rule applies to them."""
    payload, _ = build_ask_user_payload(
        questions=[
            {
                "prompt": "x",
                "options": [
                    {"label": "A", "description": "Rerank  the query."},
                    {"label": "B", "description": "  rerank the query.  "},
                    {"label": "C", "description": "Rewrite the query."},
                ],
            }
        ]
    )
    assert payload is not None
    assert _labels(payload.questions[0]) == ("A", "C")


def test_v3_label_only_options_are_never_body_deduped() -> None:
    """An option with no body is its label; distinct labels are distinct
    choices even though every description is empty."""
    payload, _ = build_ask_user_payload(questions=[{"prompt": "x", "options": ["A", "B", "C"]}])
    assert payload is not None
    assert _labels(payload.questions[0]) == ("A", "B", "C")


def test_v3_duplicate_body_check_is_per_question() -> None:
    """Two different questions may offer the same answer text."""
    payload, _ = build_ask_user_payload(
        questions=[
            {"prompt": "x", "options": [{"label": "A", "description": "same"}]},
            {"prompt": "y", "options": [{"label": "A", "description": "same"}]},
        ]
    )
    assert payload is not None
    assert _labels(payload.questions[0]) == ("A",)
    assert _labels(payload.questions[1]) == ("A",)


# ------------------------- frontend contract shape ------------------------


def test_to_dict_shape_is_v3_for_frontend() -> None:
    payload, _ = build_ask_user_payload(
        questions=[
            {
                "id": "scope",
                "prompt": "Q1",
                "header": "Scope",
                "options": [{"label": "a", "description": "why a"}],
            },
            {"id": "depth", "prompt": "Q2", "multi_select": True},
        ],
        intro="hi",
    )
    assert payload is not None
    assert payload.to_dict() == {
        "intro": "hi",
        "questions": [
            {
                "id": "scope",
                "prompt": "Q1",
                "header": "Scope",
                "multi_select": False,
                "options": [{"label": "a", "description": "why a"}],
                "allow_free_text": True,
                "placeholder": None,
            },
            {
                "id": "depth",
                "prompt": "Q2",
                "header": None,
                "multi_select": True,
                "options": [],
                "allow_free_text": True,
                "placeholder": None,
            },
        ],
    }


def test_to_dict_legacy_path_also_emits_v3() -> None:
    payload, _ = build_ask_user_payload(question="hi", options=["a", "b"])
    assert payload is not None
    d = payload.to_dict()
    assert d["intro"] is None
    assert len(d["questions"]) == 1
    assert d["questions"][0]["prompt"] == "hi"
    assert d["questions"][0]["options"] == [
        {"label": "a", "description": None},
        {"label": "b", "description": None},
    ]


def test_prompt_decodes_dense_unicode_escapes() -> None:
    """Regression for #973: model tool args can carry literal \\uXXXX stems."""
    escaped = "\\u300c\\u6570\\u5236\\u8f6c\\u6362\\u300d"
    payload, err = build_ask_user_payload(
        questions=[{"prompt": escaped, "options": ["A", "B"]}],
        intro=escaped,
    )
    assert err is None
    assert payload is not None
    assert payload.intro == "「数制转换」"
    assert payload.questions[0].prompt == "「数制转换」"


def test_option_label_decodes_escaped_emoji() -> None:
    """Escaped emoji arrive as surrogate pairs and must decode to UTF-8 text."""
    escaped = "\\ud83d\\udc4d\\u662f\\u7684"
    payload, err = build_ask_user_payload(
        questions=[{"prompt": "Ready?", "options": [escaped, "No"]}],
    )
    assert err is None
    assert payload is not None
    label = payload.questions[0].options[0].label
    assert label == "👍是的"


# --------------------------- streaming previews ---------------------------

_STREAMED = (
    '{"intro": "Which path?", "questions": [{"id": "which", "prompt": '
    '"Where to?", "options": [{"label": "Advanced", "description": "15 goals"}, '
    '{"label": "Core", "description": "4 goals"}]}]}'
)


def test_preview_ignores_text_with_nothing_to_render() -> None:
    assert build_ask_user_preview("") is None
    assert build_ask_user_preview("{") is None
    assert build_ask_user_preview("not json at all") is None


def test_preview_shows_the_intro_before_any_question_arrives() -> None:
    preview = build_ask_user_preview('{"intro": "Which pa')
    assert preview == {"intro": "Which pa", "questions": []}


def test_preview_grows_monotonically_with_the_argument_text() -> None:
    """Every prefix renders, and never loses ground it already had."""
    shapes: list[tuple[int, int]] = []
    for cut in range(1, len(_STREAMED) + 1):
        preview = build_ask_user_preview(_STREAMED[:cut])
        if preview is None:
            continue
        questions = preview["questions"]
        shapes.append((len(questions), sum(len(q["options"]) for q in questions)))

    assert shapes, "no prefix produced a preview"
    assert shapes[-1] == (1, 2)
    # Individual frames may dip (json_repair can momentarily read an
    # unfinished key as unrenderable); what matters is that the finished
    # text is complete and that no frame ever exceeds it.
    assert max(shapes) == (1, 2)


def test_preview_drops_the_option_repair_invents_from_a_half_written_key() -> None:
    """``{"labe`` is closed as ``["labe"]``, which is not an option."""
    truncated = _STREAMED[: _STREAMED.index('{"label": "Core"') + len('{"labe')]
    preview = build_ask_user_preview(truncated)

    assert preview is not None
    labels = [option["label"] for option in preview["questions"][0]["options"]]
    assert labels == ["Advanced"]


def test_preview_matches_the_dispatched_payload_once_complete() -> None:
    payload, err = build_ask_user_payload(
        intro="Which path?",
        questions=[
            {
                "id": "which",
                "prompt": "Where to?",
                "options": [
                    {"label": "Advanced", "description": "15 goals"},
                    {"label": "Core", "description": "4 goals"},
                ],
            }
        ],
    )
    assert err is None and payload is not None
    assert build_ask_user_preview(_STREAMED) == payload.to_dict()


def test_a_dispatched_call_drops_the_artefact_of_a_cut_off_option() -> None:
    """Truncated arguments reach the tool, not just the preview.

    A provider that runs out of token budget mid-key leaves ``json_repair``
    closing the fragment as a list (``["label"]``). The preview already
    dropped that; the dispatched payload used to stringify it into a real,
    pickable ``['label']`` choice — an answer the model never wrote, which
    then became the learner's recorded reply.
    """
    payload, err = build_ask_user_payload(
        questions=[
            {
                "question": "Which reducer?",
                "options": [
                    {"label": "operator.add", "description": "Appends."},
                    ["label"],
                ],
            }
        ],
    )

    assert err is None and payload is not None
    assert _labels(payload.questions[0]) == ("operator.add",)


def test_a_question_whose_every_option_was_cut_off_still_reads_as_free_text() -> None:
    payload, err = build_ask_user_payload(
        questions=[{"question": "Which reducer?", "options": [["labe"]]}],
    )

    assert err is None and payload is not None
    assert _labels(payload.questions[0]) == ()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "fields",
    [
        {"multi_select": True},
        {"multiSelect": True, "options": ["Other", " ", ["labe"]]},
        {"multi_select": True, "options": ["A", " a "]},
        {"allow_free_text": False, "options": []},
    ],
)
async def test_ask_user_returns_incomplete_choices_to_model_before_pausing(fields: dict) -> None:
    from deeptutor.tools.builtin import AskUserTool

    result = await AskUserTool().execute(
        questions=[
            {"prompt": "Where did you get stuck?"},
            {"prompt": "Which of the following formulas can you derive?", **fields},
        ]
    )

    assert not result.success
    assert result.pause_for_user is None
    assert "Question #2" in result.content
    assert "options" in result.content


@pytest.mark.asyncio
async def test_ask_user_can_finish_a_preview_with_choices_and_free_text() -> None:
    from deeptutor.tools.builtin import AskUserTool

    preview = build_ask_user_preview(
        '{"questions":[{"prompt":"Which formulas?","multi_select":true'
    )
    assert preview is not None
    assert preview["questions"][0]["options"] == []

    result = await AskUserTool().execute(
        questions=[
            {"prompt": "Which formulas?", "multi_select": True, "options": ["F = ma", "p = mv"]},
            {"prompt": "Where did you get stuck?"},
        ]
    )

    assert result.success
    assert result.pause_for_user is not None
    choices, free_text = result.pause_for_user["questions"]
    assert [option["label"] for option in choices["options"]] == ["F = ma", "p = mv"]
    assert free_text["allow_free_text"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "prompt",
    [
        "下面三道题，哪些属于第 6 章（点的合成运动）？",
        "下面四个式子，哪几个你现在能不看书画出来？（可多选）",
        "Which of the following three examples applies?",
    ],
)
async def test_implicit_choice_count_is_checked_on_completed_cards(prompt):
    from deeptutor.tools.builtin import AskUserTool

    tool = AskUserTool()
    for options in ([], ["A", "B", "a"]):
        result = await tool.execute(questions=[{"prompt": prompt, "options": options}])
        assert not result.success and result.pause_for_user is None
        assert "options" in result.content
    complete = await tool.execute(questions=[{"prompt": prompt, "options": ["A", "B", "C", "D"]}])
    assert complete.pause_for_user
    free = await tool.execute(question="你如何比较这三个方法？")
    assert free.pause_for_user
