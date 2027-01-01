"""Tests for the research request-config helpers.

The legacy multi-agent prompt manifests (rephrase_agent.yaml,
decompose_agent.yaml, research_agent.yaml, note_agent.yaml,
reporting_agent.yaml) were deleted in the agentic-loop refactor. The
``sources`` knob was retired alongside them — tool composition now
goes through ``compose_enabled_tools`` like chat, driven by the user's
composer toggles plus the attached KB (auto-mounted as ``rag``). What
remains is coverage for the public ``request_config`` helpers that
drive runtime composition.
"""

from __future__ import annotations

import pytest

from deeptutor.agents.research.request_config import (
    MAX_CONFIRMED_SUBTOPICS,
    build_research_execution_policy,
    build_research_runtime_config,
    validate_research_request_config,
)
from deeptutor.runtime.request_contracts import validate_capability_config


def _outline_request(count: int) -> dict:
    return {
        "mode": "report",
        "depth": "quick",
        "confirmed_outline": [{"title": f"Topic {n}"} for n in range(count)],
    }


def test_confirmed_outline_accepts_the_limit_unchanged() -> None:
    config = validate_capability_config("deep_research", _outline_request(MAX_CONFIRMED_SUBTOPICS))

    assert [item["title"] for item in config["confirmed_outline"]] == [
        f"Topic {n}" for n in range(12)
    ]


def test_confirmed_outline_over_the_limit_is_refused_not_cut() -> None:
    """Turn admission runs this validator, so no turn or model call starts."""
    request = _outline_request(MAX_CONFIRMED_SUBTOPICS + 1)

    with pytest.raises(ValueError, match="has 13 sub-topics.*at most 12"):
        validate_capability_config("deep_research", request)

    assert len(request["confirmed_outline"]) == 13


def test_validate_research_request_config_accepts_minimal_payload() -> None:
    request = validate_research_request_config(
        {
            "mode": "notes",
            "depth": "quick",
        }
    )

    assert request.mode == "notes"
    assert request.depth == "quick"


def test_build_research_execution_policy_maps_intent_to_internal_settings() -> None:
    request = validate_research_request_config(
        {
            "mode": "comparison",
            "depth": "deep",
        }
    )
    policy = build_research_execution_policy(request_config=request)

    assert policy["planning"]["rephrase"]["enabled"] is True
    assert policy["planning"]["decompose"]["mode"] == "manual"
    assert policy["researching"]["execution_mode"] == "parallel"
    # Source-derived enable_* flags were removed: tool composition is
    # delegated to the shared ``compose_enabled_tools`` policy at runtime.
    assert "enable_rag" not in policy["researching"]
    assert "enable_web_search" not in policy["researching"]
    assert "enable_paper_search" not in policy["researching"]
    assert "enable_run_code" not in policy["researching"]
    assert "enabled_tools" not in policy["researching"]
    assert policy["reporting"]["style"] == "comparison"
    assert policy["queue"]["max_length"] == 8


def test_build_research_runtime_config_carries_intent_without_sources() -> None:
    request = validate_research_request_config(
        {
            "mode": "learning_path",
            "depth": "standard",
        }
    )

    runtime = build_research_runtime_config(
        base_config={
            "research": {
                "researching": {
                    "note_agent_mode": "auto",
                    "tool_timeout": 60,
                    "tool_max_retries": 2,
                    "paper_search_years_limit": 3,
                },
                "rag": {"default_mode": "hybrid"},
            },
        },
        request_config=request,
        kb_name="research-kb",
    )

    assert runtime["planning"]["decompose"]["mode"] == "auto"
    assert runtime["planning"]["decompose"]["auto_max_subtopics"] == 4
    assert runtime["researching"]["max_iterations"] == 3
    assert runtime["researching"]["execution_mode"] == "series"
    assert runtime["reporting"]["style"] == "learning_path"
    assert runtime["queue"]["max_length"] == 5
    assert runtime["rag"]["kb_name"] == "research-kb"
    assert runtime["intent"]["mode"] == "learning_path"
    assert runtime["intent"]["depth"] == "standard"
    assert "sources" not in runtime["intent"]
    assert "tools" not in runtime  # no source-derived tools overrides
