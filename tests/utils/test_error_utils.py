"""format_exception_message must surface the API error details."""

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
