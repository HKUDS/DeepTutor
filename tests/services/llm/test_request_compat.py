from __future__ import annotations

import httpx

from deeptutor.services.llm.request_compat import (
    apply_reasoning_effort_tools_retry,
    classify_reasoning_param_error,
    error_text,
    is_image_input_unsupported,
    is_reasoning_effort_tools_incompatible,
    is_response_format_unsupported,
    is_stream_options_unsupported,
    is_tool_schema_unsupported,
    is_transient_transport_error,
    reasoning_effort_tools_retry_mode,
    without_reasoning_effort,
)


class _Response:
    text = "Unsupported parameter: stream_options"


class _ProviderError(Exception):
    response = _Response()


def test_error_text_prefers_provider_response_body() -> None:
    assert error_text(_ProviderError("generic message")) == (
        "unsupported parameter: stream_options"
    )


def test_request_compatibility_classifiers_match_known_provider_errors() -> None:
    assert is_stream_options_unsupported(ValueError("unknown parameter: stream_options"))
    assert is_tool_schema_unsupported(ValueError("function_declaration is unsupported"))
    assert is_tool_schema_unsupported(ValueError("unsupported parameter: tools"))
    assert is_tool_schema_unsupported(ValueError("unknown parameter: tools"))
    assert is_tool_schema_unsupported(
        ValueError("404_NOT_FOUND: function schema endpoint is unavailable")
    )
    assert is_image_input_unsupported(ValueError("content must be a string"))


def test_request_compatibility_classifiers_ignore_unrelated_errors() -> None:
    error = RuntimeError("rate limit exceeded")

    assert not is_stream_options_unsupported(error)
    assert not is_tool_schema_unsupported(error)
    assert not is_image_input_unsupported(error)


def test_tool_schema_classifier_ignores_errors_that_only_mention_tool() -> None:
    """Bare ``tool`` must not strip schemas — that silently disabled tools (#708)."""
    # A temperature / max_tokens rejection that happens to echo the tools list.
    echoed = ValueError("unsupported parameter: temperature. request included tools=[web_search]")
    assert not is_tool_schema_unsupported(echoed)
    assert not is_tool_schema_unsupported(RuntimeError("tool call timed out"))
    assert not is_tool_schema_unsupported(ValueError("failed while invoking tool web_search"))
    assert not is_tool_schema_unsupported(
        ValueError("404_NOT_FOUND: model endpoint /v1/models/missing was not found")
    )


def test_transient_transport_classifier_walks_wrapped_causes() -> None:
    try:
        try:
            raise httpx.ReadError("peer closed the stream")
        except httpx.ReadError as cause:
            raise RuntimeError("provider request failed") from cause
    except RuntimeError as error:
        assert is_transient_transport_error(error)


def test_transient_transport_classifier_excludes_provider_rejections() -> None:
    assert not is_transient_transport_error(RuntimeError("401 invalid API key"))
    assert not is_transient_transport_error(RuntimeError("429 rate limit exceeded"))


def test_logged_error_text_is_bounded() -> None:
    """A provider that echoes the request back must not fill the log with it.

    The log line exists so a user can attach it to a bug report, so an
    unbounded body would put the request — tool schemas, sometimes the
    messages — into a file headed for a public issue.
    """
    from deeptutor.services.llm.request_compat import (
        _MAX_LOGGED_ERROR_CHARS,
        apply_reasoning_effort_tools_retry,
        classify_reasoning_param_error,
        logged_error_text,
    )

    short = ValueError("unsupported parameter: tools")
    assert logged_error_text(short) == "unsupported parameter: tools"

    huge = ValueError("x" * (_MAX_LOGGED_ERROR_CHARS + 500))
    bounded = logged_error_text(huge)
    assert bounded.startswith("x" * 50)
    assert len(bounded) < _MAX_LOGGED_ERROR_CHARS + 40
    assert bounded.endswith("(+500 chars)")


def test_glm_text_only_content_rejection_is_recognized() -> None:
    for path in ("messages.content.type", "messages[0].content[1].type"):
        assert is_image_input_unsupported(ValueError(f"{path} 参数非法，取值范围 ['text']"))


def test_glm_unrelated_parameter_ranges_do_not_trigger_image_retry() -> None:
    for message in (
        "temperature 参数非法，取值范围 [0, 1]",
        "content.type 参数非法，取值范围 ['text']",
        "messages.content.type 参数非法，取值范围 ['text', 'audio']",
        "messages.content.type is unavailable",
    ):
        assert not is_image_input_unsupported(ValueError(message))


def test_response_format_classifier_matches_value_specific_rejections() -> None:
    """Providers that reject a response_format *value* without naming the
    parameter must still be detected so the drop-and-retry fires. DashScope
    answers ``'json_object' is not supported by this model`` (#docstring)."""
    assert is_response_format_unsupported(
        ValueError("'json_object' is not supported by this model")
    )
    assert is_response_format_unsupported(
        ValueError("'response_format.type' must be 'json_schema' or 'text'")
    )
    assert is_response_format_unsupported(ValueError("response_format is not supported"))


def test_response_format_classifier_ignores_unrelated_unsupported_params() -> None:
    """A generic unsupported-parameter error that never mentions response_format
    must not strip it (e.g. stream_options)."""
    assert not is_response_format_unsupported(ValueError("stream_options is not supported"))
    assert not is_response_format_unsupported(ValueError("unknown parameter: temperature"))
    assert not is_response_format_unsupported(RuntimeError("rate limit exceeded"))


def test_is_reasoning_param_unsupported_matches_only_400_reasoning_rejections():
    from deeptutor.services.llm import request_compat
    from deeptutor.services.llm.request_compat import (
        apply_reasoning_effort_tools_retry,
        classify_reasoning_param_error,
        is_reasoning_param_error,
        is_reasoning_param_unsupported,
    )

    assert "classify_reasoning_param_error" in request_compat.__all__
    assert "is_reasoning_param_error" in request_compat.__all__
    assert "is_reasoning_param_unsupported" in request_compat.__all__

    class FakeBadRequest(Exception):
        def __init__(self, msg: str, status_code: int = 400, body: object | None = None):
            super().__init__(msg)
            self.status_code = status_code
            if body is not None:
                self.body = body

    # Parameter-level rejections: retryable AND safe to cache per endpoint.
    for msg, status in (
        ("Unknown parameter: 'reasoning_effort'", 400),
        ("Extra inputs are not permitted: enable_thinking", 422),
        ("Unknown parameter: 'reasoning'", 400),
        ("Unsupported parameter: extra_body.reasoning", 400),
        ("Field reasoning is not supported by this model", 400),
        ("This model does not support reasoning_effort", 400),
        # Regressions from PR #2938 review: parameter-level rejections whose
        # wording contains broad tokens ("not a valid", "expected one of",
        # "only supports", or an unrelated field's literal_error) must still
        # classify as "param" so the endpoint disablement cache engages.
        ("unknown_parameter: reasoning_effort is not a valid parameter for this model", 400),
        ("reasoning_effort is not a valid parameter for this model", 400),
        (
            "Unknown parameter 'reasoning_effort'. Expected one of: messages, model, temperature, max_tokens.",
            400,
        ),
        (
            "Unknown parameter 'reasoning_effort'. This endpoint only supports: messages, model, temperature.",
            400,
        ),
        (
            "{'detail': ["
            "{'type': 'extra_forbidden', 'loc': ['body', 'reasoning_effort'], 'msg': 'Extra inputs are not permitted'}, "
            "{'type': 'literal_error', 'loc': ['body', 'temperature'], 'msg': 'Input should be 1.0'}"
            "]}",
            422,
        ),
    ):
        exc = FakeBadRequest(msg, status)
        assert classify_reasoning_param_error(exc) == "param", msg
        assert is_reasoning_param_unsupported(exc) is True, msg
        assert is_reasoning_param_error(exc) is True, msg

    # Structured body dict on SDK 422 exception with mixed fields.
    sdk_422 = FakeBadRequest(
        "Error code: 422",
        422,
        body={
            "detail": [
                {
                    "type": "extra_forbidden",
                    "loc": ["body", "reasoning_effort"],
                    "msg": "Extra inputs are not permitted",
                },
                {
                    "type": "literal_error",
                    "loc": ["body", "temperature"],
                    "msg": "Input should be 1.0",
                },
            ]
        },
    )
    assert classify_reasoning_param_error(sdk_422) == "param"
    assert is_reasoning_param_unsupported(sdk_422) is True

    # Value-level rejections: retryable once, must NOT cache parameter disablement.
    for msg, status in (
        ("Invalid value: 'high' for 'reasoning_effort'", 400),
        (
            "Unsupported value: 'reasoning_effort' does not support 'high' with this model. "
            "Supported values are: 'low' and 'medium'.",
            400,
        ),
        ("Unsupported parameter value: 'high' for 'reasoning_effort'", 400),
        # Mixed phrasing: parameter-unknown marker plus a value constraint must
        # stay value-level so the endpoint is not disabled for valid levels.
        (
            "Unsupported parameter: 'reasoning_effort'. Supported values are 'low' and 'medium'.",
            400,
        ),
        ("Unsupported parameter: reasoning_effort='high'", 400),
        ("Unknown parameter value for reasoning_effort, must be one of ['low']", 400),
        ("unsupported_parameter: thinking.type must be 'enabled' or 'disabled'", 400),
        ("reasoning_effort='high' is not supported", 400),
        ("'high' is not supported for reasoning_effort", 400),
        ("Model does not support 'high' for reasoning_effort", 400),
        ("reasoning_effort must be one of ['low', 'medium']", 400),
        (
            "{'detail': [{'type': 'literal_error', 'loc': ['body', 'reasoning_effort'], "
            "'msg': \"Input should be 'low' or 'medium'\", 'input': 'high'}]}",
            422,
        ),
    ):
        exc = FakeBadRequest(msg, status)
        assert classify_reasoning_param_error(exc) == "value", msg
        assert is_reasoning_param_unsupported(exc) is False, msg
        assert is_reasoning_param_error(exc) is True, msg

    # Unrelated errors: neither retryable nor cacheable.
    for msg, status in (
        ("Incorrect API key provided", 401),
        ("Rate limit reached for reasoning_effort requests", 429),
        ("Unknown parameter: 'max_tokens'", 400),
        ("Thinking mode does not support this tool_choice", 400),
        ("Maximum context length exceeded (reasoning_effort=high)", 400),
    ):
        exc = FakeBadRequest(msg, status)
        assert classify_reasoning_param_error(exc) is None, msg
        assert is_reasoning_param_unsupported(exc) is False, msg
        assert is_reasoning_param_error(exc) is False, msg


def test_openai_compat_provider_caches_reasoning_400_fallback_across_turns() -> None:
    import asyncio
    from types import SimpleNamespace

    from deeptutor.services.llm import capabilities as llm_capabilities
    from deeptutor.services.llm.capabilities import is_reasoning_params_disabled_at_runtime
    from deeptutor.services.llm.provider_core.openai_compat_provider import OpenAICompatProvider
    from deeptutor.services.provider_registry import find_by_name

    class FakeBadRequest(Exception):
        def __init__(self, msg: str, status_code: int = 400):
            super().__init__(msg)
            self.status_code = status_code

    llm_capabilities._RUNTIME_DISABLED_REASONING_PARAMS.clear()
    try:
        provider = OpenAICompatProvider(
            api_key="test-key",
            api_base="https://relay.example.com/v1",
            default_model="custom-chat",
            spec=find_by_name("custom"),
            provider_name="custom",
            configure_env=False,
        )
        seen_kwargs: list[dict] = []

        async def fake_create(**kwargs):
            seen_kwargs.append(dict(kwargs))
            if "reasoning_effort" in kwargs or "extra_body" in kwargs:
                raise FakeBadRequest("Unknown parameter: 'reasoning_effort'", 400)
            if kwargs.get("stream"):

                async def _stream():
                    yield SimpleNamespace(
                        choices=[
                            SimpleNamespace(
                                delta=SimpleNamespace(content="ok", tool_calls=None),
                                finish_reason="stop",
                            )
                        ]
                    )

                return _stream()
            return SimpleNamespace(
                choices=[
                    SimpleNamespace(
                        message=SimpleNamespace(content="ok", tool_calls=None),
                        finish_reason="stop",
                    )
                ],
                usage=None,
            )

        provider._client.chat.completions.create = fake_create  # type: ignore[method-assign]

        # First call hits 400 once, retries cleanly without reasoning params, and caches disablement.
        first = asyncio.run(
            provider.chat(
                messages=[{"role": "user", "content": "hi"}],
                model="custom-chat",
                reasoning_effort="high",
            )
        )
        assert first.content == "ok"
        assert len(seen_kwargs) == 2
        assert seen_kwargs[0].get("reasoning_effort") == "high"
        assert "reasoning_effort" not in seen_kwargs[1]
        assert (
            is_reasoning_params_disabled_at_runtime(
                "custom", "custom-chat", "https://relay.example.com/v1"
            )
            is True
        )
        assert (
            is_reasoning_params_disabled_at_runtime(
                "custom", "custom-chat", "https://RELAY.EXAMPLE.COM/v1/"
            )
            is True
        )
        assert (
            is_reasoning_params_disabled_at_runtime(
                "custom", "custom-chat", "https://other-relay.example.com/v1"
            )
            is False
        )
        assert is_reasoning_params_disabled_at_runtime("custom", "custom-chat") is False

        # Second call (streaming) skips reasoning params upfront without another 400 round-trip.
        second = asyncio.run(
            provider.chat_stream(
                messages=[{"role": "user", "content": "next turn"}],
                model="custom-chat",
                reasoning_effort="high",
            )
        )
        assert second.content == "ok"
        assert len(seen_kwargs) == 3
        assert "reasoning_effort" not in seen_kwargs[2]
    finally:
        llm_capabilities._RUNTIME_DISABLED_REASONING_PARAMS.clear()


def test_openai_compat_provider_stream_400_fallback_caches_disablement() -> None:
    import asyncio
    from types import SimpleNamespace

    from deeptutor.services.llm import capabilities as llm_capabilities
    from deeptutor.services.llm.capabilities import is_reasoning_params_disabled_at_runtime
    from deeptutor.services.llm.provider_core.openai_compat_provider import OpenAICompatProvider
    from deeptutor.services.provider_registry import find_by_name

    class FakeBadRequest(Exception):
        def __init__(self, msg: str, status_code: int = 400):
            super().__init__(msg)
            self.status_code = status_code

    llm_capabilities._RUNTIME_DISABLED_REASONING_PARAMS.clear()
    try:
        provider = OpenAICompatProvider(
            api_key="test-key",
            api_base="https://api.siliconflow.cn/v1",
            default_model="vendor/no-thinking-model",
            spec=find_by_name("siliconflow"),
            provider_name="siliconflow",
            configure_env=False,
        )
        seen_kwargs: list[dict] = []

        async def fake_create(**kwargs):
            seen_kwargs.append(dict(kwargs))
            extra = kwargs.get("extra_body") or {}
            if "enable_thinking" in extra:
                raise FakeBadRequest("Extra inputs are not permitted: enable_thinking", 422)

            async def _stream():
                yield SimpleNamespace(
                    choices=[
                        SimpleNamespace(
                            delta=SimpleNamespace(content="streamed", tool_calls=None),
                            finish_reason="stop",
                        )
                    ]
                )

            return _stream()

        provider._client.chat.completions.create = fake_create  # type: ignore[method-assign]

        result = asyncio.run(
            provider.chat_stream(
                messages=[{"role": "user", "content": "hi"}],
                model="vendor/no-thinking-model",
                reasoning_effort="high",
            )
        )
        assert result.content == "streamed"
        assert len(seen_kwargs) == 2
        assert seen_kwargs[0]["extra_body"] == {"enable_thinking": True}
        assert "extra_body" not in seen_kwargs[1]
        assert is_reasoning_params_disabled_at_runtime(
            "siliconflow", "vendor/no-thinking-model", "https://api.siliconflow.cn/v1"
        )
        assert not is_reasoning_params_disabled_at_runtime(
            "siliconflow", "vendor/no-thinking-model", "https://other.siliconflow.cn/v1"
        )
    finally:
        llm_capabilities._RUNTIME_DISABLED_REASONING_PARAMS.clear()


def test_openai_compat_provider_value_rejection_retries_once_without_disabling_low_on_a_or_b() -> (
    None
):
    """A relay rejecting ``high`` as an invalid value retries once but still receives ``low``,
    and another relay with the same binding and model ID is unaffected."""
    import asyncio
    from types import SimpleNamespace

    from deeptutor.services.llm import capabilities as llm_capabilities
    from deeptutor.services.llm.capabilities import is_reasoning_params_disabled_at_runtime
    from deeptutor.services.llm.provider_core.openai_compat_provider import OpenAICompatProvider
    from deeptutor.services.provider_registry import find_by_name

    class FakeBadRequest(Exception):
        def __init__(self, msg: str, status_code: int = 400):
            super().__init__(msg)
            self.status_code = status_code

    def _ok_response(stream: bool):
        if stream:

            async def _stream():
                yield SimpleNamespace(
                    choices=[
                        SimpleNamespace(
                            delta=SimpleNamespace(content="ok", tool_calls=None),
                            finish_reason="stop",
                        )
                    ]
                )

            return _stream()
        return SimpleNamespace(
            choices=[
                SimpleNamespace(
                    message=SimpleNamespace(content="ok", tool_calls=None),
                    finish_reason="stop",
                )
            ],
            usage=None,
        )

    for use_stream in (False, True):
        for err_msg in (
            "Invalid value: 'high' for 'reasoning_effort'. Supported values are: 'low'.",
            "Unsupported parameter: 'reasoning_effort'. Supported values are 'low' and 'medium'.",
        ):
            llm_capabilities._RUNTIME_DISABLED_REASONING_PARAMS.clear()
            try:
                relay_a = OpenAICompatProvider(
                    api_key="key-a",
                    api_base="https://relay-a.example.com/v1",
                    default_model="shared-model",
                    spec=find_by_name("custom"),
                    provider_name="custom",
                    configure_env=False,
                )
                relay_b = OpenAICompatProvider(
                    api_key="key-b",
                    api_base="https://relay-b.example.com/v1",
                    default_model="shared-model",
                    spec=find_by_name("custom"),
                    provider_name="custom",
                    configure_env=False,
                )
                seen_a: list[dict] = []
                seen_b: list[dict] = []

                async def fake_a(**kwargs):
                    seen_a.append(dict(kwargs))
                    if kwargs.get("reasoning_effort") == "high":
                        raise FakeBadRequest(err_msg, 400)
                    return _ok_response(bool(kwargs.get("stream")))

                async def fake_b(**kwargs):
                    seen_b.append(dict(kwargs))
                    return _ok_response(bool(kwargs.get("stream")))

                relay_a._client.chat.completions.create = fake_a  # type: ignore[method-assign]
                relay_b._client.chat.completions.create = fake_b  # type: ignore[method-assign]

                async def _call(provider: OpenAICompatProvider, effort: str):
                    if use_stream:
                        return await provider.chat_stream(
                            messages=[{"role": "user", "content": "hi"}],
                            model="shared-model",
                            reasoning_effort=effort,
                        )
                    return await provider.chat(
                        messages=[{"role": "user", "content": "hi"}],
                        model="shared-model",
                        reasoning_effort=effort,
                    )

                # 1. Send high to A -> rejected with 400, retries once without reasoning_effort.
                res1 = asyncio.run(_call(relay_a, "high"))
                assert res1.content == "ok"
                assert len(seen_a) == 2
                assert seen_a[0].get("reasoning_effort") == "high"
                assert "reasoning_effort" not in seen_a[1]
                assert not is_reasoning_params_disabled_at_runtime(
                    "custom", "shared-model", "https://relay-a.example.com/v1"
                )

                # 2. Send low to A -> A still receives low.
                res2 = asyncio.run(_call(relay_a, "low"))
                assert res2.content == "ok"
                assert len(seen_a) == 3
                assert seen_a[2].get("reasoning_effort") == "low"

                # 3. Send low to B -> B still receives low.
                res3 = asyncio.run(_call(relay_b, "low"))
                assert res3.content == "ok"
                assert len(seen_b) == 1
                assert seen_b[0].get("reasoning_effort") == "low"
            finally:
                llm_capabilities._RUNTIME_DISABLED_REASONING_PARAMS.clear()


def test_openai_compat_provider_param_rejection_cache_is_scoped_by_endpoint() -> None:
    """Caching a parameter-level rejection on Relay A must not disable reasoning params on Relay B."""
    import asyncio
    from types import SimpleNamespace

    from deeptutor.services.llm import capabilities as llm_capabilities
    from deeptutor.services.llm.capabilities import is_reasoning_params_disabled_at_runtime
    from deeptutor.services.llm.provider_core.openai_compat_provider import OpenAICompatProvider
    from deeptutor.services.provider_registry import find_by_name

    class FakeBadRequest(Exception):
        def __init__(self, msg: str, status_code: int = 400):
            super().__init__(msg)
            self.status_code = status_code

    def _ok():
        return SimpleNamespace(
            choices=[
                SimpleNamespace(
                    message=SimpleNamespace(content="ok", tool_calls=None),
                    finish_reason="stop",
                )
            ],
            usage=None,
        )

    llm_capabilities._RUNTIME_DISABLED_REASONING_PARAMS.clear()
    try:
        relay_a = OpenAICompatProvider(
            api_key="key-a",
            api_base="https://relay-a.example.com/v1",
            default_model="shared-model",
            spec=find_by_name("custom"),
            provider_name="custom",
            configure_env=False,
        )
        relay_b = OpenAICompatProvider(
            api_key="key-b",
            api_base="https://relay-b.example.com/v1",
            default_model="shared-model",
            spec=find_by_name("custom"),
            provider_name="custom",
            configure_env=False,
        )
        seen_a: list[dict] = []
        seen_b: list[dict] = []

        async def fake_a(**kwargs):
            seen_a.append(dict(kwargs))
            if "reasoning_effort" in kwargs:
                raise FakeBadRequest("Unknown parameter: 'reasoning_effort'", 400)
            return _ok()

        async def fake_b(**kwargs):
            seen_b.append(dict(kwargs))
            return _ok()

        relay_a._client.chat.completions.create = fake_a  # type: ignore[method-assign]
        relay_b._client.chat.completions.create = fake_b  # type: ignore[method-assign]

        # Relay A rejects the parameter itself -> retried once and cached for Relay A's endpoint.
        first = asyncio.run(
            relay_a.chat(
                messages=[{"role": "user", "content": "hi"}],
                model="shared-model",
                reasoning_effort="high",
            )
        )
        assert first.content == "ok"
        assert len(seen_a) == 2
        assert seen_a[0].get("reasoning_effort") == "high"
        assert "reasoning_effort" not in seen_a[1]
        assert is_reasoning_params_disabled_at_runtime(
            "custom", "shared-model", "https://relay-a.example.com/v1"
        )
        assert not is_reasoning_params_disabled_at_runtime(
            "custom", "shared-model", "https://relay-b.example.com/v1"
        )

        # Follow-up request to Relay A skips reasoning_effort upfront.
        second = asyncio.run(
            relay_a.chat(
                messages=[{"role": "user", "content": "again"}],
                model="shared-model",
                reasoning_effort="low",
            )
        )
        assert second.content == "ok"
        assert len(seen_a) == 3
        assert "reasoning_effort" not in seen_a[2]

        # Relay B (same binding + model ID, different API base) still receives low.
        third = asyncio.run(
            relay_b.chat(
                messages=[{"role": "user", "content": "hi B"}],
                model="shared-model",
                reasoning_effort="low",
            )
        )
        assert third.content == "ok"
        assert len(seen_b) == 1
        assert seen_b[0].get("reasoning_effort") == "low"
    finally:
        llm_capabilities._RUNTIME_DISABLED_REASONING_PARAMS.clear()


def test_openai_compat_provider_real_sdk_two_mocked_relays_preserve_low() -> None:
    """Exercise the real AsyncOpenAI SDK + BadRequestError path against two mocked relays."""
    import asyncio
    import importlib
    import json

    from deeptutor.services.llm import capabilities as llm_capabilities
    from deeptutor.services.llm.provider_core.openai_compat_provider import OpenAICompatProvider
    from deeptutor.services.provider_registry import find_by_name

    def _attach_mock_transport(provider: OpenAICompatProvider, handler):
        sdk = provider._client
        base = importlib.import_module(type(sdk).__module__.split(".")[0] + "._base_client")
        transport_mod = getattr(base, "httpx2", None) or base.httpx

        def _adapt(request):
            status, payload = handler(json.loads(request.content.decode("utf-8")))
            return transport_mod.Response(status, json=payload)

        provider._client = sdk.with_options(
            http_client=transport_mod.AsyncClient(transport=transport_mod.MockTransport(_adapt))
        )

    ok_body = {
        "id": "chatcmpl-test",
        "object": "chat.completion",
        "created": 0,
        "model": "shared-model",
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": "ok"},
                "finish_reason": "stop",
            }
        ],
    }

    async def _run() -> None:
        relay_a = OpenAICompatProvider(
            api_key="key-a",
            api_base="https://relay-a.example.com/v1",
            default_model="shared-model",
            spec=find_by_name("custom"),
            provider_name="custom",
            configure_env=False,
        )
        relay_b = OpenAICompatProvider(
            api_key="key-b",
            api_base="https://relay-b.example.com/v1",
            default_model="shared-model",
            spec=find_by_name("custom"),
            provider_name="custom",
            configure_env=False,
        )
        bodies_a: list[dict] = []
        bodies_b: list[dict] = []

        def handle_a(body: dict):
            bodies_a.append(body)
            if body.get("reasoning_effort") == "high":
                return (
                    400,
                    {
                        "error": {
                            "message": "Invalid value: 'high'. Supported values are: 'low'.",
                            "type": "invalid_request_error",
                            "param": "reasoning_effort",
                            "code": "invalid_value",
                        }
                    },
                )
            return 200, ok_body

        def handle_b(body: dict):
            bodies_b.append(body)
            return 200, ok_body

        _attach_mock_transport(relay_a, handle_a)
        _attach_mock_transport(relay_b, handle_b)

        try:
            r1 = await relay_a.chat(
                messages=[{"role": "user", "content": "1"}],
                model="shared-model",
                reasoning_effort="high",
            )
            assert r1.content == "ok"
            assert [b.get("reasoning_effort") for b in bodies_a] == ["high", None]

            r2 = await relay_a.chat(
                messages=[{"role": "user", "content": "2"}],
                model="shared-model",
                reasoning_effort="low",
            )
            assert r2.content == "ok"
            assert [b.get("reasoning_effort") for b in bodies_a] == ["high", None, "low"]

            r3 = await relay_b.chat(
                messages=[{"role": "user", "content": "3"}],
                model="shared-model",
                reasoning_effort="low",
            )
            assert r3.content == "ok"
            assert [b.get("reasoning_effort") for b in bodies_b] == ["low"]
        finally:
            await relay_a._client.close()
            await relay_b._client.close()

    llm_capabilities._RUNTIME_DISABLED_REASONING_PARAMS.clear()
    try:
        asyncio.run(_run())
    finally:
        llm_capabilities._RUNTIME_DISABLED_REASONING_PARAMS.clear()


def test_openai_compat_provider_degrades_both_response_format_and_reasoning_in_one_turn() -> None:
    """When a provider rejects both ``response_format`` and reasoning params sequentially,
    both non-streaming and streaming calls degrade through both in a single turn."""
    import asyncio
    from types import SimpleNamespace

    from deeptutor.services.llm import capabilities as llm_capabilities
    from deeptutor.services.llm.capabilities import (
        is_reasoning_params_disabled_at_runtime,
        is_response_format_disabled_at_runtime,
    )
    from deeptutor.services.llm.provider_core.openai_compat_provider import OpenAICompatProvider
    from deeptutor.services.provider_registry import find_by_name

    class FakeBadRequest(Exception):
        def __init__(self, msg: str, status_code: int = 400):
            super().__init__(msg)
            self.status_code = status_code

    def _ok_response(stream: bool):
        if stream:

            async def _stream():
                yield SimpleNamespace(
                    choices=[
                        SimpleNamespace(
                            delta=SimpleNamespace(content='{"ok": true}', tool_calls=None),
                            finish_reason="stop",
                        )
                    ]
                )

            return _stream()
        return SimpleNamespace(
            choices=[
                SimpleNamespace(
                    message=SimpleNamespace(content='{"ok": true}', tool_calls=None),
                    finish_reason="stop",
                )
            ],
            usage=None,
        )

    for use_stream in (False, True):
        for order in ("response_format_first", "reasoning_first"):
            llm_capabilities._RUNTIME_DISABLED_RESPONSE_FORMAT.clear()
            llm_capabilities._RUNTIME_DISABLED_REASONING_PARAMS.clear()
            try:
                provider = OpenAICompatProvider(
                    api_key="test-key",
                    api_base="https://combo-relay.example.com/v1",
                    default_model="combo-model",
                    spec=find_by_name("custom"),
                    provider_name="custom",
                    configure_env=False,
                )
                seen_kwargs: list[dict] = []

                async def fake_create(**kwargs):
                    seen_kwargs.append(dict(kwargs))
                    has_rf = kwargs.get("response_format") is not None
                    has_r = "reasoning_effort" in kwargs
                    if order == "response_format_first":
                        if has_rf:
                            raise FakeBadRequest(
                                "'json_object' is not supported by this model", 400
                            )
                        if has_r:
                            raise FakeBadRequest("Unknown parameter: 'reasoning_effort'", 400)
                    else:
                        if has_r:
                            raise FakeBadRequest("Unknown parameter: 'reasoning_effort'", 400)
                        if has_rf:
                            raise FakeBadRequest(
                                "'json_object' is not supported by this model", 400
                            )
                    return _ok_response(bool(kwargs.get("stream")))

                provider._client.chat.completions.create = fake_create  # type: ignore[method-assign]

                async def _invoke():
                    if use_stream:
                        return await provider.chat_stream(
                            messages=[{"role": "user", "content": "hi"}],
                            model="combo-model",
                            reasoning_effort="high",
                            response_format={"type": "json_object"},
                        )
                    return await provider.chat(
                        messages=[{"role": "user", "content": "hi"}],
                        model="combo-model",
                        reasoning_effort="high",
                        response_format={"type": "json_object"},
                    )

                res = asyncio.run(_invoke())
                assert res.content == '{"ok": true}'
                assert len(seen_kwargs) == 3
                assert seen_kwargs[0].get("response_format") == {"type": "json_object"}
                assert seen_kwargs[0].get("reasoning_effort") == "high"
                assert "response_format" not in seen_kwargs[2]
                assert "reasoning_effort" not in seen_kwargs[2]
                assert is_response_format_disabled_at_runtime("custom", "combo-model") is True
                assert (
                    is_reasoning_params_disabled_at_runtime(
                        "custom", "combo-model", "https://combo-relay.example.com/v1"
                    )
                    is True
                )
            finally:
                llm_capabilities._RUNTIME_DISABLED_RESPONSE_FORMAT.clear()
                llm_capabilities._RUNTIME_DISABLED_REASONING_PARAMS.clear()


def test_openai_compat_provider_compat_retry_is_bounded_on_persistent_error() -> None:
    """Compatibility degradation retries at most once per parameter class and never loops."""
    import asyncio

    from deeptutor.services.llm import capabilities as llm_capabilities
    from deeptutor.services.llm.provider_core.openai_compat_provider import OpenAICompatProvider
    from deeptutor.services.provider_registry import find_by_name

    class FakeBadRequest(Exception):
        def __init__(self, msg: str, status_code: int = 400):
            super().__init__(msg)
            self.status_code = status_code

    llm_capabilities._RUNTIME_DISABLED_RESPONSE_FORMAT.clear()
    llm_capabilities._RUNTIME_DISABLED_REASONING_PARAMS.clear()
    try:
        provider = OpenAICompatProvider(
            api_key="test-key",
            api_base="https://broken-relay.example.com/v1",
            default_model="broken-model",
            spec=find_by_name("custom"),
            provider_name="custom",
            configure_env=False,
        )
        calls = 0

        async def fake_create(**kwargs):
            nonlocal calls
            calls += 1
            if kwargs.get("response_format") is not None:
                raise FakeBadRequest("'json_object' is not supported by this model", 400)
            if "reasoning_effort" in kwargs:
                raise FakeBadRequest("Unknown parameter: 'reasoning_effort'", 400)
            raise FakeBadRequest("Invalid messages payload", 400)

        provider._client.chat.completions.create = fake_create  # type: ignore[method-assign]

        result = asyncio.run(
            provider.chat(
                messages=[{"role": "user", "content": "hi"}],
                model="broken-model",
                reasoning_effort="high",
                response_format={"type": "json_object"},
            )
        )
        assert result.finish_reason == "error"
        assert calls == 3
    finally:
        llm_capabilities._RUNTIME_DISABLED_RESPONSE_FORMAT.clear()
        llm_capabilities._RUNTIME_DISABLED_REASONING_PARAMS.clear()


def test_openai_compat_provider_caches_tricky_param_rejections_across_turns() -> None:
    """Endpoints returning parameter-level rejections with broad words
    ('not a valid parameter', 'Expected one of: messages, ...', or a 422
    mixing extra_forbidden on reasoning_effort with literal_error on
    temperature) must still cache disablement so 3 turns cost 4 calls, not 6."""
    import asyncio
    from types import SimpleNamespace

    from deeptutor.services.llm import capabilities as llm_capabilities
    from deeptutor.services.llm.capabilities import is_reasoning_params_disabled_at_runtime
    from deeptutor.services.llm.provider_core.openai_compat_provider import OpenAICompatProvider
    from deeptutor.services.provider_registry import find_by_name

    class FakeBadRequest(Exception):
        def __init__(self, msg: str, status_code: int = 400):
            super().__init__(msg)
            self.status_code = status_code

    phrasings = (
        ("unknown_parameter: reasoning_effort is not a valid parameter for this model", 400),
        (
            "Unknown parameter 'reasoning_effort'. Expected one of: messages, model, temperature, max_tokens.",
            400,
        ),
        (
            "{'detail': ["
            "{'type': 'extra_forbidden', 'loc': ['body', 'reasoning_effort'], 'msg': 'Extra inputs are not permitted'}, "
            "{'type': 'literal_error', 'loc': ['body', 'temperature'], 'msg': 'Input should be 1.0'}"
            "]}",
            422,
        ),
    )

    for err_msg, status_code in phrasings:
        llm_capabilities._RUNTIME_DISABLED_REASONING_PARAMS.clear()
        try:
            provider = OpenAICompatProvider(
                api_key="test-key",
                api_base="https://strict-relay.example.com/v1",
                default_model="strict-chat",
                spec=find_by_name("custom"),
                provider_name="custom",
                configure_env=False,
            )
            seen_kwargs: list[dict] = []

            async def fake_create(**kwargs):
                seen_kwargs.append(dict(kwargs))
                if "reasoning_effort" in kwargs:
                    raise FakeBadRequest(err_msg, status_code)
                return SimpleNamespace(
                    choices=[
                        SimpleNamespace(
                            message=SimpleNamespace(content="ok", tool_calls=None),
                            finish_reason="stop",
                        )
                    ],
                    usage=None,
                )

            provider._client.chat.completions.create = fake_create  # type: ignore[method-assign]

            async def _three_turns():
                for _ in range(3):
                    res = await provider.chat(
                        messages=[{"role": "user", "content": "hi"}],
                        model="strict-chat",
                        reasoning_effort="high",
                    )
                    assert res.content == "ok"

            asyncio.run(_three_turns())

            # Turn 1: 1 rejection + 1 retry; Turns 2 & 3: cached short-circuit (total 4 calls, not 6).
            assert len(seen_kwargs) == 4, (err_msg, len(seen_kwargs))
            assert "reasoning_effort" in seen_kwargs[0]
            assert all("reasoning_effort" not in call for call in seen_kwargs[1:])
            assert is_reasoning_params_disabled_at_runtime(
                "custom", "strict-chat", "https://strict-relay.example.com/v1"
            )
        finally:
            llm_capabilities._RUNTIME_DISABLED_REASONING_PARAMS.clear()


def test_reasoning_effort_tools_incompatibility_does_not_strip_tools() -> None:
    """Rejecting tools+reasoning_effort must route to dropping reasoning_effort, not tools (#2439)."""
    exc = ValueError(
        "400 Function tools with reasoning_effort are not supported for "
        "gpt-6-luna in /v1/chat/completions."
    )
    assert is_reasoning_effort_tools_incompatible(exc)
    assert not is_tool_schema_unsupported(exc)
    assert not is_reasoning_effort_tools_incompatible(ValueError("unsupported parameter: tools"))
    assert not is_reasoning_effort_tools_incompatible(RuntimeError("rate limit exceeded"))


def test_without_reasoning_effort_strips_top_level_and_extra_body() -> None:
    assert without_reasoning_effort({"model": "gpt-6-luna", "tools": []}) is None

    top = {"model": "gpt-6-luna", "reasoning_effort": "high", "tools": [{"name": "web_search"}]}
    stripped_top = without_reasoning_effort(top)
    assert stripped_top == {"model": "gpt-6-luna", "tools": [{"name": "web_search"}]}
    assert "reasoning_effort" in top  # original dict untouched

    extra_only = {"model": "m", "extra_body": {"reasoning_effort": "medium"}}
    assert without_reasoning_effort(extra_only) == {"model": "m"}

    extra_mixed = {"model": "m", "extra_body": {"reasoning_effort": "medium", "other": 1}}
    assert without_reasoning_effort(extra_mixed) == {"model": "m", "extra_body": {"other": 1}}


def test_default_reasoning_conflict_is_conditional_and_uses_explicit_none() -> None:
    text = (
        "On this model, function tools conflict with the default 'reasoning_effort' "
        "in Chat Completions. To disable reasoning in Chat, set 'reasoning_effort' to 'none'."
    )
    request = httpx.Request("POST", "https://example.invalid/v1/chat/completions")
    for status in (400, 422, 401, 429):
        exc = httpx.HTTPStatusError(
            text, request=request, response=httpx.Response(status, text=text, request=request)
        )
        expected = "none" if status in (400, 422) else None
        assert reasoning_effort_tools_retry_mode(exc) == expected
        assert classify_reasoning_param_error(exc) == ("value" if expected else None)
        assert not is_tool_schema_unsupported(exc)

    kwargs = {
        "model": "m",
        "tools": [{"type": "function"}],
        "reasoning_effort": "high",
        "extra_body": {"reasoning_effort": "low", "other": 1},
    }
    assert apply_reasoning_effort_tools_retry(kwargs, "none") == {
        "model": "m",
        "tools": [{"type": "function"}],
        "reasoning_effort": "none",
        "extra_body": {"other": 1},
    }
    assert kwargs["reasoning_effort"] == "high"
    assert kwargs["extra_body"]["reasoning_effort"] == "low"
    assert apply_reasoning_effort_tools_retry({"reasoning_effort": "none"}, "none") is None
    assert (
        apply_reasoning_effort_tools_retry({"extra_body": {"reasoning_effort": "none"}}, "none")
        is None
    )
    assert apply_reasoning_effort_tools_retry(
        {"extra_body": {"reasoning_effort": "high"}}, "none"
    ) == {"reasoning_effort": "none"}


def test_openai_compat_provider_retries_default_conflict_without_disabling_other_turns() -> None:
    import asyncio
    import json

    from openai import AsyncOpenAI

    from deeptutor.services.llm.capabilities import is_reasoning_params_disabled_at_runtime
    from deeptutor.services.llm.provider_core.openai_compat_provider import OpenAICompatProvider

    async def run():
        requests = []

        def respond(request: httpx.Request) -> httpx.Response:
            payload = json.loads(request.content)
            requests.append(payload)
            if payload.get("tools") and payload.get("reasoning_effort") != "none":
                return httpx.Response(
                    400,
                    json={
                        "error": {
                            "message": "On this model, function tools conflict with the default "
                            "'reasoning_effort' in Chat Completions. To disable reasoning in Chat, "
                            "set 'reasoning_effort' to 'none'.",
                        }
                    },
                )
            return httpx.Response(
                200,
                json={
                    "id": "chatcmpl-test",
                    "object": "chat.completion",
                    "created": 1,
                    "model": "default-conflict",
                    "choices": [
                        {
                            "index": 0,
                            "message": {"role": "assistant", "content": "OK"},
                            "finish_reason": "stop",
                        }
                    ],
                },
            )

        url = "https://default-conflict.example.invalid/v1"
        provider = OpenAICompatProvider(
            api_key="test-key",
            api_base=url,
            default_model="default-conflict",
            provider_name="custom",
            wire_api="chat_completions",
            configure_env=False,
        )
        await provider._client.close()
        async with AsyncOpenAI(
            api_key="test-key",
            base_url=url,
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(respond)),
            max_retries=0,
        ) as client:
            provider._client = client
            base = {"model": "default-conflict", "messages": [{"role": "user", "content": "hi"}]}
            tools = [
                {
                    "type": "function",
                    "function": {
                        "name": "search",
                        "parameters": {"type": "object", "properties": {}},
                    },
                }
            ]
            result = await provider._create_chat_completion_with_compat_retry(
                {**base, "tools": tools}
            )
            assert result.choices[0].message.content == "OK"
            assert requests[1] == {**requests[0], "reasoning_effort": "none"}
            assert requests[1]["tools"] == tools
            result = await provider._create_chat_completion_with_compat_retry(
                {**base, "reasoning_effort": "high"}
            )
            assert result.choices[0].message.content == "OK"
            assert requests[2]["reasoning_effort"] == "high"
            assert not is_reasoning_params_disabled_at_runtime("custom", "default-conflict", url)
            assert len(requests) == 3

    asyncio.run(run())
