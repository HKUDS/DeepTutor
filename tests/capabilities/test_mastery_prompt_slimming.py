"""Mastery prompt and schema slimming must not lose any rule.

Each rule now lives in exactly one place — the tool schema for tool
mechanics, the playbook for teaching strategy. These tests pin the rules
that were moved, keep every rule present somewhere, and keep the English
and Chinese playbooks aligned line by line.
"""

from __future__ import annotations

import json
from pathlib import Path
import re

import pytest
import yaml

from deeptutor.capabilities.mastery.tools import (
    MasteryAssessTool,
    MasteryDeferObjectiveTool,
    MasteryGradeTool,
    MasteryNoteExplainedTool,
    MasteryPrepareLessonTool,
    MasteryProfileTool,
    MasteryQuizTool,
    MasteryRepairQuestionTool,
    MasteryReviseTool,
    MasterySkipQuestionTool,
    MasteryStatusTool,
)

PROMPTS = Path(__file__).resolve().parents[2] / "deeptutor/capabilities/mastery/prompts"
LANGUAGES = ["en", "zh"]


def _schema(tool) -> dict:
    return tool.get_definition().to_openai_schema()["function"]


def _schema_text(tool) -> str:
    return json.dumps(_schema(tool), ensure_ascii=False)


def _pack(language: str) -> dict:
    return yaml.safe_load((PROMPTS / language / "mastery_loop.yaml").read_text(encoding="utf-8"))


def _descriptions(node) -> list[str]:
    found = []
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "description" and isinstance(value, str):
                found.append(value)
            else:
                found.extend(_descriptions(value))
    elif isinstance(node, list):
        for item in node:
            found.extend(_descriptions(item))
    return found


def _lines(playbook: str) -> list[str]:
    return [line for line in playbook.splitlines() if line.strip()]


def _shape(line: str) -> tuple[bool, bool, list[str]]:
    """(is_list_item, starts_bold, distinct backticked identifiers) of a playbook line."""
    return (
        line.startswith("- "),
        bool(re.match(r"^(- )?\*\*", line)),
        sorted(set(re.findall(r"`([^`]+)`", line))),
    )


# --- English and Chinese playbooks say the same things in the same order ---


def test_playbooks_align_line_by_line() -> None:
    en = _lines(_pack("en")["playbook"])
    zh = _lines(_pack("zh")["playbook"])
    assert len(en) == len(zh)
    for index, (en_line, zh_line) in enumerate(zip(en, zh, strict=True)):
        assert _shape(en_line) == _shape(zh_line), (index, en_line[:60], zh_line[:30])


def test_zh_playbook_has_the_sections_english_has() -> None:
    zh = _pack("zh")["playbook"]
    # Paragraphs that only the English pack carried before alignment.
    assert "PDF 证据按需准备" in zh
    assert "考试练习" in zh
    assert "不受支持的定性组合" in zh


@pytest.mark.parametrize("key", ["loop", "session_frame", "session", "status_guide"])
def test_other_sections_keep_the_same_identifiers(key: str) -> None:
    en = json.dumps(_pack("en")[key], ensure_ascii=False)
    zh = json.dumps(_pack("zh")[key], ensure_ascii=False)
    assert sorted(set(re.findall(r"`([^`]+)`", en))) == sorted(set(re.findall(r"`([^`]+)`", zh)))


def test_notices_exist_in_both_languages() -> None:
    assert set(_pack("en")["notices"]) == set(_pack("zh")["notices"])
    assert {
        "assessment_not_recorded",
        "assessment_needs_clarification",
        "assessment_coverage_gap",
        "assessment_covered_only",
    } <= set(_pack("en")["notices"])


# --- Every rule still lives somewhere: playbook or tool schema ---


@pytest.mark.parametrize("language", LANGUAGES)
def test_playbook_keeps_teaching_rules(language: str) -> None:
    playbook = _pack(language)["playbook"]
    for name in (
        "mastery_quiz",
        "mastery_grade",
        "mastery_assess",
        "mastery_note_explained",
        "mastery_repair_question",
        "mastery_skip_question",
        "mastery_defer_objective",
        "mastery_prepare_lesson",
        "mastery_revise",
        "mastery_profile",
        "mastery_profile.teaching_strategy",
        "mastery_profile.teaching_updates",
        "mastery_mode",
        "mastery_paths",
        "mastery_switch",
        "mastery_leave",
        "ask_user",
        "read_source",
        "complete",
        "remaining_question_ids",
        "required_visual_tasks",
        "visual",
        "unavailable",
        "intake_needed",
        "mastered: true",
        "pending_action: resume",
    ):
        assert f"`{name}`" in playbook, (language, name)


@pytest.mark.parametrize("language", LANGUAGES)
def test_answered_question_is_graded_from_the_loop_protocol(language: str) -> None:
    system = _pack(language)["loop"]["system"]
    for name in ("answered", "learner_answer", "question_id", "mastery_grade"):
        assert f"`{name}`" in system, (language, name)


def test_grade_schema_asks_for_question_id() -> None:
    props = _schema(MasteryGradeTool())["parameters"]["properties"]
    assert "Pass it whenever you have it" in props["question_id"]["description"]


def test_assess_schema_owns_the_assessment_result_rules() -> None:
    schema = _schema(MasteryAssessTool())
    text = schema["description"]
    # The server judges the explanation; a pass flag from the model is ignored.
    assert "pass flag cannot grant mastery" in text
    assert "ignored" in schema["parameters"]["properties"]["passed"]["description"]
    # A non-passing result names one missing element to ask for next.
    assert "`next_step`" in text and "missing element" in text
    assert "explain it first if it was not taught yet" in text
    # An incomplete packet limits what is assessed; a gap records nothing.
    assert "covered facets" in text
    assert "`coverage_gap`" in text and "`instruction`" in text
    assert "do not rebuild unchanged objective preparation" in text
    assert "not recorded" in text


def test_prepare_lesson_schema_owns_preparation_mechanics() -> None:
    schema = _schema(MasteryPrepareLessonTool())
    text = schema["description"]
    assert "does not authorize assessment" in text
    assert "outline edits do not require preparation" in text
    props = schema["parameters"]["properties"]
    assert "objective ID" in props["knowledge_point_id"]["description"]
    assert "focus" in props


def test_question_lifecycle_schemas_own_their_mechanics() -> None:
    skip = _schema(MasterySkipQuestionTool())["description"]
    assert "unrecoverably stuck" in skip
    defer = _schema(MasteryDeferObjectiveTool())["description"]
    assert "mastery_skip_question" in defer
    repair = _schema_text(MasteryRepairQuestionTool())
    assert '"void"' in repair and '"correct"' in repair
    status = _schema_text(MasteryStatusTool())
    assert "include_teaching_history" in status


def test_quiz_required_fields_and_their_guidance_survive() -> None:
    schema = _schema(MasteryQuizTool())
    props = schema["parameters"]["properties"]
    item = props["questions"]["items"]
    assert item["required"] == ["knowledge_point_id", "question", "expected_answer"]
    assert "never its letter" in props["expected_answer"]["description"]
    assert "do NOT list the options" in props["question"]["description"]
    assert "shuffled" in props["options"]["description"]
    assert "option letter" in props["options"]["description"]
    assert "server-side" in props["explanation"]["description"]
    # Group items point back to the single-question rules instead of copying them.
    assert "same meanings and rules" in props["questions"]["description"]
    for name in ("replace_question_id", "replacement_request", "resume_question_id"):
        assert name in props


def test_quiz_group_items_keep_structure_without_repeating_prose() -> None:
    props = _schema(MasteryQuizTool())["parameters"]["properties"]
    item = props["questions"]["items"]
    assert set(item["properties"]) >= {
        "knowledge_point_id",
        "question",
        "expected_answer",
        "options",
        "explanation",
        "difficulty",
        "visual",
    }
    # Enumerations and nested shapes stay identical to the single question.
    assert item["properties"]["difficulty"]["enum"] == props["difficulty"]["enum"]
    assert item["properties"]["options"]["items"]["required"] == ["label", "body"]
    nested_prose = [
        text
        for name, value in item["properties"].items()
        if name != "visual"
        for text in _descriptions(value)
    ]
    assert nested_prose == []


def test_quiz_visual_description_keeps_source_rules() -> None:
    text = _schema(MasteryQuizTool())["parameters"]["properties"]["visual"]["description"]
    for phrase in ("rag", "asset_id", "accepted_answers", "ungraded", "guided practice", "mask"):
        assert phrase in text


def test_rules_moved_out_of_the_playbook_live_in_tool_descriptions() -> None:
    profile = _schema_text(MasteryProfileTool())
    for phrase in ("tentative", "helped", "teach_first", "probe_first", "expected_revision"):
        assert phrase in profile, phrase
    note = _schema(MasteryNoteExplainedTool())["description"]
    assert "understanding" in note
    assert "explanation_quote" in _schema_text(MasteryNoteExplainedTool())
    revise = _schema(MasteryReviseTool())
    item = revise["parameters"]["properties"]["modules"]["items"]
    assert set(item["properties"]) >= {"module_id", "rewrite", "add", "remove"}


@pytest.mark.parametrize("language", LANGUAGES)
def test_status_guide_explains_snapshot_defaults(language: str) -> None:
    guide = _pack(language)["status_guide"]
    assert "`learning_stages`" in guide and "`visual_requirements`" in guide
    assert "`not_yet_covered`" in guide


# --- Tool mechanics are not restated in the playbook ---


@pytest.mark.parametrize("language", LANGUAGES)
def test_playbook_does_not_restate_tool_mechanics(language: str) -> None:
    playbook = _pack(language)["playbook"]
    for name in (
        "path_revision",
        "include_teaching_history",
        "explanation_quote",
        "replace_question_id",
        "replacement_request",
        "pending_action: replace",
        "next_step",
        "coverage_gap",
        "passed: true",
        "teach_first",
        "probe_first",
        "void",
        "asset_id",
        "accepted_answers",
        "pending_interaction.status",
    ):
        assert name not in playbook, (language, name)
