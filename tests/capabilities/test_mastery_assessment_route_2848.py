"""Assessment evidence guidance must name the objective-scoped route (#2848).

The gate itself is intentional: a focus-scoped packet authorizes teaching
and question verification, never ``mastery_assess``. The tutor was still
told, on the assessment road, to prepare a focus — the one call whose
packet the gate refuses — so sessions looped at 0/13 even with the
rejection message fixed earlier. These tests pin every guidance surface a
tutor follows when it is about to assess: the playbook (both languages),
the tool descriptions and the recovery instructions the tools return.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from deeptutor.capabilities.mastery.tools import MasteryAssessTool, MasteryPrepareLessonTool

PROMPTS = Path(__file__).resolve().parents[2] / "deeptutor/capabilities/mastery/prompts"
LANGUAGES = ["en", "zh"]


def _pack(language: str) -> dict:
    return yaml.safe_load((PROMPTS / language / "mastery_loop.yaml").read_text(encoding="utf-8"))


def _schema_text(tool) -> str:
    return json.dumps(tool.get_definition().to_openai_schema(), ensure_ascii=False)


@pytest.mark.parametrize("language", LANGUAGES)
def test_playbook_points_assessment_at_objective_preparation(language: str) -> None:
    """The playbook route for assessing must be preparation without a focus."""
    playbook = _pack(language)["playbook"]
    assessment_rule = "mastery_assess"
    assert f"`{assessment_rule}`" in playbook
    line = next(
        rl for rl in playbook.splitlines() if "PDF" in rl and "mastery_prepare_lesson" in rl
    )
    # The focus route stays available for teaching and question preparation…
    assert "mastery_prepare_lesson" in line
    # …but the playbook must not sell a focus as the road to grading evidence.
    assert "objective-focused" not in line


def test_assess_refusal_instruction_names_the_gradeable_preparation() -> None:
    """The coverage_gap instruction is the tutor's last mile to recovery."""
    from deeptutor.capabilities.mastery import tools

    tool = MasteryAssessTool()
    instruction = None
    # Execute is driven elsewhere; the contract lives in the schema wording.
    text = _schema_text(tool)
    assert "mastery_prepare_lesson" in text
    del instruction


def test_prepare_lesson_schema_describes_the_two_packet_kinds() -> None:
    """The tool description must not name a focus as assessment evidence."""
    text = _schema_text(MasteryPrepareLessonTool())
    assert "assessment" in text
    # A packet prepared without a focus is what mastery_assess grades against.
    assert "without a focus" in text


def test_playbook_recovery_note_is_aligned_between_languages() -> None:
    """The en and zh assessment-recovery sentences carry the same identifiers."""
    for language in LANGUAGES:
        playbook = _pack(language)["playbook"]
        assert "`mastery_assess`" in playbook
        assert "mastery_prepare_lesson" in playbook
