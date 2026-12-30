"""Contract checks for the internal PocketBase resource candidate transport."""

from unittest.mock import Mock

import pytest

from deeptutor.services.session.pocketbase_resource_candidates import read_resource_candidates

_ROUTE = "/api/deeptutor/ownership/v1/resource-candidates"


def test_candidates_request_uses_explicit_scope_and_returns_verified_rows():
    client = Mock()
    rows = [{"session_id": "thread", "metadata": "null"}]
    client.send.return_value = {"version": 1, "history_coverage": "verified_only", "rows": rows}

    assert read_resource_candidates(client, user_id="account", workspace_id="") == rows
    client.send.assert_called_once_with(
        _ROUTE,
        {"method": "POST", "body": {"user_id": "account", "workspace_id": ""}},
    )

    client.reset_mock()
    assert (
        read_resource_candidates(client, user_id="account", workspace_id="scope", session_id="id")
        == rows
    )
    client.send.assert_called_once_with(
        _ROUTE,
        {
            "method": "POST",
            "body": {"user_id": "account", "workspace_id": "scope", "session_id": "id"},
        },
    )


@pytest.mark.parametrize(
    "reply",
    [
        None,
        [],
        {"version": 0, "history_coverage": "verified_only", "rows": []},
        {"version": True, "history_coverage": "verified_only", "rows": []},
        {"version": 1, "history_coverage": "complete", "rows": []},
        {"version": 1, "history_coverage": "verified_only"},
        {"version": 1, "history_coverage": "verified_only", "rows": [None]},
    ],
)
def test_malformed_or_unverified_response_is_a_failure(reply):
    client = Mock()
    client.send.return_value = reply
    with pytest.raises(RuntimeError, match="resource candidates"):
        read_resource_candidates(client, user_id="account", workspace_id="scope")


def test_transport_error_is_not_returned_as_an_empty_catalog():
    client = Mock()
    error = TimeoutError("transport")
    client.send.side_effect = error
    with pytest.raises(TimeoutError) as exc:
        read_resource_candidates(client, user_id="account", workspace_id="scope")
    assert exc.value is error
