"""A per-minute limit needs a longer wait than a dropped connection."""

from types import SimpleNamespace

import pytest

from deeptutor.agents.loop import agent_loop


class _StatusError(Exception):
    def __init__(self, message: str, status_code: int) -> None:
        super().__init__(message)
        self.status_code = status_code


@pytest.mark.parametrize(
    "error",
    [
        _StatusError("Too Many Requests", 429),
        RuntimeError("Error code: 429 - slow down"),
        RuntimeError("{'code': 'rate_limit_exceeded', 'message': 'Token limit reached'}"),
    ],
)
def test_rate_limit_waits_for_the_window(error):
    assert [agent_loop._provider_retry_delay(error, n) for n in (0, 1)] == [12.0, 30.0]


@pytest.mark.parametrize(
    "error",
    [
        TimeoutError("Request timed out."),
        _StatusError("Bad gateway", 502),
        _StatusError("{'code': 'insufficient_quota'}", 429),
    ],
)
def test_other_failures_keep_the_short_delay(error):
    assert [agent_loop._provider_retry_delay(error, n) for n in (0, 1)] == [0.5, 1.5]


@pytest.mark.parametrize(("header", "expected"), [("7", 7.0), ("3600", 60.0)])
def test_retry_after_is_honoured_up_to_a_cap(header, expected):
    error = _StatusError("Too Many Requests", 429)
    error.response = SimpleNamespace(headers={"retry-after": header})
    assert agent_loop._provider_retry_delay(error, 0) == expected
