"""Contract tests for per-stage usage attribution.

``UsageTracker`` records every call with its attribution labels so
``summary()`` emits a ``breakdown`` next to the legacy turn-level totals.
Labels are optional; unlabeled calls group under empty labels, and the
legacy summary keys are untouched.
"""

from __future__ import annotations

from types import SimpleNamespace

from deeptutor.runtime.agentic.usage import UsageTracker, record_streamed_usage


def _frame(prompt: int, completion: int) -> SimpleNamespace:
    return SimpleNamespace(
        prompt_tokens=prompt,
        completion_tokens=completion,
        total_tokens=prompt + completion,
    )


def test_add_usage_keeps_agent_and_stage_labels() -> None:
    tracker = UsageTracker(model="gpt-test")
    tracker.add_usage(
        agent_name="ideation_agent",
        stage="ideation",
        model="gpt-test",
        system_prompt="s" * 35,
        user_prompt="u" * 35,
        response_text="r" * 70,
    )

    summary = tracker.summary()
    assert summary is not None
    row = summary["breakdown"][0]
    assert row["agent_name"] == "ideation_agent"
    assert row["stage"] == "ideation"
    assert row["model"] == "gpt-test"
    assert row["calls"] == 1
    assert row["prompt_tokens"] == 20  # 70 chars / 3.5
    assert row["completion_tokens"] == 20
    assert row["estimated_calls"] == 1


def test_streamed_frame_carries_labels() -> None:
    tracker = UsageTracker()
    record_streamed_usage(tracker, _frame(100, 20), agent_name="chat", stage="responding")

    summary = tracker.summary()
    assert summary is not None
    row = summary["breakdown"][0]
    assert row["stage"] == "responding"
    assert row["agent_name"] == "chat"
    assert row["estimated_calls"] == 0
    assert row["total_tokens"] == 120


def test_unlabeled_and_labeled_calls_group_separately() -> None:
    tracker = UsageTracker()
    record_streamed_usage(tracker, _frame(10, 5))
    record_streamed_usage(tracker, _frame(10, 5), stage="exploring")
    record_streamed_usage(tracker, _frame(10, 5), stage="exploring")

    summary = tracker.summary()
    rows = summary["breakdown"]
    assert len(rows) == 2
    by_stage = {row["stage"]: row for row in rows}
    assert by_stage[""]["calls"] == 1
    assert by_stage["exploring"]["calls"] == 2
    assert by_stage["exploring"]["total_tokens"] == 30


def test_breakdown_totals_match_legacy_totals() -> None:
    tracker = UsageTracker()
    record_streamed_usage(tracker, _frame(100, 40), stage="exploring")
    record_streamed_usage(tracker, None, input_chars=35, output_chars=70, stage="responding")

    summary = tracker.summary()
    assert sum(row["calls"] for row in summary["breakdown"]) == summary["total_calls"]
    assert sum(row["prompt_tokens"] for row in summary["breakdown"]) == summary["prompt_tokens"]
    assert (
        sum(row["completion_tokens"] for row in summary["breakdown"])
        == summary["completion_tokens"]
    )
    assert sum(row["total_tokens"] for row in summary["breakdown"]) == summary["total_tokens"]


def test_legacy_summary_keys_survive() -> None:
    tracker = UsageTracker(model="gpt-test")
    record_streamed_usage(tracker, _frame(100, 20), stage="exploring")

    summary = tracker.summary()
    for key in (
        "total_cost_usd",
        "total_tokens",
        "total_calls",
        "prompt_tokens",
        "completion_tokens",
    ):
        assert key in summary


def test_row_model_wins_over_tracker_model() -> None:
    tracker = UsageTracker(model="gpt-test")
    tracker.add_from_response(_frame(100, 20), model="other-model", stage="deep")

    row = tracker.summary()["breakdown"][0]
    assert row["model"] == "other-model"
    assert tracker.model == "gpt-test"  # headline model stays as constructed


def test_row_cost_matches_turn_level_pricing() -> None:
    tracker = UsageTracker(model="gpt-test")
    record_streamed_usage(tracker, _frame(100, 20), stage="exploring")

    summary = tracker.summary()
    row = summary["breakdown"][0]
    assert row["model"] == "gpt-test"
    # Single call, single model: the row must cost exactly what the
    # turn-level summary charges for it (same pricing table, same tokens).
    assert row["total_cost_usd"] == summary["total_cost_usd"]


def test_row_cost_for_unknown_model_never_crashes() -> None:
    # get_pricing() has a default fallback for unknown models (non-zero);
    # the row must mirror that instead of raising.
    tracker = UsageTracker(model="gpt-test")
    record_streamed_usage(tracker, _frame(100, 20), model="no-such-model", stage="deep")

    row = tracker.summary()["breakdown"][0]
    assert row["model"] == "no-such-model"
    assert isinstance(row["total_cost_usd"], float)
    assert row["total_cost_usd"] >= 0.0


def test_none_tracker_still_a_noop_with_labels() -> None:
    record_streamed_usage(None, _frame(1, 1), stage="x")  # must not raise


def test_empty_tracker_summary_stays_none() -> None:
    assert UsageTracker().summary() is None
    assert UsageTracker().breakdown() == []


def test_distinct_agent_names_do_not_merge() -> None:
    tracker = UsageTracker()
    record_streamed_usage(tracker, _frame(10, 5), agent_name="ideation", stage="responding")
    record_streamed_usage(tracker, _frame(10, 5), agent_name="generation", stage="responding")

    rows = tracker.summary()["breakdown"]
    assert {(row["agent_name"], row["stage"]) for row in rows} == {
        ("ideation", "responding"),
        ("generation", "responding"),
    }
