"""format_exception_message must surface the API error details."""

import pytest

from deeptutor.utils.error_utils import format_exception_message


def test_json_error_body_is_formatted() -> None:
    exc = RuntimeError(
        'Request failed: {"error": {"message": "Bad key", "type": "auth", "code": 401}}'
    )
    assert format_exception_message(exc) == "Message: Bad key | Type: auth | Code: 401"


def test_python_sdk_dict_repr_error_body_is_formatted() -> None:
    # openai-style SDK errors render the body as a Python dict repr.
    exc = RuntimeError(
        "Error code: 429 - {'error': {'message': \"You can't send more requests\", "
        "'type': 'rate_limit', 'code': 'rate_limit_exceeded'}}"
    )
    assert format_exception_message(exc) == (
        "Message: You can't send more requests | Type: rate_limit | Code: rate_limit_exceeded"
    )


def test_braces_in_prose_before_the_body_are_skipped() -> None:
    exc = RuntimeError('Model {gpt} failed: {"error": {"message": "Overloaded"}}')
    assert format_exception_message(exc) == "Message: Overloaded"


def test_message_without_error_body_is_returned_unchanged() -> None:
    exc = RuntimeError("plain failure {not json}")
    assert format_exception_message(exc) == "plain failure {not json}"


class _SDKError(Exception):
    def __init__(self, message: str, body: object) -> None:
        super().__init__(message)
        self.body = body


def test_structured_inner_error_body_is_preferred() -> None:
    # openai keeps only the inner error object on exc.body.
    exc = _SDKError(
        "Error code: 401 - unreadable",
        {"message": "Bad key", "type": "auth", "code": "invalid_api_key"},
    )
    assert format_exception_message(exc) == (
        "Message: Bad key | Type: auth | Code: invalid_api_key"
    )


def test_structured_full_error_body_is_preferred() -> None:
    # anthropic keeps the whole response body on exc.body.
    exc = _SDKError(
        "Error code: 529",
        {"type": "error", "error": {"type": "overloaded_error", "message": "Overloaded"}},
    )
    assert format_exception_message(exc) == "Message: Overloaded | Type: overloaded_error"


def test_non_mapping_body_falls_back_to_the_message() -> None:
    exc = _SDKError('failed: {"error": {"message": "Overloaded"}}', "raw text")
    assert format_exception_message(exc) == "Message: Overloaded"


def test_apostrophe_in_prose_does_not_hide_the_body() -> None:
    exc = RuntimeError("Can't reach model: {'error': {'message': 'Timeout'}}")
    assert format_exception_message(exc) == "Message: Timeout"


def test_large_malformed_message_is_returned_unchanged() -> None:
    # Retrying a tail scan from every opening brace made this quadratic.
    message = "{" * 200_000
    assert format_exception_message(RuntimeError(message)) == message


def test_many_prose_blocks_are_scanned_once() -> None:
    message = "{x} " * 20_000
    assert format_exception_message(RuntimeError(message)) == message


@pytest.mark.parametrize(
    "body",
    [
        '{"error": ' + "[" * 30_000 + "]" * 30_000 + "}",
        '{"error": {"code": ' + "9" * 5_000 + "}}",
        "{{'error': 'unhashable set item'}}",
    ],
    ids=["deep-nesting", "huge-integer", "unhashable-item"],
)
def test_decoder_failure_returns_the_original_message(body: str) -> None:
    message = f"provider failed: {body}"
    assert format_exception_message(RuntimeError(message)) == message
