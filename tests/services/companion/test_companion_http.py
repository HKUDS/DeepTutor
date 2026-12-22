"""Tests for the companion HTTP service logic (A5): error mapping and
first-visit greeting with stable-id dedupe."""

from __future__ import annotations

import asyncio
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest

from deeptutor.services.companion.companion_http import (
    GreetingResult,
    companion_detail,
    companion_status,
    confirm_persona,
    ensure_greeting,
)
from deeptutor.services.companion.identities import CompanionError
from deeptutor.services.companion.personas import UnknownPersonaError

_H = "deeptutor.services.companion.companion_http"
COMPANION_ID = "comp-u1"
OWNER_ID = "u-1"


# ── helpers ─────────────────────────────────────────────────────────────


def _owner() -> SimpleNamespace:
    return SimpleNamespace(id=OWNER_ID, is_admin=False, username="alice")


def _fake_manager(runner) -> object:
    class Mgr:
        def __init__(self, runner=runner):
            self.started = []
            self._runner = runner

        async def start_partner(self, pid, config=None):
            self.started.append(pid)

        def get_partner(self, pid):
            return type("Inst", (), {"runner": self._runner})()

    return Mgr()


class _FakeRunner:
    def __init__(self, reply: str, events: list | None = None):
        self.reply = reply
        self._events = list(events or [])
        self.calls = 0
        self.msg = None
        self.options = None

    async def process_message(self, msg, *, on_event=None, options=None, **_kw):
        self.calls += 1
        self.msg = msg
        self.options = options
        if on_event is not None:
            for event in self._events:
                await on_event(event)
        return self.reply


def _patch_env(
    monkeypatch,
    tmp_path: Path,
    runner: _FakeRunner,
    brief: str = "GREETING-BRIEF",
    store_raise: Exception | None = None,
):
    """Patch every name `companion_http` looks up so the greeting test is a
    pure unit test. Returns (appended, owner, partner_dir)."""
    partner_dir = tmp_path / "p"
    partner_dir.mkdir(parents=True, exist_ok=True)
    appended = []
    owner = _owner()

    monkeypatch.setattr(f"{_H}.get_partner_dir", lambda pid: partner_dir)
    monkeypatch.setattr(f"{_H}.get_partner_manager", lambda: _fake_manager(runner))
    monkeypatch.setattr(f"{_H}.actor_for_account", lambda uid: owner)
    monkeypatch.setattr(f"{_H}.greeting_brief", lambda: brief)

    def _store(_pid, _actor):
        class S:
            def _read_records(self, session_key, *, strict_io=False):
                assert strict_io
                return [{"metadata": row["meta"]} for row in appended]

            def append(
                self,
                session_key,
                role,
                content,
                *,
                channel="",
                sender_id="",
                chat_id="",
                scope="",
                metadata=None,
                attachments=None,
                events=None,
            ) -> None:
                if store_raise is not None:
                    raise store_raise
                appended.append(
                    dict(
                        sk=session_key,
                        role=role,
                        content=content,
                        ch=channel,
                        sender=sender_id,
                        chat=chat_id,
                        meta=metadata,
                    )
                )

        return S()

    monkeypatch.setattr(f"{_H}.session_store_for", _store)
    return appended, owner, partner_dir


def _run(coro) -> object:
    return asyncio.run(coro)


# ── error mapping ───────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "code,status",
    [
        ("actor_missing", 400),
        ("actor_invalid", 400),
        ("actor_empty", 400),
        ("actor_mismatch", 403),
        ("cross_account", 403),
        ("account_unavailable", 404),
        ("companion_not_found", 404),
        ("slot_not_companion", 409),
        ("create_lock_timeout", 503),
        ("workspace_unresolvable", 500),
        ("unspecified", 500),
        ("made_up", 500),
    ],
)
def test_error_status_per_code(code: str, status: int) -> None:
    assert companion_status(CompanionError("x", error_code=code)) == status


def test_error_status_unknown_and_generic() -> None:
    assert companion_status(UnknownPersonaError("nope")) == 422
    assert companion_status(RuntimeError("boom")) == 500
    assert companion_status(None) == 500
    assert companion_status(object()) == 500


def test_detail_is_user_safe_and_no_stack_leak() -> None:
    assert (
        companion_detail(CompanionError("secret", error_code="actor_mismatch"))
        == "You can only access your own companion."
    )
    assert "secret" not in companion_detail(CompanionError("secret", error_code="unspecified"))
    assert companion_detail(RuntimeError("stacky")) == "Something went wrong. Please try again."
    assert companion_detail(None) == "Something went wrong. Please try again."


# ── first-visit greeting ────────────────────────────────────────────────


def test_greeting_first_call_writes_message_and_flag(monkeypatch, tmp_path) -> None:
    runner = _FakeRunner(reply="Hey! I'm here to study with you.")
    appended, _owner, partner_dir = _patch_env(monkeypatch, tmp_path, runner)

    result = _run(ensure_greeting(COMPANION_ID, OWNER_ID))

    assert result.sent is True
    assert result.status == "sent"
    assert result.companion_id == COMPANION_ID
    # exactly one assistant turn written, to companion:main
    assert len(appended) == 1
    msg = appended[0]
    assert msg["role"] == "assistant"
    assert msg["sk"] == "companion:main"
    assert msg["ch"] == "web"
    assert msg["chat"] == "companion"
    assert msg["sender"] == COMPANION_ID
    assert msg["meta"]["greeting"] is True
    assert msg["meta"]["greeting_id"] == f"cmp-greet-v1-{COMPANION_ID}"
    # the flag file now carries the completed id
    flag = partner_dir / "companion_greeting.flag"
    assert flag.exists()
    assert flag.read_text(encoding="utf-8").strip() == f"cmp-greet-v1-{COMPANION_ID}"
    # the turn ran exactly once
    assert runner.calls == 1
    # model input is the greeting brief, run unpersisted, no commands
    assert runner.msg.session_key_override == "companion:main"
    assert runner.msg.content == "GREETING-BRIEF"
    assert runner.msg.channel == "web"
    assert runner.options.persist is False
    assert runner.options.allow_commands is False


def test_greeting_idempotent_refresh_and_retry(monkeypatch, tmp_path) -> None:
    runner = _FakeRunner(reply="Hey there!")
    appended, _owner, partner_dir = _patch_env(monkeypatch, tmp_path, runner)

    first = _run(ensure_greeting(COMPANION_ID, OWNER_ID))
    second = _run(ensure_greeting(COMPANION_ID, OWNER_ID))
    third = _run(ensure_greeting(COMPANION_ID, OWNER_ID))

    assert first.sent is True and first.status == "sent"
    assert second.sent is False and second.status == "already_sent"
    assert third.sent is False and third.status == "already_sent"
    # rapid-click / refresh / retry: one greeting message, one LLM call
    assert len(appended) == 1
    assert runner.calls == 1


def test_greeting_existing_flag_fast_path_no_llm(monkeypatch, tmp_path) -> None:
    """A pre-existing flag (e.g. a previous run marked it done) is the fast
    path: no LLM call, no new message."""
    runner = _FakeRunner(reply="should never run")
    appended, _owner, partner_dir = _patch_env(monkeypatch, tmp_path, runner)
    (partner_dir / "companion_greeting.flag").write_text(
        f"cmp-greet-v1-{COMPANION_ID}", encoding="utf-8"
    )
    result = _run(ensure_greeting(COMPANION_ID, OWNER_ID))
    assert result.sent is False and result.status == "already_sent"
    assert len(appended) == 0
    assert runner.calls == 0


def test_greeting_model_failure_clears_flag_and_is_retryable(monkeypatch, tmp_path) -> None:
    # First attempt: model fails.  `ensure_greeting` must raise and the flag
    # must be cleared (no "claiming" leftover), so a later request can retry.
    bad = _FakeRunner(reply="Sorry, the turn failed: model exploded")
    appended, _owner, partner_dir = _patch_env(monkeypatch, tmp_path, bad)
    with pytest.raises(Exception):
        _run(ensure_greeting(COMPANION_ID, OWNER_ID))
    assert len(appended) == 0
    assert not (partner_dir / "companion_greeting.flag").exists()

    # Retry succeeds now (fresh runner) and the claim was released.
    good = _FakeRunner(reply="Hello again, back up!")
    appended.clear()
    # Re-point the manager at a fresh runner without re-doing the rest of
    # the patches.
    monkeypatch.setattr(
        f"{_H}.get_partner_manager",
        lambda: _fake_manager(good),
    )
    retry = _run(ensure_greeting(COMPANION_ID, OWNER_ID))
    assert retry.sent is True and retry.status == "sent"
    assert len(appended) == 1
    assert good.calls == 1
    assert bad.calls == 1  # the failed one still ran its turn once


def test_greeting_empty_reply_is_no_reply(monkeypatch, tmp_path) -> None:
    runner = _FakeRunner(reply="")
    appended, _owner, partner_dir = _patch_env(monkeypatch, tmp_path, runner)
    result = _run(ensure_greeting(COMPANION_ID, OWNER_ID))
    assert result.sent is False and result.status == "no_reply"
    assert len(appended) == 0
    assert not (partner_dir / "companion_greeting.flag").exists()
    # a retry can still write it
    appended.clear()
    monkeypatch.setattr(
        f"{_H}.get_partner_manager", lambda: _fake_manager(_FakeRunner(reply="Here I am!"))
    )
    retry = _run(ensure_greeting(COMPANION_ID, OWNER_ID))
    assert retry.sent is True and len(appended) == 1


def test_greeting_store_write_failure_clears_flag(monkeypatch, tmp_path) -> None:
    runner = _FakeRunner(reply="I am a greeting")
    appended, _owner, partner_dir = _patch_env(
        monkeypatch, tmp_path, runner, store_raise=RuntimeError("disk full")
    )
    with pytest.raises(RuntimeError):
        _run(ensure_greeting(COMPANION_ID, OWNER_ID))
    assert not (partner_dir / "companion_greeting.flag").exists()


# ── persona confirm ────────────────────────────────────────────────────


def test_confirm_persona_confirms_and_greets_once(monkeypatch, tmp_path) -> None:
    owner = _owner()
    greeted = {"n": 0}

    def fake_set(actor, pid, *, strict=False):
        return SimpleNamespace(partner_id=COMPANION_ID)

    async def fake_ensure(cid, oid, on_event=None):
        greeted["n"] += 1
        return GreetingResult(
            cid, greeted["n"] == 1, "sent" if greeted["n"] == 1 else "already_sent"
        )

    monkeypatch.setattr(f"{_H}.set_persona", fake_set)
    monkeypatch.setattr(f"{_H}.ensure_greeting", fake_ensure)

    identity, greet = _run(confirm_persona(owner, "classmate"))
    assert identity.partner_id == COMPANION_ID
    assert greet.sent is True and greet.status == "sent"
    # re-confirm (even a different persona): the flag keeps the greeting
    # to a single write
    _identity2, greet2 = _run(confirm_persona(owner, "senior"))
    assert greet2.sent is False and greet2.status == "already_sent"
    assert greeted["n"] == 2


def test_confirm_persona_invalid_persona_422_and_no_greeting(monkeypatch, tmp_path) -> None:
    owner = _owner()
    greeted = {"n": 0}

    def fake_set(actor, pid, *, strict=False):
        raise UnknownPersonaError(f"bad persona {pid!r}")

    async def fake_ensure(cid, oid, on_event=None):
        greeted["n"] += 1
        return GreetingResult(cid, False, "already_sent")

    monkeypatch.setattr(f"{_H}.set_persona", fake_set)
    monkeypatch.setattr(f"{_H}.ensure_greeting", fake_ensure)

    with pytest.raises(UnknownPersonaError):
        _run(confirm_persona(owner, "no-such-persona"))
    # an invalid persona never reaches the greeting
    assert greeted["n"] == 0


def test_cancelled_greeting_releases_lock_and_retry_succeeds(monkeypatch, tmp_path):
    runner = _FakeRunner(reply="Recovered greeting")
    appended, _, _ = _patch_env(monkeypatch, tmp_path, runner)
    original = runner.process_message

    async def scenario():
        started = asyncio.Event()

        async def blocked(*args, **kwargs):
            started.set()
            await asyncio.Event().wait()

        monkeypatch.setattr(runner, "process_message", blocked)
        task = asyncio.create_task(ensure_greeting(COMPANION_ID, OWNER_ID))
        await started.wait()
        concurrent = await ensure_greeting(COMPANION_ID, OWNER_ID)
        assert concurrent.status == "claim_conflict"
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        monkeypatch.setattr(runner, "process_message", original)
        assert (await ensure_greeting(COMPANION_ID, OWNER_ID)).sent

    _run(scenario())
    assert len(appended) == 1


def test_abandoned_legacy_claim_recovers_after_restart(monkeypatch, tmp_path):
    runner = _FakeRunner(reply="Recovered greeting")
    appended, _, partner_dir = _patch_env(monkeypatch, tmp_path, runner)
    (partner_dir / "companion_greeting.flag").write_text("claiming", encoding="utf-8")
    assert _run(ensure_greeting(COMPANION_ID, OWNER_ID)).sent
    assert len(appended) == 1


def test_retry_after_completion_marker_failure_uses_durable_history(monkeypatch, tmp_path):
    runner = _FakeRunner(reply="Only greeting")
    appended, _, partner_dir = _patch_env(monkeypatch, tmp_path, runner)
    flag = partner_dir / "companion_greeting.flag"
    original = Path.write_text

    def fail_marker(path, *args, **kwargs):
        if path == flag:
            raise OSError("marker write interrupted")
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "write_text", fail_marker)
    with pytest.raises(OSError, match="marker write interrupted"):
        _run(ensure_greeting(COMPANION_ID, OWNER_ID))
    monkeypatch.setattr(Path, "write_text", original)
    assert _run(ensure_greeting(COMPANION_ID, OWNER_ID)).status == "already_sent"
    assert len(appended) == 1
    assert runner.calls == 1


def test_process_exit_releases_greeting_lock(monkeypatch, tmp_path):
    runner = _FakeRunner(reply="Recovered greeting")
    appended, _, partner_dir = _patch_env(monkeypatch, tmp_path, runner)
    child = subprocess.Popen(
        [
            sys.executable,
            "-u",
            "-c",
            "import sys; from pathlib import Path; "
            "from deeptutor.services.partners.manager import _acquire_web_turn_lock; "
            "lock = _acquire_web_turn_lock(Path(sys.argv[1])); "
            "print('locked', flush=True); sys.stdin.read()",
            str(partner_dir / "companion_greeting.lock"),
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        assert child.stdout.readline().strip() == "locked"
        assert _run(ensure_greeting(COMPANION_ID, OWNER_ID)).status == "claim_conflict"
    finally:
        child.kill()
        child.communicate(timeout=10)
    assert _run(ensure_greeting(COMPANION_ID, OWNER_ID)).sent
    assert len(appended) == 1


def test_history_read_failure_does_not_generate_another_greeting(monkeypatch, tmp_path):
    runner = _FakeRunner(reply="Duplicate greeting")
    appended, _, _ = _patch_env(monkeypatch, tmp_path, runner)

    class UnreadableStore:
        def _read_records(self, session_key, *, strict_io=False):
            assert strict_io
            raise OSError("history unavailable")

    monkeypatch.setattr(f"{_H}.session_store_for", lambda *_: UnreadableStore())
    with pytest.raises(OSError, match="history unavailable"):
        _run(ensure_greeting(COMPANION_ID, OWNER_ID))
    assert runner.calls == 0
    assert appended == []
