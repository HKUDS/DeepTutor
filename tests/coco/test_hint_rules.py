from __future__ import annotations

from deeptutor.coco import hint_rules
from deeptutor.coco.hint_rules import LEARNER_RULES_ZH, hint_max_tokens, hint_system_prompt


def test_learners_get_the_no_answer_rules_and_room_to_think() -> None:
    assert hint_system_prompt("BASE", learner=True) == "BASE" + LEARNER_RULES_ZH
    assert "绝不" in LEARNER_RULES_ZH and "从B出发" in LEARNER_RULES_ZH
    assert hint_max_tokens(120, learner=True) == hint_rules.LEARNER_MAX_TOKENS


def test_other_accounts_keep_the_upstream_prompt() -> None:
    assert hint_system_prompt("BASE", learner=False) == "BASE"
    assert hint_max_tokens(120, learner=False) == 120


def test_without_a_request_context_nobody_is_a_learner(monkeypatch) -> None:
    def broken():
        raise RuntimeError("no user")

    monkeypatch.setattr("deeptutor.multi_user.learning_access.current_learning_policy", broken)
    assert hint_system_prompt("BASE") == "BASE"


def test_the_learner_check_follows_the_account_policy(monkeypatch) -> None:
    monkeypatch.setattr(
        "deeptutor.multi_user.learning_access.current_learning_policy",
        lambda: {"locked_persona": "teacher"},
    )
    assert hint_system_prompt("BASE").endswith(LEARNER_RULES_ZH)
