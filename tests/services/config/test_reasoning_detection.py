"""Metadata discovery never guesses levels or sends completion requests."""

from unittest.mock import AsyncMock, MagicMock

import pytest

from deeptutor.services.llm.config import LLMConfig
from deeptutor.services.model_selection import reasoning_detection as detection


@pytest.mark.parametrize(
    ("metadata", "expected"),
    [
        ({"reasoning": {"supported_efforts": ["high", "low", "high"]}}, ["low", "high"]),
        ({"supported_reasoning_levels": [{"effort": "medium"}]}, ["medium"]),
        (
            {
                "capabilities": {
                    "effort": {
                        "supported": True,
                        "high": {"supported": True},
                        "max": {"supported": False},
                    }
                }
            },
            ["high"],
        ),
        ({"capabilities": {"effort": {"supported": False}}}, None),
        ({"capabilities": {"effort": {"supported": False}, "thinking": {"supported": False}}}, []),
        ({"supported_reasoning_efforts": []}, []),
        ({"supported_parameters": ["reasoning"]}, None),
        ({"supported_reasoning_efforts": ["invented"]}, ["invented"]),
        ({"supported_reasoning_efforts": "high"}, None),
    ],
)
def test_reads_only_explicit_levels(metadata, expected):
    payload = {"data": [{"id": "vendor/model", **metadata}]}
    assert detection.extract_reasoning_levels(payload, "vendor/model") == expected
    assert detection.extract_reasoning_levels(payload, "model") is None


def test_conflicting_records_remain_unknown():
    assert (
        detection.extract_reasoning_levels(
            {
                "data": [
                    {"id": "m", "supported_reasoning_levels": ["low"]},
                    {"id": "m", "supported_reasoning_levels": ["high"]},
                ]
            },
            "m",
        )
        is None
    )


@pytest.mark.parametrize(
    "model, declared, expected",
    [
        ("qwen3-test", ["low", "medium", "high"], ["high"]),
        ("qwen3-test", ["low", "medium"], []),
        ("qwen3-test", [], []),
        ("deepseek-ai/DeepSeek-R1", ["minimal", "low", "high", "max"], ["minimal", "high"]),
        ("deepseek-v4-pro", ["high", "max"], ["high", "max"]),
        ("qwen3-instruct", ["low", "high"], []),
        ("unknown-model", ["xhigh", "max"], ["xhigh", "max"]),
    ],
)
def test_metadata_is_limited_to_representable_transport_choices(model, declared, expected):
    config = LLMConfig(model=model, binding="custom", api_key="")
    assert detection.compatible_reasoning_levels(config, declared) == expected


def test_single_model_endpoint_can_resolve_alias_but_lists_stay_exact():
    record = {"id": "claude-opus-5-20261101", "supported_reasoning_levels": ["low", "high"]}
    assert detection.extract_reasoning_levels(record, "claude-opus-5-latest") is None
    assert detection.extract_reasoning_levels(
        record, "claude-opus-5-latest", resolved_model=True
    ) == ["low", "high"]
    assert (
        detection.extract_reasoning_levels({"data": [record]}, "different", resolved_model=True)
        is None
    )


def test_future_levels_remain_visible_but_cannot_be_adopted():
    levels = detection.extract_reasoning_levels(
        {"id": "m", "supported_reasoning_levels": ["low", "future"]}, "m"
    )
    assert levels == ["low", "future"]
    assert detection.compatible_reasoning_levels(
        LLMConfig(model="m", api_key="", binding="custom"), levels
    ) == ["low"]


@pytest.mark.parametrize("binding", ["minimax", "minimax_anthropic"])
def test_minimax_m4_adopts_only_native_effort_levels(binding):
    config = LLMConfig(model="MiniMax-M4", api_key="", binding=binding)
    declared = ["none", "minimal", "low", "medium", "high", "xhigh", "max"]
    assert detection.compatible_reasoning_levels(config, declared) == [
        "low",
        "medium",
        "high",
        "xhigh",
        "max",
    ]


def test_responses_uses_its_own_representable_levels():
    config = LLMConfig(
        model="qwen3-test", api_key="", binding="custom", api_format="openai_responses"
    )
    assert detection.compatible_reasoning_levels(config, ["none", "low", "medium", "high"]) == [
        "low",
        "medium",
        "high",
    ]


def test_native_anthropic_adopts_off_only_when_supported():
    config = LLMConfig(model="claude-opus-5", api_key="", binding="anthropic")
    assert detection.compatible_reasoning_levels(config, ["none", "minimal", "low", "high"]) == [
        "none",
        "low",
        "high",
    ]
    always_on = LLMConfig(model="claude-fable-5", api_key="", binding="anthropic")
    assert detection.compatible_reasoning_levels(always_on, ["none", "minimal", "low"]) == ["low"]


@pytest.mark.asyncio
async def test_cancelled_probe_skips_generation_and_window_detection(monkeypatch):
    from deeptutor.services.config import test_runner
    from deeptutor.services.llm import factory

    config = LLMConfig(model="m", api_key="", binding="custom")
    run = test_runner.TestRun(id="cancelled-probe", service="llm")

    async def cancel(*_args):
        run.cancelled = True
        return detection.ReasoningDetection(None, "unknown", "now")

    monkeypatch.setattr(test_runner, "resolve_llm_runtime_config", lambda **_kwargs: config)
    monkeypatch.setattr(test_runner, "get_model_catalog_service", MagicMock())
    monkeypatch.setattr(test_runner, "detect_reasoning_levels", cancel)
    monkeypatch.setattr(factory, "complete_with_config", AsyncMock())
    monkeypatch.setattr(test_runner, "detect_context_window", AsyncMock())
    assert await test_runner.ConfigTestRunner()._test_llm(run, catalog={}) is None
    factory.complete_with_config.assert_not_awaited()
    test_runner.detect_context_window.assert_not_awaited()


@pytest.mark.asyncio
async def test_metadata_survives_a_failed_generation_probe(monkeypatch):
    from deeptutor.services.config import loader, test_runner
    from deeptutor.services.llm import factory

    config = LLMConfig(model="m", api_key="", binding="custom")
    monkeypatch.setattr(test_runner, "resolve_llm_runtime_config", lambda **_kwargs: config)
    catalog_service = MagicMock()
    catalog_service.get_active_model.return_value = {}
    monkeypatch.setattr(test_runner, "get_model_catalog_service", lambda: catalog_service)
    monkeypatch.setattr(
        test_runner,
        "detect_reasoning_levels",
        AsyncMock(
            return_value=detection.ReasoningDetection(
                ["high"], "provider_metadata", "now", ["high"]
            )
        ),
    )
    monkeypatch.setattr(loader, "get_agent_params", lambda _name: {})
    monkeypatch.setattr(
        factory, "complete_with_config", AsyncMock(side_effect=ValueError("generation failed"))
    )
    run = test_runner.TestRun(id="failed-probe", service="llm")
    with pytest.raises(ValueError, match="generation failed"):
        await test_runner.ConfigTestRunner()._test_llm(run, catalog={})
    event = next(event for event in run.events if event["type"] == "reasoning_levels")
    assert event["levels"] == ["high"]
    assert event["selectable_levels"] == ["high"]


@pytest.mark.asyncio
async def test_codex_uses_managed_catalog_without_http(monkeypatch):
    http = MagicMock(side_effect=AssertionError("No HTTP request expected"))
    monkeypatch.setattr(detection.aiohttp, "ClientSession", http)
    config = LLMConfig(model="m", api_key="", binding="openai_codex")
    result = await detection.detect_reasoning_levels(
        config, {"codex_supported_reasoning_levels": ["low", "high"]}
    )
    assert result.levels == ["low", "high"]
    assert result.source == "managed_catalog"
    http.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "binding,base_url,model,expected_url",
    [
        ("custom", "https://gateway.test/v1", "m", "https://gateway.test/v1/models"),
        (
            "minimax",
            "https://gateway.test/v1",
            "MiniMax-M4",
            "https://gateway.test/v1/models",
        ),
        (
            "minimax_anthropic",
            "https://gateway.test",
            "MiniMax-M4",
            "https://gateway.test/v1/models/MiniMax-M4",
        ),
        (
            "anthropic",
            "https://gateway.test/v1",
            "claude-opus-4-8",
            "https://gateway.test/v1/models/claude-opus-4-8",
        ),
        (
            "anthropic",
            "https://gateway.test",
            "anthropic/claude-opus-4-8",
            "https://gateway.test/v1/models/claude-opus-4-8",
        ),
        (
            "anthropic",
            "https://gateway.test/proxy/v1/messages",
            "anthropic/claude-opus-4-8",
            "https://gateway.test/proxy/v1/models/claude-opus-4-8",
        ),
    ],
)
@pytest.mark.parametrize(
    "status, body, expected",
    [
        (200, b'{"data":[{"id":"m","reasoning":{"supported_efforts":["low"]}}]}', ["low"]),
        (200, b"{invalid", None),
        (200, b"[" * 1500 + b"0" + b"]" * 1500, None),
        (200, b" " * 2_000_001, None),
        (401, b"", None),
        (403, b"", None),
        (429, b"", None),
        (302, b"", None),
    ],
)
async def test_metadata_request_is_bounded_and_does_not_follow_redirects(
    monkeypatch, status, body, expected, binding, base_url, model, expected_url
):
    async def chunks(_size):
        resolved_model = model.removeprefix("anthropic/")
        payload = body.replace(b'"id":"m"', f'"id":"{resolved_model}"'.encode())
        for index in range(0, len(payload), _size):
            yield payload[index : index + _size]

    response = MagicMock(status=status)
    response.content.iter_chunked = chunks
    response_context = AsyncMock()
    response_context.__aenter__.return_value = response
    session = MagicMock()
    session.get.return_value = response_context
    session_context = AsyncMock()
    session_context.__aenter__.return_value = session
    monkeypatch.setattr(detection.aiohttp, "ClientSession", MagicMock(return_value=session_context))
    config = LLMConfig(
        model=model,
        api_key="test-token",
        binding=binding,
        base_url=base_url,
        extra_headers={"X-Test": "value"},
    )
    result = await detection.detect_reasoning_levels(config)
    assert result.levels == expected
    args, kwargs = session.get.call_args
    assert args == (expected_url,)
    assert kwargs["allow_redirects"] is False
    assert kwargs["headers"]["X-Test"] == "value"
    if binding in {"anthropic", "minimax_anthropic"}:
        assert kwargs["headers"]["x-api-key"] == "test-token"
        assert "Authorization" not in kwargs["headers"]
    else:
        assert kwargs["headers"]["Authorization"] == "Bearer test-token"


@pytest.mark.asyncio
async def test_transport_failure_is_unknown(monkeypatch):
    monkeypatch.setattr(
        detection.aiohttp, "ClientSession", MagicMock(side_effect=detection.aiohttp.ClientError())
    )
    result = await detection.detect_reasoning_levels(
        LLMConfig(model="m", api_key="", base_url="https://gateway.test/v1")
    )
    assert result.levels is None
    assert result.source == "unknown"


@pytest.mark.asyncio
async def test_budget_based_anthropic_models_keep_manual_thinking_controls(monkeypatch):
    http = MagicMock(side_effect=AssertionError("No effort metadata request expected"))
    monkeypatch.setattr(detection.aiohttp, "ClientSession", http)
    result = await detection.detect_reasoning_levels(
        LLMConfig(
            model="claude-sonnet-4-5",
            binding="anthropic",
            api_key="",
            base_url="https://provider.test/v1",
        )
    )
    assert result.levels is None
    http.assert_not_called()


@pytest.mark.parametrize(
    "payload,expected",
    [
        (
            {
                "data": {
                    "id": "alias",
                    "model_info": {"supported_reasoning_levels": [" HIGH ", "LOW"]},
                }
            },
            ["low", "high"],
        ),
        (
            {"id": "alias", "capabilities": {"reasoning": {"supported_efforts": ["medium"]}}},
            ["medium"],
        ),
        (
            {
                "id": "alias",
                "supported_reasoning_levels": ["low"],
                "model_info": {"supported_reasoning_efforts": ["high"]},
            },
            None,
        ),
        ({"id": "alias", "supported_parameters": ["reasoning_effort"]}, None),
    ],
)
def test_gateway_explicit_metadata_shapes(payload, expected):
    assert detection.extract_reasoning_levels(payload, "alias") == expected


@pytest.mark.asyncio
@pytest.mark.parametrize("first_status", [200, 404, 401, 429, 302])
async def test_gateway_model_detail_fallback_is_bounded_and_exact(monkeypatch, first_status):
    def response(status, body):
        async def chunks(_size):
            yield body

        response = MagicMock(status=status)
        response.content.iter_chunked = chunks
        context = AsyncMock()
        context.__aenter__.return_value = response
        return context

    session = MagicMock()
    session.get.side_effect = [
        response(
            first_status, b'{"data":[{"id":"vendor/alias","supported_parameters":["reasoning"]}]}'
        ),
        response(
            200,
            b'{"data":{"id":"vendor/alias","model_info":{"supported_reasoning_levels":["LOW","MAX"]}}}',
        ),
    ]
    context = AsyncMock()
    context.__aenter__.return_value = session
    monkeypatch.setattr(detection.aiohttp, "ClientSession", MagicMock(return_value=context))
    result = await detection.detect_reasoning_levels(
        LLMConfig(
            model="vendor/alias",
            binding="custom",
            api_key="fixture",
            base_url="https://gateway.test/v1",
        )
    )
    if first_status in {200, 404}:
        assert result.levels == ["low", "max"]
        assert result.selectable_levels == ["low", "max"]
        assert [call.args[0] for call in session.get.call_args_list] == [
            "https://gateway.test/v1/models",
            "https://gateway.test/v1/models/vendor%2Falias",
        ]
    else:
        assert result.levels is None
        assert session.get.call_count == 1
    assert all(call.kwargs["allow_redirects"] is False for call in session.get.call_args_list)
    assert result.recommended_levels is None


@pytest.mark.asyncio
async def test_official_template_suggestions_are_not_detected_metadata(monkeypatch):
    http = MagicMock(
        side_effect=AssertionError("Official Models API does not publish these levels")
    )
    monkeypatch.setattr(detection.aiohttp, "ClientSession", http)
    result = await detection.detect_reasoning_levels(
        LLMConfig(
            model="gpt-6.2-sol", binding="openai", api_key="", base_url="https://api.openai.com/v1"
        )
    )
    assert result.levels is None
    assert result.source == "unknown"
    assert result.selectable_levels is None
    assert result.recommended_levels == ["low", "medium", "high", "xhigh", "max"]
    http.assert_not_called()


def test_openrouter_excludes_levels_remapped_by_the_provider():
    config = LLMConfig(model="z-ai/glm-5.3", api_key="", binding="openrouter")
    assert detection.compatible_reasoning_levels(
        config, ["none", "low", "medium", "high", "xhigh", "max"]
    ) == ["low", "high", "max"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "records",
    [
        [{"supported_reasoning_levels": ["low"]}, {"supported_reasoning_levels": ["high"]}],
        [
            {
                "supported_reasoning_levels": ["low"],
                "model_info": {"supported_reasoning_efforts": ["high"]},
            }
        ],
        [{"supported_reasoning_levels": "low"}],
    ],
)
async def test_invalid_declarations_do_not_fall_back_to_detail(monkeypatch, records):
    listing = {"data": [{"id": "alias", **record} for record in records]}
    detail = {"id": "alias", "supported_reasoning_levels": ["high"]}
    read = AsyncMock(side_effect=[(200, listing), (200, detail)])
    monkeypatch.setattr(detection, "_read_metadata", read)
    result = await detection.detect_reasoning_levels(
        LLMConfig(model="alias", binding="custom", api_key="", base_url="https://gateway.test/v1")
    )
    assert result.source == "unknown"
    assert result.levels is None
    read.assert_awaited_once()


@pytest.mark.parametrize("binding", ["minimax", "minimax_anthropic"])
def test_m3_adopts_conversation_toggle_values(binding):
    config = LLMConfig(model="MiniMax-M3", api_key="", binding=binding)
    assert detection.compatible_reasoning_levels(config, ["none", "low", "high"]) == [
        "none",
        "high",
    ]
    assert detection.compatible_reasoning_levels(config, ["none", "adaptive"]) == ["none", "high"]


def test_deepseek_preserves_distinct_enabled_levels():
    config = LLMConfig(model="deepseek-v4-pro", api_key="", binding="deepseek")
    assert detection.compatible_reasoning_levels(config, ["high", "max"]) == ["high", "max"]
