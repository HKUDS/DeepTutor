"""Writing guidance is scoped to a draft and does not alter it."""

import asyncio
import json
from pathlib import Path
import sqlite3
from unittest.mock import patch
from uuid import uuid4

import pytest

from deeptutor.language_learning.feedback import review_draft
from deeptutor.language_learning.guidance import guide_writing
from deeptutor.language_learning.models import (
    DraftInput,
    MaterialInput,
    SubmissionInput,
    TaskInput,
    WritingGuidanceInput,
    WritingMarkInput,
    WritingMarkUpdate,
)
from deeptutor.language_learning.storage import LanguageLearningStore, RecordNotFound


def test_guidance_recovers_from_empty_and_fenced_model_responses(tmp_path: Path):
    from unittest.mock import Mock

    store = LanguageLearningStore(tmp_path)
    task = store.create_task(
        TaskInput(
            title="Invitation",
            instructions="Invite a friend",
            target_language="English",
        )
    )
    attempt = store.open_attempt(task.id)
    config = Mock()
    options = [
        {"label": "Direct", "template": "Join us for [event].", "explanation": "For friends."},
        {
            "label": "Polite",
            "template": "Could you join [event]?",
            "explanation": "For invitations.",
        },
    ]
    cases = [
        (
            WritingGuidanceInput(mode="hint", text="Come to my party.", draft_version=0),
            ["", "Add the time."],
            "Add the time.",
        ),
        (
            WritingGuidanceInput(
                mode="patterns",
                text="Come to my party.",
                draft_version=0,
                selection="Come to my party.",
                selection_start=0,
                pattern_source="selection",
            ),
            ["", "```json\n" + json.dumps({"patterns": options}) + "\n```"],
            "",
        ),
    ]
    for data, replies, expected in cases:
        with (
            patch(
                "deeptutor.language_learning.guidance._resolve_feedback_model", return_value=config
            ),
            patch(
                "deeptutor.services.llm.factory.complete_with_config", side_effect=replies
            ) as complete,
        ):
            result = asyncio.run(guide_writing(store, attempt.id, data))
        assert result.message == expected
        assert complete.await_count == 2
        assert complete.await_args.kwargs["max_tokens"] >= 4096
        if data.mode == "patterns":
            assert len(result.patterns) == 2
    assert len(store.list_guidance(attempt.id)) == 2


def test_guidance_keeps_draft_and_uses_selected_text(tmp_path: Path):
    store = LanguageLearningStore(tmp_path)
    task = store.create_task(
        TaskInput(
            title="Email",
            instructions="Write a polite invitation",
            target_language="English",
        )
    )
    attempt = store.open_attempt(task.id)
    draft = "Dear Alex, I want you to come."

    async def fake_complete(config, prompt, **kwargs):
        assert '"selection": "I want you to come."' in prompt
        assert '"explanation_language": "zh"' in prompt
        assert kwargs["system_prompt"]
        return "What tone would suit Alex?"

    with (
        patch(
            "deeptutor.language_learning.guidance._resolve_feedback_model", return_value=object()
        ),
        patch("deeptutor.services.settings.interface_settings.get_ui_language", return_value="zh"),
        patch("deeptutor.services.llm.factory.complete_with_config", side_effect=fake_complete),
    ):
        result = asyncio.run(
            guide_writing(
                store,
                attempt.id,
                WritingGuidanceInput(
                    mode="paragraph",
                    text=draft,
                    draft_version=0,
                    selection="I want you to come.",
                ),
            )
        )
    assert result.draft_text == draft
    assert result.draft_version == 0
    assert result.message == "What tone would suit Alex?"
    assert store.get_attempt(attempt.id).draft_text == ""


def test_plan_uses_existing_draft_and_adapts_to_writing_progress(tmp_path: Path):
    store = LanguageLearningStore(tmp_path)
    task = store.create_task(
        TaskInput(
            title="Invitation",
            instructions="Invite a friend to your home",
            target_language="English",
        )
    )
    attempt = store.open_attempt(task.id)
    draft = (
        "Dear Alex, come to my home on Saturday at seven. We'll play games. Please reply by Friday."
    )

    async def fake_complete(config, prompt, **kwargs):
        payload = json.loads(prompt)
        assert payload["mode"] == "plan"
        assert payload["draft"] == draft
        system = kwargs["system_prompt"]
        assert "If the draft is blank" in system
        assert "If substantive writing exists" in system
        assert "Never ask the learner to supply details that are already present" in system
        assert "do not invent a missing requirement" in system
        return "You already include the time, place, activity and reply deadline. Add a warmer closing if you wish."

    with (
        patch(
            "deeptutor.language_learning.guidance._resolve_feedback_model", return_value=object()
        ),
        patch("deeptutor.services.llm.factory.complete_with_config", side_effect=fake_complete),
    ):
        result = asyncio.run(
            guide_writing(
                store,
                attempt.id,
                WritingGuidanceInput(
                    mode="plan",
                    text=draft,
                    draft_version=0,
                ),
            )
        )
    assert "already include" in result.message
    assert result.draft_text == draft


def test_hint_continues_after_selection_without_repeating_following_text(tmp_path: Path):
    store = LanguageLearningStore(tmp_path)
    task = store.create_task(
        TaskInput(
            title="Invitation",
            instructions="Invite a friend",
            target_language="English",
        )
    )
    attempt = store.open_attempt(task.id)
    before = "🎉 There will be games. "
    selection = "You can bring your sister."
    following = " Please reply by Friday. Best wishes."
    draft = before + selection + following

    async def fake_complete(config, prompt, **kwargs):
        payload = json.loads(prompt)
        assert payload["draft"] == before + selection
        assert payload["selection"] == selection
        assert payload["following_context"] == following
        system = kwargs["system_prompt"]
        assert "immediately AFTER the insertion point" in system
        assert "Never rewrite, correct, split, rephrase" in system
        assert "move directly to that next part" in system
        return "The next paragraph already asks for a reply. You can move directly to it."

    with (
        patch(
            "deeptutor.language_learning.guidance._resolve_feedback_model", return_value=object()
        ),
        patch("deeptutor.services.llm.factory.complete_with_config", side_effect=fake_complete),
    ):
        result = asyncio.run(
            guide_writing(
                store,
                attempt.id,
                WritingGuidanceInput(
                    mode="hint",
                    text=draft,
                    draft_version=0,
                    selection=selection,
                    selection_start=len(before.encode("utf-16-le")) // 2,
                ),
            )
        )
    assert result.draft_text == draft
    assert "move directly" in result.message


def test_sentence_patterns_preserve_context_and_survive_reopening(tmp_path: Path):
    store = LanguageLearningStore(tmp_path)
    task = store.create_task(
        TaskInput(
            title="Email",
            instructions="Write an invitation",
            target_language="English",
            level="B1",
        )
    )
    attempt = store.open_attempt(task.id)
    draft = "Dear Alex,\nI hope you can join us."
    options = [
        {"label": "直接邀请", "template": "Join us for [event].", "explanation": "适合简短留言。"},
        {
            "label": "礼貌邀请",
            "template": "Would you join us for [event]?",
            "explanation": "适合一般邀请。",
        },
    ]

    async def fake_complete(config, prompt, **kwargs):
        payload = json.loads(prompt)
        assert payload["selection"] == "I hope you can join us."
        assert payload["target_language"] == "English"
        assert payload["explanation_language"] == "zh"
        assert payload["level"] == "B1"
        assert payload["pattern_source"] == "selection"
        assert payload["previous_patterns"] == ["Come to [event]."]
        assert kwargs["response_format"] == {"type": "json_object"}
        return json.dumps({"patterns": options})

    with (
        patch(
            "deeptutor.language_learning.guidance._resolve_feedback_model", return_value=object()
        ),
        patch("deeptutor.services.settings.interface_settings.get_ui_language", return_value="zh"),
        patch("deeptutor.services.llm.factory.complete_with_config", side_effect=fake_complete),
    ):
        result = asyncio.run(
            guide_writing(
                store,
                attempt.id,
                WritingGuidanceInput(
                    mode="patterns",
                    text=draft,
                    draft_version=0,
                    selection="I hope you can join us.",
                    selection_start=11,
                    pattern_source="selection",
                    previous_patterns=["Come to [event]."],
                ),
            )
        )

    assert [pattern.model_dump() for pattern in result.patterns] == options
    assert result.selection_start == 11
    assert LanguageLearningStore(tmp_path).list_guidance(attempt.id) == [result]
    assert store.get_attempt(attempt.id).draft_text == ""


def test_draft_review_keeps_history_without_submitting_or_saving_draft(tmp_path: Path):
    store = LanguageLearningStore(tmp_path)
    task = store.create_task(
        TaskInput(
            title="Email",
            instructions="Write a polite invitation",
            target_language="English",
        )
    )
    attempt = store.open_attempt(task.id)
    draft = "I has a idea."

    async def fake_check(current_task, text):
        assert current_task.id == task.id
        assert text == draft
        return []

    with patch("deeptutor.language_learning.feedback._check_document", side_effect=fake_check):
        result = asyncio.run(review_draft(store, attempt.id, draft, 0))
    assert result.text == draft
    assert result.annotations == []
    assert store.list_reviews(attempt.id) == [result]
    assert store.list_learning_records()[0]["review_count"] == 1
    assert store.get_attempt(attempt.id).draft_text == ""
    assert store.list_submissions(attempt.id) == []


def test_evaluation_preserves_verbatim_quotes_and_unlinked_advice(tmp_path: Path):
    store = LanguageLearningStore(tmp_path)
    task = store.create_task(
        TaskInput(
            title="Invitation",
            instructions="Invite a classmate",
            target_language="English",
        )
    )
    attempt = store.open_attempt(task.id)
    draft = "We will meet next week. Please let me know if you can come."

    async def fake_complete(config, prompt, **kwargs):
        assert kwargs["response_format"] == {"type": "json_object"}
        assert "content selection and development" in kwargs["system_prompt"]
        assert "distinct perspectives" in kwargs["system_prompt"]
        return json.dumps(
            {
                "summary": "The invitation progresses clearly from the intended meeting to a request for a reply. The friendly tone gives the reader a clear next action.",
                "strengths": [
                    {
                        "label": "Reader-friendly structure",
                        "quote": "We will meet next week.",
                        "explanation": "Giving the approximate time before requesting a reply helps the reader understand the invitation.",
                    },
                    {
                        "label": "Polite request",
                        "quote": "Please let me know if you can come.",
                        "explanation": "Please let me know makes the request polite and the if-clause specifies the response.",
                    },
                    {
                        "label": "Invented example",
                        "quote": "Thank you for coming.",
                        "explanation": "Not in the draft.",
                    },
                ],
                "suggestions": [
                    {"advice": "Try adding a day and time.", "quote": "We will meet next week."},
                    {"advice": "Include the location.", "quote": "We will meet at the library."},
                ],
            }
        )

    with (
        patch(
            "deeptutor.language_learning.guidance._resolve_feedback_model", return_value=object()
        ),
        patch("deeptutor.services.llm.factory.complete_with_config", side_effect=fake_complete),
    ):
        result = asyncio.run(
            guide_writing(
                store,
                attempt.id,
                WritingGuidanceInput(
                    mode="evaluation",
                    text=draft,
                    draft_version=0,
                ),
            )
        )
    assert "progresses clearly" in result.message
    assert [strength.label for strength in result.strengths] == [
        "Reader-friendly structure",
        "Polite request",
    ]
    assert result.strengths[1].quote == "Please let me know if you can come."
    assert [suggestion.quote for suggestion in result.suggestions] == [
        "We will meet next week.",
        "",
    ]
    assert LanguageLearningStore(tmp_path).list_guidance(attempt.id) == [result]
    store.set_suggestion_addressed(attempt.id, result.id, 0, True)
    [updated] = LanguageLearningStore(tmp_path).list_guidance(attempt.id)
    assert [suggestion.addressed for suggestion in updated.suggestions] == [True, False]
    assert (
        not store.set_suggestion_addressed(attempt.id, result.id, 0, False).suggestions[0].addressed
    )


def test_version_notes_comparison_and_free_draft_title(tmp_path: Path):
    store = LanguageLearningStore(tmp_path)
    task = store.create_task(
        TaskInput(
            title="Free writing",
            instructions="Write anything",
            target_language="English",
            task_type="free",
        )
    )
    attempt = store.open_attempt(task.id)
    initial = "Dear Alex. Meet next week."
    rewritten = "Dear Alex. Meet on Friday at noon."
    attempt = store.save_draft(attempt.id, DraftInput(text=initial, version=0, word_count=5))
    first = store.submit(attempt.id, SubmissionInput(submission_id=uuid4(), draft_version=1))
    attempt = store.save_draft(attempt.id, DraftInput(text=rewritten, version=1, word_count=7))
    second = store.submit(
        attempt.id,
        SubmissionInput(
            submission_id=uuid4(),
            draft_version=2,
            note=" Added the time. ",
        ),
    )
    reopened = LanguageLearningStore(tmp_path)
    assert reopened.list_submissions(attempt.id) == [second, first]
    assert first.note == "" and second.note == "Added the time."
    changes = reopened.compare_with_previous(second.id)
    assert any(change.kind == "removed" and "next week" in change.text for change in changes)
    assert "".join(change.text for change in changes if change.kind != "added") == initial
    assert "".join(change.text for change in changes if change.kind != "removed") == rewritten
    assert reopened.get_task(task.id).title == "Dear Alex."
    assert reopened.list_learning_records()[0]["word_count"] == 7
    reopened.rename_task(task.id, "Friday invitation")
    assert reopened.list_learning_records()[0]["title"] == "Friday invitation"
    assert reopened.list_tasks()[0].automatic_title is False


def test_versions_ignore_trailing_blank_lines_without_changing_the_draft(tmp_path: Path):
    store = LanguageLearningStore(tmp_path)
    task = store.create_task(
        TaskInput(title="Letter", instructions="Write a letter", target_language="English")
    )
    attempt = store.open_attempt(task.id)
    body = "  Hello.\n\n  Meet next week."
    draft = body + "\r\n\n\t  \u3000"
    attempt = store.save_draft(attempt.id, DraftInput(text=draft, version=0))
    first = store.submit(attempt.id, SubmissionInput(submission_id=uuid4(), draft_version=1))
    assert first.text == body
    assert store.get_attempt(attempt.id).draft_text == draft

    attempt = store.save_draft(attempt.id, DraftInput(text=body + "\n" * 20, version=1))
    assert (
        store.submit(attempt.id, SubmissionInput(submission_id=uuid4(), draft_version=2)) == first
    )
    assert store.list_submissions(attempt.id) == [first]

    revised = body.replace("next week", "on Friday")
    store.save_draft(attempt.id, DraftInput(text=revised + "\n\n", version=2))
    second = store.submit(attempt.id, SubmissionInput(submission_id=uuid4(), draft_version=3))
    # A snapshot saved before trimming should produce the same diff as a clean one.
    with sqlite3.connect(store.db_path) as conn:
        conn.execute("UPDATE writing_submissions SET text = ? WHERE id = ?", (draft, str(first.id)))
    changes = store.compare_with_previous(second.id)
    assert "".join(change.text for change in changes if change.kind != "added") == body
    assert "".join(change.text for change in changes if change.kind != "removed") == revised


def test_writing_mark_keeps_utf16_excerpt_and_updates_across_reopening(tmp_path: Path):
    store = LanguageLearningStore(tmp_path)
    task_data = TaskInput(title="Letter", instructions="Write a letter", target_language="English")
    attempt = store.open_attempt(store.create_task(task_data).id)
    original = "✨😀 A sentence. Another line."
    saved = store.save_draft(attempt.id, DraftInput(text=original, version=0))
    request = WritingMarkInput(
        id=uuid4(), draft_version=saved.draft_version, start=4, end=15, color="yellow"
    )
    mark = store.create_mark(attempt.id, request)
    assert mark.quote == "A sentence."
    assert store.create_mark(attempt.id, request) == mark
    store.save_draft(
        attempt.id, DraftInput(text="Opening. " + original, version=saved.draft_version)
    )
    reopened = LanguageLearningStore(tmp_path)
    updated = reopened.update_mark(
        attempt.id, mark.id, WritingMarkUpdate(color="purple", addressed=True)
    )
    assert updated.quote == mark.quote and updated.draft_text == original
    assert updated.addressed and updated.color == "purple"
    assert reopened.list_marks(attempt.id) == [updated]
    other = reopened.open_attempt(reopened.create_task(task_data).id)
    reopened.remove_mark(other.id, mark.id)
    assert reopened.list_marks(attempt.id) == [updated]
    reopened.remove_mark(attempt.id, mark.id)
    assert reopened.list_marks(attempt.id) == []


def test_removing_material_also_detaches_linked_writing_tasks(tmp_path: Path):
    store = LanguageLearningStore(tmp_path)
    reference = store.create_material(MaterialInput(title="Example", text="Example text"))
    other = store.create_material(MaterialInput(title="Notes", text="Keep these notes"))
    task = store.create_task(
        TaskInput(
            title="Email",
            instructions="Write an invitation",
            target_language="English",
            material_id=reference.id,
        )
    )
    attempt = store.open_attempt(task.id)
    store.remove_material(reference.id)
    store.remove_material(reference.id)

    reopened = LanguageLearningStore(tmp_path)
    assert reopened.list_materials() == [other]
    updated_task = reopened.get_task(task.id)
    assert updated_task.material_id is None
    assert updated_task.material_snapshot is None
    assert reopened.get_attempt(attempt.id) == attempt


def test_removing_task_cascades_all_writing_artifacts(tmp_path: Path):
    store = LanguageLearningStore(tmp_path)
    task = store.create_task(
        TaskInput(title="Email", instructions="Write it", target_language="English")
    )
    attempt = store.open_attempt(task.id)
    store.save_draft(attempt.id, DraftInput(text="Draft text", version=0))
    store.submit(attempt.id, SubmissionInput(submission_id=uuid4(), draft_version=1))

    store.remove_task(task.id)

    reopened = LanguageLearningStore(tmp_path)
    assert reopened.list_tasks() == []
    with pytest.raises(RecordNotFound):
        reopened.get_attempt(attempt.id)


def test_guidance_reads_the_currently_selected_reference(tmp_path: Path):
    store = LanguageLearningStore(tmp_path)
    first = store.create_material(MaterialInput(title="First", text="First reference text"))
    second = store.create_material(MaterialInput(title="Second", text="Replacement reference text"))
    task = store.create_task(
        TaskInput(title="Essay", instructions="Write an invitation", target_language="English")
    )
    attempt = store.open_attempt(task.id)
    prompts = []

    async def fake_complete(config, prompt, **kwargs):
        prompts.append(json.loads(prompt))
        return "Writing guidance."

    with (
        patch(
            "deeptutor.language_learning.guidance._resolve_feedback_model", return_value=object()
        ),
        patch("deeptutor.services.llm.factory.complete_with_config", side_effect=fake_complete),
    ):
        for material_id in (first.id, second.id, None):
            store.set_task_material(task.id, material_id)
            asyncio.run(
                guide_writing(
                    store, attempt.id, WritingGuidanceInput(mode="plan", text="", draft_version=0)
                )
            )

    assert [prompt["material"] for prompt in prompts] == [first.text, second.text, ""]
    assert LanguageLearningStore(tmp_path).get_task(task.id).material_id is None
