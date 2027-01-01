"""End-to-end invariants for a single, disposable loop request."""

from copy import deepcopy
from types import SimpleNamespace

import pytest

from deeptutor.agents.loop import request_plan
from deeptutor.services.llm.image_replay import deduplicate_user_images
from deeptutor.services.session import token_encoding


@pytest.fixture(autouse=True)
def offline_counter(monkeypatch):
    monkeypatch.setattr(token_encoding, "model_encoding", lambda model: None)


def fit(messages, window=4096, target=1200, history=1, schemas=None, snapshots=None, **kwargs):
    return request_plan.plan_request(
        messages,
        schemas,
        config=SimpleNamespace(context_window=window, context_window_source="global"),
        model="opaque-deployment",
        output_target=target,
        history_end=history,
        snapshots=snapshots or {},
        overflow_message="cannot fit",
        **kwargs,
    )


def batch(identifier, text):
    return [
        {
            "role": "assistant",
            "content": "collected references",
            "reasoning_content": "private",
            "tool_calls": [{"id": identifier, "function": {"name": "lookup", "arguments": "{}"}}],
        },
        {"role": "tool", "tool_call_id": identifier, "content": text},
    ]


def test_compaction_keeps_the_cached_prefix_and_recent_receipts():
    prefix = [
        {"role": "system", "content": "rules"},
        {"role": "user", "content": "old"},
        {"role": "assistant", "content": "reply"},
        {"role": "user", "content": "current goal and constraints"},
    ]
    latest = batch("recent", "latest evidence")
    original = [
        *prefix,
        *batch(
            "old",
            "x" * 7000 + ' outputs/report.md {"error":"offline","next_step":"check"} ' + "x" * 7000,
        ),
        *latest,
    ]
    a, b = deepcopy(original), deepcopy(original)
    plan = fit(a, history=3, goal="actual goal")
    assert plan.folded == 1
    assert a[: len(prefix)] == prefix and a[-2:] == latest
    record = a[len(prefix)]["content"]
    assert all(x in record for x in ("outputs/report.md", "offline", "next_step"))
    assert "private" not in record and "actual goal" in record
    fit(b, history=3, goal="actual goal")
    assert a == b
    assert len(original) == 8


def test_eviction_preserves_latest_snapshot_and_restores_image_after_dedup():
    image = {"type": "image_url", "image_url": {"url": "data:image/png;base64,xxx"}}
    source = [
        {"role": "system", "content": "rules"},
        {"role": "user", "content": [image]},
        {"role": "assistant", "content": "z" * 21000},
        {"role": "user", "content": "fact"},
        {"role": "user", "content": [image]},
    ]
    messages = deduplicate_user_images(source)
    assert image not in messages[-1]["content"]
    plan = fit(messages, window=6500, history=4, snapshots={3: "runtime"}, source_messages=source)
    assert plan.snapshots == {1: "runtime"}
    assert messages[-1]["content"][-1] == image
    assert plan.input_tokens > 4096 and plan.removed == 2


@pytest.mark.parametrize(
    "actual,counter,factor",
    [(0, "heuristic", 1), (99999, "heuristic", 2), (4000, "other", 1), (1, "heuristic", 1)],
)
def test_observations_never_shrink_or_cross_counters(actual, counter, factor):
    messages = [{"role": "system", "content": "sys"}, {"role": "user", "content": "z" * 6000}]
    original = deepcopy(messages)
    plan = fit(
        messages,
        schemas=[{"function": {"name": "tool", "description": "z" * 140}}],
        calibration={"counter": counter, "estimated": 500, "observed": actual},
    )
    assert messages == original
    assert plan.input_tokens == plan.estimated * factor
    assert plan.calibrated == (factor != 1)
    assert (
        plan.input_tokens
        + plan.safety_margin_tokens
        + plan.reserved_output_tokens
        + plan.readout()["available_tokens"]
        == plan.window
    )
    assert 256 <= plan.reserved_output_tokens <= plan.output_target
    assert plan.window_source == "global"


def test_refuse_oversize_mandatory_payload_even_without_history():
    with pytest.raises(request_plan.ContextOverflow, match="cannot fit"):
        fit([{"role": "user", "content": "问题" * 1500}], schemas=[{"description": "z" * 2000}])


def test_cold_estimate_accounts_for_non_ascii_and_token_like_input():
    assert token_encoding.estimate_text("中文" * 80) > token_encoding.estimate_text("ab" * 80) * 3
    assert token_encoding.estimate_text("") == 0
    assert token_encoding.estimate_text("📚" * 60) >= 100
    assert fit([{"role": "user", "content": "<|endoftext|>"}]).input_tokens > 0


def test_anthropic_thinking_respects_the_loop_output_reservation():
    from deeptutor.services.llm.provider_core.anthropic_provider import AnthropicProvider

    provider = object.__new__(AnthropicProvider)
    provider._supports_prompt_caching = False
    provider._binding = "anthropic"
    provider.extra_headers = {}
    for limit in (512, 4096, 8192):
        payload = provider._build_kwargs(
            [{"role": "user", "content": "hello"}],
            None,
            "claude-sonnet-4-5",
            limit,
            0.7,
            "high",
            None,
            respect_output_ceiling=True,
        )
        assert payload["max_tokens"] == limit
        if limit == 512:
            assert "thinking" not in payload
        else:
            assert 1024 <= payload["thinking"]["budget_tokens"] < limit


def test_legacy_partner_model_switch_does_not_inherit_previous_model_limit(monkeypatch):
    from deeptutor.services.llm.config import LLMConfig
    from deeptutor.services.model_selection import llm
    from deeptutor.services.partners import model_runtime

    default = LLMConfig(
        model="gpt-4",
        api_key="test",
        base_url="https://example.invalid",
        binding="openai",
        context_window=8192,
    )
    monkeypatch.setattr(
        model_runtime, "resolve_llm_config_for_selection", lambda selection: default
    )
    monkeypatch.setattr(llm, "chat_request_limits", lambda: (120000, 8000))
    legacy = model_runtime.resolve_partner_llm_config(SimpleNamespace(model="new-deployment"))
    assert (legacy.context_window, legacy.context_window_source) == (120000, "global")
    assert default.context_window == 8192
