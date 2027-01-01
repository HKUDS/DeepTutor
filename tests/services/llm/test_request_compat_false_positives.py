"""Regression: compatibility classifiers must not strip unrelated parameters."""

from __future__ import annotations

from deeptutor.services.llm.request_compat import (
    is_image_input_unsupported,
    is_stream_options_unsupported,
)


def _http_error(message: str, status: int) -> Exception:
    exc = Exception(message)
    exc.status_code = status  # type: ignore[attr-defined]
    return exc


def test_stream_options_not_blamed_for_unknown_image_field() -> None:
    """FastAPI/Pydantic 422 ``extra_forbidden`` on ``image_url`` must not drop ``stream_options``."""
    exc = _http_error(
        '{"detail":[{"type":"extra_forbidden","loc":["body","messages",0,"content",1,"image_url"],'
        '"msg":"Extra inputs are not permitted"}]}',
        422,
    )
    assert not is_stream_options_unsupported(exc)


def test_stream_options_not_blamed_for_other_unknown_parameters() -> None:
    assert not is_stream_options_unsupported(ValueError("unknown parameter: temperature"))
    assert not is_stream_options_unsupported(ValueError("Unsupported parameter: response_format"))
    assert not is_stream_options_unsupported(
        ValueError("unexpected keyword argument 'tool_choice'")
    )
    # Real stream_options rejections keep matching.
    assert is_stream_options_unsupported(ValueError("unknown parameter: stream_options"))
    assert is_stream_options_unsupported(ValueError("Unsupported parameter: stream_options"))
    assert is_stream_options_unsupported(
        ValueError("Extra inputs are not permitted: stream_options")
    )


def test_image_input_not_blamed_for_503_model_name_overload() -> None:
    """A 503 naming a vision model is an outage, not an unsupported image."""
    exc = _http_error(
        "503 Service Unavailable: model llama-3.2-11b-vision-instruct is overloaded",
        503,
    )
    assert not is_image_input_unsupported(exc)


def test_image_input_not_blamed_for_unrelated_string_type_error() -> None:
    exc = _http_error("Invalid parameter: 'stop' must be a string or array of strings", 400)
    assert not is_image_input_unsupported(exc)


def test_image_input_still_recognizes_real_rejections() -> None:
    assert is_image_input_unsupported(ValueError("content must be a string"))
    assert is_image_input_unsupported(ValueError("image input is not supported"))
    assert is_image_input_unsupported(
        ValueError("Provider error: this model does not support image input")
    )
    assert is_image_input_unsupported(ValueError("this model does not support images"))
    assert is_image_input_unsupported(_http_error("unknown field 'image_url' in request body", 400))
