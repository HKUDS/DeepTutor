"""Connecting a GitHub account: device flow, renewal and the file it lives in.

https://docs.github.com/en/apps/creating-github-apps/authenticating-with-a-github-app/generating-a-user-access-token-for-a-github-app
https://docs.github.com/en/apps/creating-github-apps/authenticating-with-a-github-app/refreshing-user-access-tokens
"""

from __future__ import annotations

import stat
import sys

import httpx
import pytest

from deeptutor.services.feedback import get_feedback_account
from deeptutor.services.feedback.account import FeedbackAccount, FeedbackError

DEVICE = "/login/device/code"
TOKEN = "/login/oauth/access_token"
USER = "/user"
PROMPT = {
    "device_code": "device-1",
    "user_code": "ABCD-1234",
    "verification_uri": "https://github.com/login/device",
    "expires_in": 900,
    "interval": 5,
}
GRANT = {
    "access_token": "ghu_first",
    "expires_in": 28800,
    "refresh_token": "ghr_first",
    "refresh_token_expires_in": 15897600,
}


async def _connected(owner: FeedbackAccount, github, clock) -> None:
    github.answer(DEVICE, PROMPT)
    github.answer(TOKEN, GRANT)
    github.answer(USER, {"login": "octocat"})
    await owner.connect()
    clock.now += 5
    assert (await owner.poll()).state == "connected"


@pytest.mark.asyncio
async def test_connecting_shows_a_code_and_ends_with_the_name(owner, github, clock) -> None:
    github.answer(DEVICE, PROMPT)
    github.answer(TOKEN, {"error": "authorization_pending"}, GRANT)
    github.answer(USER, {"login": "octocat"})

    shown = await owner.connect()
    assert (shown.state, shown.user_code) == ("waiting", "ABCD-1234")
    # Asking again, from another tab or after a restart, spends no second code.
    assert await owner.connect() == shown

    assert await owner.poll() == shown
    assert github.sent(TOKEN) == []  # GitHub's interval has not passed yet.
    clock.now += 5
    assert (await owner.poll()).state == "waiting"
    clock.now += 5
    done = await owner.poll()
    assert (done.state, done.login) == ("connected", "octocat")
    assert "ghu_first" not in done.model_dump_json()

    assert github.sent(DEVICE) == [{"client_id": "Iv1.test"}]
    # A public client has no secret to send.
    assert github.sent(TOKEN)[-1] == {
        "client_id": "Iv1.test",
        "device_code": "device-1",
        "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
    }


@pytest.mark.asyncio
async def test_polling_slows_down_when_github_asks(owner, github, clock) -> None:
    github.answer(DEVICE, PROMPT)
    github.answer(TOKEN, {"error": "slow_down"}, {"error": "authorization_pending"})
    await owner.connect()
    clock.now += 5
    assert (await owner.poll()).interval == 10
    clock.now += 9
    await owner.poll()
    assert len(github.sent(TOKEN)) == 1
    clock.now += 1
    await owner.poll()
    assert len(github.sent(TOKEN)) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "error,problem", [("access_denied", "denied"), ("expired_token", "expired")]
)
async def test_a_refused_or_expired_code_can_be_started_again(
    owner, github, clock, error, problem
) -> None:
    github.answer(DEVICE, PROMPT, {**PROMPT, "user_code": "WXYZ-9876"})
    github.answer(TOKEN, {"error": error})
    await owner.connect()
    clock.now += 5
    ended = await owner.poll()
    assert (ended.state, ended.problem) == ("disconnected", problem)
    assert (await owner.connect()).user_code == "WXYZ-9876"


@pytest.mark.asyncio
async def test_a_code_nobody_entered_expires(owner, github, clock) -> None:
    github.answer(DEVICE, PROMPT)
    await owner.connect()
    clock.now += 901
    ended = await owner.poll()
    assert (ended.state, ended.problem) == ("disconnected", "expired")
    assert github.sent(TOKEN) == []


@pytest.mark.asyncio
async def test_the_connection_survives_a_failed_name_lookup(owner, github, clock) -> None:
    github.answer(DEVICE, PROMPT)
    github.answer(TOKEN, GRANT)
    github.answer(USER, httpx.ReadTimeout("slow"))
    await owner.connect()
    clock.now += 5
    done = await owner.poll()
    assert (done.state, done.login) == ("connected", "")
    assert await owner.access_token() == "ghu_first"

    github.answer(USER, httpx.ReadTimeout("slow"), {"login": "octocat"})
    assert (await owner.named_status()).login == ""
    assert (await owner.named_status()).login == "octocat"
    assert owner.status().login == "octocat"


@pytest.mark.asyncio
async def test_disconnecting_while_waiting_wins_over_a_late_approval(owner, github, clock) -> None:
    github.answer(DEVICE, PROMPT)
    github.answer(TOKEN, GRANT)
    github.answer(USER, {"login": "octocat"})
    await owner.connect()
    clock.now += 5
    github.before = lambda path: owner.disconnect() if path == USER else None
    assert (await owner.poll()).state == "disconnected"
    assert owner.status().state == "disconnected"


@pytest.mark.asyncio
async def test_an_old_token_is_renewed_without_asking(owner, github, clock) -> None:
    await _connected(owner, github, clock)
    assert await owner.access_token() == "ghu_first"
    clock.now += 28800
    github.answer(TOKEN, {**GRANT, "access_token": "ghu_second", "refresh_token": "ghr_second"})
    # A new instance: the connection lives in the file, not in the process.
    again = FeedbackAccount(owner._owner_root)
    assert await again.access_token() == "ghu_second"
    assert github.sent(TOKEN)[-1] == {
        "client_id": "Iv1.test",
        "grant_type": "refresh_token",
        "refresh_token": "ghr_first",
    }
    assert owner.status().login == "octocat"
    assert await owner.access_token() == "ghu_second"


@pytest.mark.asyncio
async def test_a_token_without_an_expiry_is_used_as_it_is(owner, github, clock) -> None:
    github.answer(DEVICE, PROMPT)
    github.answer(TOKEN, {"access_token": "ghu_forever"})
    github.answer(USER, {"login": "octocat"})
    await owner.connect()
    clock.now += 5
    await owner.poll()
    clock.now += 10**9
    assert await owner.access_token() == "ghu_forever"


@pytest.mark.asyncio
async def test_a_spent_refresh_token_asks_to_connect_again(owner, github, clock) -> None:
    await _connected(owner, github, clock)
    clock.now += 28800
    github.answer(TOKEN, {"error": "bad_refresh_token"})
    with pytest.raises(FeedbackError) as refused:
        await owner.access_token()
    assert refused.value.code == "github_reconnect"
    assert owner.status().state == "disconnected"


@pytest.mark.asyncio
async def test_losing_a_renewal_race_uses_the_winner(owner, github, clock) -> None:
    await _connected(owner, github, clock)
    clock.now += 28800
    stored = owner._read()

    def other_request_renews(path: str) -> None:
        renewed = {"access": "ghu_winner", "access_expires_at": clock.now + 28800}
        assert owner._replace(stored, stored.model_copy(update=renewed))

    github.before = other_request_renews
    github.answer(TOKEN, {"error": "bad_refresh_token"})
    assert await owner.access_token() == "ghu_winner"


@pytest.mark.asyncio
async def test_an_unreachable_github_keeps_the_connection(owner, github, clock) -> None:
    await _connected(owner, github, clock)
    clock.now += 28800
    github.answer(TOKEN, *[httpx.ConnectError("offline")] * 3)
    with pytest.raises(FeedbackError) as offline:
        await owner.access_token()
    assert offline.value.code == "github_unreachable"
    assert owner.status().state == "connected"


@pytest.mark.asyncio
async def test_without_an_app_there_is_nothing_to_connect(
    tmp_path, github, monkeypatch: pytest.MonkeyPatch
) -> None:
    from deeptutor.services.feedback import account

    monkeypatch.delenv("DEEPTUTOR_FEEDBACK_GITHUB_CLIENT_ID")
    monkeypatch.setattr(account, "GITHUB_APP_CLIENT_ID", "")
    owner = FeedbackAccount(tmp_path / "alice")
    assert owner.status().available is False
    assert owner.disconnect().available is False
    with pytest.raises(FeedbackError):
        await owner.connect()
    assert github.calls == []


@pytest.mark.asyncio
async def test_a_damaged_file_means_connecting_again(owner, github, clock) -> None:
    await _connected(owner, github, clock)
    owner._path.write_text("{not json", encoding="utf-8")
    assert owner.status().state == "disconnected"
    github.answer(DEVICE, PROMPT)
    assert (await owner.connect()).state == "waiting"


@pytest.mark.asyncio
@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permissions")
async def test_only_the_owner_can_read_the_file(owner, github, clock) -> None:
    await _connected(owner, github, clock)
    assert stat.S_IMODE(owner._path.stat().st_mode) == 0o600
    assert stat.S_IMODE(owner._path.parent.stat().st_mode) == 0o700
    owner.disconnect()
    assert not owner._path.exists()


def test_each_account_has_its_own_connection(tmp_path, monkeypatch) -> None:
    from deeptutor.services import github_copilot_storage

    roots = []
    for name in ("alice", "bob"):
        monkeypatch.setattr(
            github_copilot_storage, "get_copilot_owner_scope", lambda name=name: (tmp_path, name)
        )
        roots.append(get_feedback_account()._path)
    assert roots[0] != roots[1]
    # Under the data directory, which upgrades and container restarts keep.
    assert all(path.is_relative_to(tmp_path / "data" / "system") for path in roots)
