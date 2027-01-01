"""Grading requests keep one reusable prefix and send shared sources once (#4039)."""

from contextlib import nullcontext
from copy import deepcopy
import json

import pytest

from deeptutor.learning import lesson_evidence
from deeptutor.learning import semantic_assessment as semantic
from deeptutor.services.llm import factory
from deeptutor.services.llm.provider_core.base import CACHE_BREAKPOINT_KEY
from tests.capabilities.test_mastery_adapted_source_binding import supported_source_decision
from tests.capabilities.test_mastery_question_groups import leaf
from tests.capabilities.test_mastery_question_groups import service as service

PASSAGE = "Osmosis moves water across a semipermeable membrane. " * 40


def _source(text=PASSAGE, name="notes.md"):
    return {"ref": {"kind": "text", "document_key": name}, "text": text, "quote": text[:40]}


def _item(question_id, answer, *sources):
    return {
        "question_id": question_id,
        "prompt": f"Prompt {question_id}",
        "expected_answer": f"Key {question_id}",
        "answer": answer,
        "source_evidence": {"sources": list(sources), "assessment_contract": {"for": question_id}},
    }


@pytest.fixture
def sent(monkeypatch):
    """Capture the messages handed to the model and grade everything correct."""
    requests = []

    async def complete(**kwargs):
        requests.append(deepcopy(kwargs["messages"]))
        answers = json.loads(kwargs["messages"][-1]["content"])["answers"]
        return json.dumps(
            {
                "verdicts": [
                    {
                        "question_id": row["question_id"],
                        "result": "correct",
                        "confidence": 0.95,
                        "feedback": "Matches.",
                        "reference_answer": "Water crosses the membrane.",
                    }
                    for row in answers
                ]
            }
        )

    monkeypatch.setattr(factory, "complete_with_config", complete)
    return requests


def _questions(messages):
    return json.loads(messages[1]["content"])


@pytest.mark.asyncio
async def test_changing_one_answer_changes_only_the_last_message(sent):
    for first_answer in ("Water moves.", "Salt moves, I think."):
        await semantic.judge_answers(
            object(),
            [_item("q1", first_answer, _source()), _item("q2", "By osmosis.", _source())],
        )

    before, after = sent
    assert before[:-1] == after[:-1]
    assert before[-1] != after[-1]
    assert json.loads(after[-1]["content"]) == {
        "answers": [
            {"question_id": "q1", "answer": "Salt moves, I think."},
            {"question_id": "q2", "answer": "By osmosis."},
        ]
    }
    # No learner text may leak into the part that is meant to be reused.
    assert "Salt moves" not in json.dumps(after[:-1])
    assert [bool(message.get(CACHE_BREAKPOINT_KEY)) for message in after] == [False, True, False]


@pytest.mark.asyncio
async def test_follow_up_turns_of_one_objective_share_the_prefix(sent):
    """The tutor re-grades a growing explanation; only that explanation is new."""
    item = {**_item("kp", "It moves.", _source()), "assessment_type": "qualitative"}
    await semantic.judge_answers(object(), [item])
    grown = {key: value for key, value in item.items() if key != "answer"}
    turns = [{"turn": 1, "text": "It moves."}, {"turn": 2, "text": "Water moves."}]
    await semantic.judge_answers(object(), [{**grown, "learner_turns": turns}])

    assert sent[0][:-1] == sent[1][:-1]
    assert json.loads(sent[1][-1]["content"]) == {
        "answers": [{"question_id": "kp", "learner_turns": turns}]
    }


@pytest.mark.asyncio
async def test_page_images_stay_inside_the_prefix(sent, monkeypatch):
    from deeptutor.services.workspace import knowledge

    page = {"type": "image_url", "image_url": {"url": "data:image/png;base64,cGFnZQ=="}}
    monkeypatch.setattr(
        lesson_evidence, "image_message", lambda _sources: {"role": "user", "content": [page]}
    )
    monkeypatch.setattr(knowledge, "learning_source_access", lambda _names: nullcontext())
    pdf = {"ref": {"kb_ref": "account:kb:bio", "page_index": 0}, "text": PASSAGE}
    figure = {"type": "image_url", "image_url": {"url": "data:image/png;base64,ZmlndXJl"}}

    for answer in ("The left side.", "The right side."):
        await semantic.judge_answers(
            object(), [{**_item("q1", answer, pdf), "_visual_images": [figure]}]
        )

    before, after = sent
    assert before[:-1] == after[:-1]
    images = [
        (index, part["image_url"]["url"])
        for index, message in enumerate(after)
        if isinstance(message["content"], list)
        for part in message["content"]
        if part["type"] == "image_url"
    ]
    assert images == [(2, page["image_url"]["url"]), (3, figure["image_url"]["url"])]
    assert [bool(message.get(CACHE_BREAKPOINT_KEY)) for message in after] == [
        False,
        False,
        False,
        True,
        False,
    ]


@pytest.mark.asyncio
async def test_identical_source_lists_are_sent_once(sent):
    items = [_item(f"q{i}", f"Answer {i}", _source()) for i in range(1, 4)]
    before = deepcopy(items)
    await semantic.judge_answers(object(), items)

    questions = _questions(sent[0])
    assert questions[0]["source_evidence"]["sources"] == [_source()]
    for index, question in enumerate(questions[1:], start=2):
        assert question["source_evidence"] == {
            "sources": {"same_as_question_id": "q1"},
            # Each question keeps its own verified contract.
            "assessment_contract": {"for": f"q{index}"},
        }
    assert "same_as_question_id" in sent[0][0]["content"]
    assert sent[0][1]["content"].count(PASSAGE) == 1
    # The stored evidence the service commits must not be rewritten.
    assert items == before


@pytest.mark.asyncio
async def test_source_lists_that_differ_stay_with_their_question(sent):
    one, two = _source(name="one.md"), _source(name="two.md")
    lists = [[one, two], [two, one], [one], []]
    await semantic.judge_answers(
        object(), [_item(f"q{i}", "Answer", *sources) for i, sources in enumerate(lists)]
    )

    assert [question["source_evidence"]["sources"] for question in _questions(sent[0])] == lists
    assert "same_as_question_id" not in sent[0][0]["content"]


@pytest.mark.asyncio
async def test_mixed_group_references_the_first_question_with_the_same_list(sent):
    one, two = _source(name="one.md"), _source(name="two.md")
    await semantic.judge_answers(
        object(),
        [_item("a", "1", one), _item("b", "2", two), _item("c", "3", two), _item("d", "4", one)],
    )

    assert [question["source_evidence"]["sources"] for question in _questions(sent[0])] == [
        [one],
        [two],
        {"same_as_question_id": "b"},
        {"same_as_question_id": "a"},
    ]


@pytest.mark.asyncio
async def test_citation_retry_extends_the_first_source_check(service, monkeypatch):
    """The retry reuses the full first request and appends only its correction."""
    source = "alpha is the first letter"
    progress = service.store.load("p")
    progress.lesson_evidence["kp1"] = {
        "sources": [{"ref": {"kind": "text", "document_key": "notes.md"}, "text": source}]
    }
    monkeypatch.setattr(lesson_evidence, "validate_evidence", lambda *args, **kwargs: None)
    requests = []

    async def complete(**kwargs):
        requests.append(deepcopy(kwargs["messages"]))
        quote = "not in the source" if len(requests) == 1 else source
        rows = json.loads(kwargs["messages"][1]["content"])["questions"]
        return json.dumps(
            {
                "contracts": [
                    {
                        "question_id": row["question"]["question_id"],
                        **supported_source_decision(quote),
                    }
                    for row in rows
                ]
            }
        )

    monkeypatch.setattr(factory, "complete_with_config", complete)
    questions = [leaf("q1"), leaf("q2")]
    questions[1].prompt = "Name the letter that opens the alphabet."
    await semantic.bind_questions(service.store, progress, questions, object())

    first, retry = requests
    wire = [
        [{key: message[key] for key in ("role", "content")} for message in messages]
        for messages in requests
    ]
    assert wire[1][: len(first)] == wire[0]
    assert len(retry) == len(first) + 1
    assert "prior citation did not match" in retry[-1]["content"]
    rows = json.loads(first[1]["content"])["questions"]
    assert rows[1]["sources"] == {"same_as_question_id": "q1"}
    # A referenced list still resolves citations against the question's own copy.
    for question in questions:
        assert question.source_evidence["sources"][0]["text"] == source
        assert question.source_evidence["assessment_contract"]["citations"] == [
            {"index": 0, "quote": source}
        ]
