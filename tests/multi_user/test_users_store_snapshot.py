"""Request-time account lookups must not re-read an unchanged account store."""

from __future__ import annotations

import json
import os

import pytest

from deeptutor.multi_user import identity
from deeptutor.services import auth as auth_service

HASH = "$2b$12$placeholderplaceholderplaceholderplaceholderplacehold"


def _record(user_id: str, role: str = "user") -> dict:
    return {
        "id": user_id,
        "hash": HASH,
        "role": role,
        "created_at": "2026-01-01T00:00:00+00:00",
        "disabled": False,
        "avatar": "",
        "preset": "standard",
        "must_change_password": False,
    }


def _write_store(users: dict[str, dict]) -> None:
    """Replace the store the way another worker or an operator would."""
    store = identity.USERS_FILE
    store.parent.mkdir(parents=True, exist_ok=True)
    replacement = store.with_suffix(".new")
    replacement.write_text(json.dumps(users), encoding="utf-8")
    os.replace(replacement, store)


@pytest.fixture
def accounts(mu_isolated_root, monkeypatch) -> dict[str, dict]:
    # Treat a store as settled at once, so tests need not wait for its age.
    monkeypatch.setattr(identity, "_SNAPSHOT_SETTLE_NS", 0, raising=False)
    monkeypatch.setattr(auth_service, "AUTH_ENABLED", True)
    monkeypatch.setattr(auth_service, "POCKETBASE_ENABLED", False)
    monkeypatch.setattr(auth_service, "AUTH_SECRET", "test-secret")
    users = {"root": _record("u_root", "admin")}
    users.update({f"user{index}": _record(f"u_{index}") for index in range(20)})
    _write_store(users)
    return users


@pytest.fixture
def parsed(monkeypatch) -> list[str]:
    """Record every account normalised from disk."""
    seen: list[str] = []
    original = identity._canonical_record

    def counted(username, value, **kwargs):
        seen.append(username)
        return original(username, value, **kwargs)

    monkeypatch.setattr(identity, "_canonical_record", counted)
    return seen


def test_repeated_request_lookups_parse_the_store_once(accounts, parsed) -> None:
    token = auth_service.create_token("user7", user_id="u_7")
    for _ in range(5):
        payload = auth_service.decode_token(token)
        assert payload is not None and payload.user_id == "u_7"
        assert auth_service.get_user_info("user7")["id"] == "u_7"
        assert identity.get_user_by_id("u_7")[0] == "user7"

    assert len(parsed) == len(accounts)


def test_external_disable_is_seen_by_the_next_request(accounts) -> None:
    token = auth_service.create_token("user7", user_id="u_7")
    assert auth_service.decode_token(token) is not None

    accounts["user7"]["disabled"] = True
    _write_store(accounts)

    assert auth_service.decode_token(token) is None


def test_external_edit_of_the_same_size_is_seen(accounts) -> None:
    assert identity.get_user("user7")["id"] == "u_7"
    size = identity.USERS_FILE.stat().st_size

    accounts["user7"]["id"] = "u_X"
    _write_store(accounts)

    assert identity.USERS_FILE.stat().st_size == size
    assert identity.get_user("user7")["id"] == "u_X"


def test_own_writes_and_deletion_are_seen_at_once(accounts) -> None:
    token = auth_service.create_token("user7", user_id="u_7")
    assert auth_service.decode_token(token).role == "user"

    assert identity.set_role("user7", "admin")
    assert auth_service.decode_token(token).role == "admin"

    assert identity.delete_user("user7")
    assert auth_service.decode_token(token) is None


def test_a_recently_changed_store_is_not_remembered(accounts, parsed, monkeypatch) -> None:
    monkeypatch.setattr(identity, "_SNAPSHOT_SETTLE_NS", 3_600_000_000_000)

    identity.get_user("user7")
    identity.get_user("user7")

    assert len(parsed) == 2 * len(accounts)


def test_callers_cannot_change_the_shared_accounts(accounts) -> None:
    permission = {"create": True, "default": "none", "books": {"b1": "read"}}
    accounts["user7"]["book_permission"] = identity.canonical_book_permission(permission)
    _write_store(accounts)
    expected = identity.load_users()

    single = identity.load_user("user7")
    single["role"] = "admin"
    single["book_permission"].clear()
    _, by_id = identity.get_user_by_id("u_7")
    by_id["book_permission"].clear()
    everyone = identity.load_users()
    everyone["user7"]["book_permission"].clear()
    everyone.pop("root")

    assert expected["user7"]["book_permission"]
    assert identity.load_users() == expected


def test_a_failed_write_does_not_leak_into_later_reads(accounts, monkeypatch) -> None:
    assert identity.get_user("user7")["role"] == "user"

    def refuse(*_args, **_kwargs):
        raise OSError("read-only file system")

    monkeypatch.setattr(identity, "atomic_write_text", refuse)
    with pytest.raises(identity.AccessError):
        identity.set_role("user7", "admin")

    assert identity.get_user("user7")["role"] == "user"


def test_a_store_that_becomes_unreadable_stops_serving_accounts(accounts) -> None:
    token = auth_service.create_token("user7", user_id="u_7")
    assert auth_service.decode_token(token) is not None

    identity.USERS_FILE.write_text("{broken", encoding="utf-8")

    assert auth_service.decode_token(token) is None


def test_single_lookup_matches_the_bootstrap_admin_precedence(accounts) -> None:
    for username in ("boss", "root", "user7", "nobody"):
        # A configured bootstrap name resolves the same way through both reads.
        for env in (("boss", HASH), ("root", HASH), ("boss", ""), ("", "")):
            assert identity.load_user(username, *env) == identity.load_users(*env).get(username)
