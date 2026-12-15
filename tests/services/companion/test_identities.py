"""Companion identity and persona persistence.

Covers:

* first fetch auto-creates, no IM binding needed;
* concurrent first-visit converges to exactly one companion;
* identity and persona survive restart;
* cross-account / non-companion slot occupancy is refused, not overridden;
* persona switch leaves the companion id and history untouched;
* telemetry: ``companion.created`` / ``companion.persona.selected``
  (JSONL at ``telemetry/companion_events.jsonl``).

Existing partner behavior is covered by the partners suite.

All paths are isolated to ``tmp_path`` by the ``partners_root`` fixture below.
Everything the identity layer touches resolves through ``deeptutor.multi_user``
— the admin workspace root (partners data), per-user scopes, and the
``identity`` auth store — so those modules are patched. The test runs inside
an admin user context; tests that need a *regular* account get one from
``make_user`` and wrap their calls in ``paths.user_context(actor)`` (workspace
bindings must be resolved against that account, not the test admin).

Seeding a real admin first matters: the first account written to a fresh
identity store is force-promoted to admin (``identity.save_user``), so
``make_user``'s first account would otherwise become the admin and the
companion would bind to admin-scoped data, which it must never do.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
from typing import Any, Callable

import pytest
import yaml

from deeptutor.multi_user import identity, paths
from deeptutor.multi_user.models import CurrentUser
from deeptutor.partners.config.paths import get_partner_dir
from deeptutor.services.companion.identities import (
    CompanionError,
    get_companion,
    get_or_create_companion,
    set_persona,
)
from deeptutor.services.companion.personas import (
    COMPANION_PERSONAS,
    DEFAULT_PERSONA_ID,
    UnknownPersonaError,
    render_soul,
)
from deeptutor.services.partners.interaction import actor_for_account
from deeptutor.services.partners.manager import PartnerConfig, get_partner_manager
from deeptutor.services.partners.workspace import read_soul
from deeptutor.services.workspace import get_content_workspace_service


@pytest.fixture
def partners_root(tmp_path, monkeypatch) -> Path:
    """Anchor the admin workspace and multi-user roots to ``tmp_path``.

    The partners data tree resolves to the *admin* workspace root, not through
    the current-user path service; the auth store and user data resolve through
    ``identity``'s constants. Patch both front doors and drop the cached path
    services, then yield inside the admin context so partner work always hits
    the isolated tree.
    """
    project_root = tmp_path
    admin_root = (project_root / "data").resolve()

    monkeypatch.setattr(paths, "PROJECT_ROOT", project_root)
    monkeypatch.setattr(paths, "ADMIN_WORKSPACE_ROOT", admin_root)
    monkeypatch.setattr(paths, "USERS_ROOT", admin_root / "users")
    monkeypatch.setattr(paths, "SYSTEM_ROOT", admin_root / "system")
    monkeypatch.setattr(paths, "_path_services", {})

    auth_dir = admin_root / "system" / "auth"
    monkeypatch.setattr(identity, "AUTH_DIR", auth_dir)
    monkeypatch.setattr(identity, "USERS_FILE", auth_dir / "users.json")
    monkeypatch.setattr(identity, "SECRET_FILE", auth_dir / "auth_secret")
    monkeypatch.setattr(identity, "LEGACY_USERS_FILE", project_root / "legacy_users.json")
    monkeypatch.setattr(identity, "LEGACY_SECRET_FILE", project_root / "legacy_secret")

    admin_root.mkdir(parents=True, exist_ok=True)

    with paths.user_context(paths.local_admin_user()):
        identity.save_user("root", "dummy", "admin")
        yield admin_root / "partners"


@pytest.fixture
def make_user(monkeypatch) -> Callable[[str], CurrentUser]:
    """Create a regular (non-admin) account and return its actor.

    The returned ``CurrentUser`` must be used inside ``paths.user_context(actor)``
    when the workspace binding matters (companion creation / persona switch).
    """

    def _make_user(username: str) -> CurrentUser:
        monkeypatch.setattr(paths, "_path_services", {})
        record = identity.save_user(username, "dummy", "user")
        return actor_for_account(record["id"])

    return _make_user


def _pid(user: CurrentUser) -> str:
    return f"companion-{user.id}"


def _config_yaml(partner_id: str) -> dict[str, Any]:
    raw = (get_partner_dir(partner_id) / "config.yaml").read_text(encoding="utf-8")
    return yaml.safe_load(raw) or {}


def _soul(partner_id: str) -> str:
    return read_soul(partner_id)


def _events(partner_id: str) -> list[dict[str, Any]]:
    """All telemetry events for this partner, in append order."""
    path = get_partner_dir(partner_id) / "telemetry" / "companion_events.jsonl"
    if not path.exists():
        return []
    lines = path.read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line.strip()]


def _count(events: list[dict[str, Any]], event_type: str) -> int:
    return sum(1 for event in events if event["type"] == event_type)


CHECKOUT_ROOT = Path(__file__).resolve().parents[3]  # DeepTutor checkout root


class TestGetOrCreateCompanion:
    def test_local_admin_owns_companion_when_auth_is_off(self, partners_root, monkeypatch) -> None:
        monkeypatch.setattr("deeptutor.services.auth.AUTH_ENABLED", False)
        owner = paths.local_admin_user()
        assert actor_for_account(owner.id) == owner
        companion = get_or_create_companion(owner)
        assert companion.config.owner_id == owner.id
        assert companion.partner_id == _pid(owner)

    def test_local_admin_is_unavailable_when_auth_is_on(self, partners_root, monkeypatch) -> None:
        monkeypatch.setattr("deeptutor.services.auth.AUTH_ENABLED", True)
        owner = paths.local_admin_user()
        assert actor_for_account(owner.id) is None
        with pytest.raises(CompanionError) as excinfo:
            get_or_create_companion(owner)
        assert excinfo.value.error_code == "account_unavailable"

    def test_first_call_auto_creates_without_im(self, partners_root: Path, make_user) -> None:
        """First fetch auto-creates; no IM binding needed."""
        alice = make_user("alice")
        with paths.user_context(alice):
            cid = get_or_create_companion(alice)
        partner_id = _pid(alice)
        assert cid.partner_id == partner_id
        assert cid.persona_id == DEFAULT_PERSONA_ID  # unconfirmed -> default voice
        cfg = _config_yaml(partner_id)
        assert cfg["name"] == "Companion"
        assert cfg["owner_id"] == alice.id
        assert cfg["workspace_id"]  # never empty, no admin fallback
        assert cfg["soul_origin"] == {}  # persona unconfirmed until set_persona
        assert cfg["auto_start"] is False  # no resident runner
        assert _soul(partner_id) == render_soul(DEFAULT_PERSONA_ID)

    def test_second_call_is_idempotent(self, partners_root: Path, make_user) -> None:
        """Re-lookup returns the same companion and re-creates nothing."""
        alice = make_user("alice")
        with paths.user_context(alice):
            first = get_or_create_companion(alice)
            second = get_companion(alice)
            third = get_or_create_companion(alice)
        assert first.partner_id == second.partner_id == third.partner_id
        before = _events(first.partner_id)
        with paths.user_context(alice):
            get_or_create_companion(alice)
        assert _events(first.partner_id) == before

    def test_concurrent_first_visits_converge_to_one(self, partners_root: Path, make_user) -> None:
        """Concurrent creation always resolves to one companion."""
        alice = make_user("alice")
        results: list[str] = []
        errors: list[Exception] = []

        def _create() -> None:
            try:
                with paths.user_context(alice):
                    results.append(get_or_create_companion(alice).partner_id)
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=_create) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert not errors
        assert len(set(results)) == 1
        assert _count(_events(results[0]), "companion.created") == 1
        cfg = _config_yaml(results[0])
        assert cfg["owner_id"] == alice.id
        assert cfg["auto_start"] is False

    def test_missing_companion_lookup_is_none(self, partners_root: Path, make_user) -> None:
        alice = make_user("alice")
        with paths.user_context(alice):
            assert get_companion(alice) is None

    def test_cross_account_slot_is_refused(self, partners_root: Path, make_user) -> None:
        """Slot occupied by another owner: refuse, do not override."""
        alice = make_user("alice")
        bob = make_user("bob")
        partner_id = _pid(alice)
        with paths.user_context(alice):
            get_partner_manager().save_config(
                partner_id,
                PartnerConfig(
                    name="Someone Else's Partner",
                    owner_id=bob.id,
                    workspace_id="ws-bob",
                ),
            )
            with pytest.raises(CompanionError):
                get_companion(alice)
            with pytest.raises(CompanionError):
                get_or_create_companion(alice)
        assert _config_yaml(partner_id)["owner_id"] == bob.id

    def test_non_companion_slot_is_refused(self, partners_root: Path, make_user) -> None:
        """Slot held by a regular (non-companion) partner — even same owner —
        is never overridden."""
        carol = make_user("carol")
        partner_id = _pid(carol)
        with paths.user_context(carol):
            get_partner_manager().save_config(
                partner_id,
                PartnerConfig(
                    name="Soul Library Partner",
                    owner_id=carol.id,
                    workspace_id="ws-carol",
                    soul_origin={"type": "soul", "id": "legacy-soul"},
                ),
            )
            with pytest.raises(CompanionError):
                get_companion(carol)
            with pytest.raises(CompanionError):
                get_or_create_companion(carol)
        assert _config_yaml(partner_id)["soul_origin"] == {"type": "soul", "id": "legacy-soul"}

    def test_same_owner_unconfirmed_companion_is_reused(
        self, partners_root: Path, make_user
    ) -> None:
        """A slot occupied by an unconfirmed companion (empty soul_origin —
        this module's own early write) is recognized as the companion and its
        Soul healed on lookup."""
        dan = make_user("dan")
        partner_id = _pid(dan)
        with paths.user_context(dan):
            get_partner_manager().save_config(
                partner_id,
                PartnerConfig(
                    name="Companion",
                    owner_id=dan.id,
                    workspace_id="ws-dan",
                    is_companion=True,
                    soul_origin={},
                ),
            )
            cid = get_companion(dan)
        assert cid is not None
        assert cid.partner_id == partner_id
        assert cid.config.owner_id == dan.id
        assert cid.persona_id == DEFAULT_PERSONA_ID
        assert _soul(partner_id) == render_soul(DEFAULT_PERSONA_ID)

    def test_workspace_binding_is_per_user_nonempty(self, partners_root: Path, make_user) -> None:
        """workspace_id is never empty, follows the user and never falls back
        to admin data: two users get two different workspace ids."""
        alice = make_user("alice")
        bob = make_user("bob")
        with paths.user_context(alice):
            alice_cid = get_or_create_companion(alice)
        with paths.user_context(bob):
            bob_cid = get_or_create_companion(bob)
        assert alice_cid.config.workspace_id
        assert bob_cid.config.workspace_id
        assert alice_cid.config.workspace_id != bob_cid.config.workspace_id


class TestSetPersona:
    def test_switches_and_persists_across_reload(self, partners_root: Path, make_user) -> None:
        """Persona switch rewrites Soul + soul_origin; re-reading from disk
        (restart) sees the new persona."""
        alice = make_user("alice")
        partner_id = _pid(alice)
        with paths.user_context(alice):
            get_or_create_companion(alice)
            set_persona(alice, "senior")
        cfg = _config_yaml(partner_id)
        assert cfg["soul_origin"] == {"type": "companion", "id": "senior"}
        assert cfg["owner_id"] == alice.id
        assert cfg["auto_start"] is False
        assert _soul(partner_id) == render_soul("senior")
        with paths.user_context(alice):
            reloaded = get_companion(alice)
        assert reloaded is not None
        assert reloaded.persona_id == "senior"
        assert reloaded.config.soul_origin == {"type": "companion", "id": "senior"}

    def test_switch_leaves_id_and_rest_of_config_unchanged(
        self, partners_root: Path, make_user
    ) -> None:
        """Switching persona keeps id and history: only soul_origin (and the
        Soul file) move; id, owner, workspace, sessions stay put.

        The yaml carries no 'id' field, so 'id unchanged' is proven by the
        config still loading from the original id-based directory after the
        switch (a moved id would make ``_config_yaml`` return ``None``)."""
        alice = make_user("alice")
        with paths.user_context(alice):
            get_or_create_companion(alice)
        partner_id = _pid(alice)
        before = _config_yaml(partner_id)
        with paths.user_context(alice):
            set_persona(alice, "classmate")
            set_persona(alice, "sharp")
        after = _config_yaml(partner_id)
        assert after is not None
        assert after["soul_origin"] == {"type": "companion", "id": "sharp"}
        assert _soul(partner_id) == render_soul("sharp")
        assert after["owner_id"] == before["owner_id"] == alice.id
        assert after["workspace_id"] == before["workspace_id"]
        for key in (
            "name",
            "description",
            "channels",
            "language",
            "emoji",
            "color",
            "avatar",
            "auto_start",
        ):
            assert after[key] == before[key]

    def test_requires_created_companion(self, partners_root: Path, make_user) -> None:
        alice = make_user("alice")
        with paths.user_context(alice):
            with pytest.raises(CompanionError):
                set_persona(alice, "senior")
            assert get_companion(alice) is None

    def test_unknown_persona_rejected_without_side_effect(
        self, partners_root: Path, make_user
    ) -> None:
        alice = make_user("alice")
        partner_id = _pid(alice)
        with paths.user_context(alice):
            get_or_create_companion(alice)
        before = _config_yaml(partner_id)
        with paths.user_context(alice):
            with pytest.raises(UnknownPersonaError):
                set_persona(alice, "not-a-real-preset")
            with pytest.raises(UnknownPersonaError):
                set_persona(alice, "")
        assert _config_yaml(partner_id) == before
        assert _count(_events(partner_id), "companion.persona.selected") == 0

    def test_all_presets_can_be_confirmed(self, partners_root: Path, make_user) -> None:
        alice = make_user("alice")
        partner_id = _pid(alice)
        # set_persona requires an existing companion; create it.
        with paths.user_context(alice):
            get_or_create_companion(alice)
        last = None
        for preset in COMPANION_PERSONAS:
            with paths.user_context(alice):
                set_persona(alice, preset.id)
            last = preset.id
        cfg = _config_yaml(partner_id)
        assert cfg["soul_origin"] == {"type": "companion", "id": last}
        assert _soul(partner_id) == render_soul(last)

    def test_redundant_set_persona_is_noop(self, partners_root: Path, make_user) -> None:
        """Re-confirming the current persona must not replay the
        ``persona.selected`` event or rewrite the config (idempotent no-op)."""
        alice = make_user("alice")
        with paths.user_context(alice):
            get_or_create_companion(alice)
            set_persona(alice, "senior")
        partner_id = _pid(alice)
        before = _count(_events(partner_id), "companion.persona.selected")
        # "from" must be the previously confirmed persona ("classmate"), not None.
        assert before == 1
        with paths.user_context(alice):
            set_persona(alice, "senior")  # same persona again -> no-op
        after = _count(_events(partner_id), "companion.persona.selected")
        assert after == before
        # No second write: config/soul unchanged.
        assert _config_yaml(partner_id)["soul_origin"] == {"type": "companion", "id": "senior"}

    def test_first_confirmation_records_from_none(self, partners_root: Path, make_user) -> None:
        """The *first* confirmation on an unconfirmed companion still fires the
        event with ``from=None`` (that is a genuine persona change)."""
        alice = make_user("alice")
        partner_id = _pid(alice)
        with paths.user_context(alice):
            get_or_create_companion(alice)
            set_persona(alice, "classmate")
        events = [e for e in _events(partner_id) if e["type"] == "companion.persona.selected"]
        assert len(events) == 1
        assert events[0]["from"] is None
        assert events[0]["to"] == "classmate"

    def test_unknown_persona_rejected_before_noop(self, partners_root: Path, make_user) -> None:
        """Validation happens before the no-op short-circuit: an unknown preset
        raises even when called on an already-confirmed persona."""
        alice = make_user("alice")
        with paths.user_context(alice):
            get_or_create_companion(alice)
            set_persona(alice, "senior")
        with paths.user_context(alice):
            with pytest.raises(UnknownPersonaError):
                set_persona(alice, "not-a-real-preset")
        assert _count(_events(_pid(alice)), "companion.persona.selected") == 1


class TestWorkspaceBinding:
    """Explicit per-request workspace plus never-empty fallback."""

    def test_explicit_workspace_is_bound(self, partners_root: Path, make_user) -> None:
        """An explicit ``workspace_id`` wins: the companion is bound to the
        caller-provided workspace, not the process 'current' binding."""
        alice = make_user("alice")
        with paths.user_context(alice):
            general = get_content_workspace_service().general_binding().workspace_id
            cid = get_or_create_companion(alice, general)
        assert cid.config.workspace_id == general
        assert cid.config.workspace_id  # never empty

    def test_invalid_explicit_workspace_falls_back_to_general(
        self, partners_root: Path, make_user
    ) -> None:
        """An invalid explicit id does NOT leave the slot empty / admin: it
        falls back to the user's own general workspace."""
        alice = make_user("alice")
        with paths.user_context(alice):
            cid = get_or_create_companion(alice, "ws-invalid-does-not-exist")
        with paths.user_context(alice):
            general = get_content_workspace_service().general_binding().workspace_id
        assert cid.config.workspace_id == general
        assert cid.config.workspace_id  # never empty


class TestErrorCodes:
    """CompanionError carries a machine-readable ``error_code`` so the HTTP
    layer can map to a status without string-matching messages."""

    @pytest.mark.parametrize(
        "actor, code",
        [
            (None, "actor_missing"),
            (object(), "actor_invalid"),
            ("", "actor_empty"),
        ],
    )
    def test_actor_validation_codes(self, partners_root: Path, actor, code) -> None:
        with pytest.raises(CompanionError) as excinfo:
            get_or_create_companion(actor)
        assert excinfo.value.error_code == code

    def test_account_unavailable_code(self, partners_root: Path) -> None:
        # raw user id of an account that was never created is refused.
        with pytest.raises(CompanionError) as excinfo:
            get_or_create_companion("does-not-exist")
        assert excinfo.value.error_code == "account_unavailable"

    def test_companion_not_found_code(self, partners_root: Path, make_user) -> None:
        alice = make_user("alice")
        with paths.user_context(alice):
            with pytest.raises(CompanionError) as excinfo:
                set_persona(alice, "senior")  # never created
        assert excinfo.value.error_code == "companion_not_found"

    def test_cross_account_code(self, partners_root: Path, make_user) -> None:
        alice = make_user("alice")
        bob = make_user("bob")
        partner_id = _pid(alice)
        with paths.user_context(alice):
            get_or_create_companion(alice)
        # simulate the slot being re-owned by another account.
        with paths.user_context(alice):
            get_partner_manager().save_config(
                partner_id,
                PartnerConfig(
                    name="Companion",
                    owner_id=bob.id,
                    workspace_id="ws-x",
                    soul_origin={},
                ),
                auto_start=False,
            )
            with pytest.raises(CompanionError) as excinfo:
                get_companion(alice)
            assert excinfo.value.error_code == "cross_account"

    def test_slot_not_companion_code(self, partners_root: Path, make_user) -> None:
        alice = make_user("alice")
        partner_id = _pid(alice)
        with paths.user_context(alice):
            # slot holds a regular (non-companion) soul-library partner.
            get_partner_manager().save_config(
                partner_id,
                PartnerConfig(
                    name="Soul",
                    owner_id=alice.id,
                    workspace_id="ws-x",
                    soul_origin={"type": "soul", "id": "legacy"},
                ),
                auto_start=False,
            )
            with pytest.raises(CompanionError) as excinfo:
                get_companion(alice)
            assert excinfo.value.error_code == "slot_not_companion"


class TestActorValidation:
    def test_none_or_empty_or_invalid_actor(self, partners_root, make_user) -> None:
        alice = make_user("alice")
        with paths.user_context(alice):
            with pytest.raises(CompanionError):
                get_or_create_companion(None)
            with pytest.raises(CompanionError):
                get_or_create_companion("")
            with pytest.raises(CompanionError):
                get_companion(None)
            with pytest.raises(CompanionError):
                set_persona(None, "senior")
            # raw user id of a non-existent account is re-looked up and refused
            with pytest.raises(CompanionError):
                get_or_create_companion("does-not-exist")

    def test_disabled_account_refused(self, partners_root, make_user, monkeypatch) -> None:
        """Disabled / deleted accounts are rejected outright, never fall into
        the shared pool."""
        alice = make_user("alice")
        monkeypatch.setattr(
            "deeptutor.services.companion.identities.actor_for_account",
            lambda user_id, **_kwargs: None,
        )
        with paths.user_context(alice):
            with pytest.raises(CompanionError):
                get_or_create_companion(alice)


class TestTelemetry:
    def test_creation_event_recorded_exactly_once(self, partners_root, make_user) -> None:
        """One JSON line per creation, ids only."""
        alice = make_user("alice")
        partner_id = _pid(alice)
        with paths.user_context(alice):
            get_or_create_companion(alice)
        ev = next(e for e in _events(partner_id) if e["type"] == "companion.created")
        assert _count(_events(partner_id), "companion.created") == 1
        assert ev["partner_id"] == partner_id
        assert ev["owner_id"] == alice.id
        assert ev["workspace_id"]
        assert ev["persona"] is None  # unconfirmed at creation
        assert "timestamp" in ev
        with paths.user_context(alice):
            get_companion(alice)
            get_or_create_companion(alice)
        assert (
            _count(_events(partner_id), "companion.created") == 1
        )  # re-lookup / idempotent init does not replay

    def test_persona_events_record_from_to(self, partners_root, make_user) -> None:
        """Persona choice / switch records ``from`` and ``to``."""
        alice = make_user("alice")
        partner_id = _pid(alice)
        with paths.user_context(alice):
            get_or_create_companion(alice)
            set_persona(alice, "senior")
            set_persona(alice, "sharp")
        selected = [e for e in _events(partner_id) if e["type"] == "companion.persona.selected"]
        assert len(selected) == 2
        first, second = selected
        assert first["from"] is None  # was unconfirmed
        assert first["to"] == "senior"
        assert second["from"] == "senior"
        assert second["to"] == "sharp"
        for event in selected:
            assert event["partner_id"] == partner_id
            # ids / categories only — never raw text or snapshot content
            for key in ("user_input", "raw", "snapshot"):
                assert key not in event


class TestCrossProcessFirstAccess:
    """Concurrent first access from separate processes.

    Each worker is its own Python process that re-applies the ``partners_root``
    path wiring (subprocesses have no monkeypatch) and hits the same disk tree,
    simulating several backend workers serving one user's first visit. The
    per-partner-dir file lock in ``identities.py`` (msvcrt / fcntl.flock) is
    what guarantees one companion and one creation event.
    """

    _WORKER_SOURCE = """\
import json
import sys


def _main():
    from pathlib import Path

    root, user_id = sys.argv[1], sys.argv[2]
    from deeptutor.multi_user import identity, paths
    from deeptutor.services.partners.interaction import actor_for_account
    from deeptutor.services.companion.identities import get_or_create_companion

    project_root = Path(root)
    admin_root = (project_root / "data").resolve()
    auth_dir = admin_root / "system" / "auth"

    # Mirror the partners_root fixture's path wiring (monkeypatch
    # equivalent; subprocesses have no pytest fixtures).
    paths.PROJECT_ROOT = project_root
    paths.ADMIN_WORKSPACE_ROOT = admin_root
    paths.USERS_ROOT = admin_root / "users"
    paths.SYSTEM_ROOT = admin_root / "system"
    paths._path_services = {}
    identity.AUTH_DIR = auth_dir
    identity.USERS_FILE = auth_dir / "users.json"
    identity.SECRET_FILE = auth_dir / "auth_secret"
    identity.LEGACY_USERS_FILE = project_root / "legacy_users.json"
    identity.LEGACY_SECRET_FILE = project_root / "legacy_secret"
    admin_root.mkdir(parents=True, exist_ok=True)

    actor = actor_for_account(user_id)
    with paths.user_context(actor):
        companion = get_or_create_companion(actor)

    print(json.dumps({
        "partner_id": companion.partner_id,
        "owner_id": companion.config.owner_id,
        "workspace_id": companion.config.workspace_id,
    }))


if __name__ == "__main__":
    _main()
"""

    def test_concurrent_first_visits_converge_across_processes(
        self, partners_root: Path, make_user
    ) -> None:
        """N independent processes converge to one companion and one
        ``companion.created`` event."""
        alice = make_user("alice")
        partner_id = _pid(alice)
        root = str(partners_root.resolve().parents[1])  # the fixture's tmp_path

        env = dict(os.environ)
        env["PYTHONPATH"] = str(CHECKOUT_ROOT)
        env["PYTHONIOENCODING"] = "utf-8"

        def _spawn():
            return subprocess.run(
                [sys.executable, "-", root, alice.id],
                input=self._WORKER_SOURCE,
                capture_output=True,
                text=True,
                timeout=60,
                env=env,
                cwd=CHECKOUT_ROOT,
            )

        with ThreadPoolExecutor(max_workers=3) as pool:
            futures = [pool.submit(_spawn) for _ in range(3)]
            outputs = [future.result() for future in futures]

        seen = set()
        for i, proc in enumerate(outputs, 1):
            if proc.returncode != 0:
                pytest.fail(f"worker {i} crashed (rc={proc.returncode}): {proc.stderr[-2000:]}")
            payload = json.loads(proc.stdout.strip())
            seen.add(payload["partner_id"])
            assert payload["partner_id"] == partner_id
            assert payload["owner_id"] == alice.id

        assert len(seen) == 1

        events = _events(partner_id)
        assert _count(events, "companion.created") == 1
        assert _count(events, "companion.persona.selected") == 0

        cfg = _config_yaml(partner_id)
        assert cfg["owner_id"] == alice.id
        assert cfg["auto_start"] is False


def test_actor_must_match_active_workspace_owner(partners_root, make_user):
    alice, bob = make_user("alice"), make_user("bob")
    with paths.user_context(alice):
        with pytest.raises(CompanionError) as exc:
            get_or_create_companion(bob.id)
        assert exc.value.error_code == "actor_mismatch"
    with paths.user_context(bob):
        assert get_companion(bob) is None


def test_unmarked_partner_is_preserved_even_without_soul_origin(partners_root, make_user):
    from deeptutor.services.partners.workspace import write_soul

    alice = make_user("alice")
    with paths.user_context(alice):
        pid = _pid(alice)
        get_partner_manager().save_config(pid, PartnerConfig(name="Custom", owner_id=alice.id))
        write_soul(pid, "Custom persona")
        for lookup in (get_companion, get_or_create_companion):
            with pytest.raises(CompanionError) as exc:
                lookup(alice)
            assert exc.value.error_code == "slot_not_companion"
        assert _soul(pid).strip() == "Custom persona"


@pytest.mark.asyncio
async def test_telemetry_publishes_typed_events(partners_root, make_user, monkeypatch):
    import asyncio

    from deeptutor.events.event_bus import EventType, get_event_bus

    published = []

    async def capture(event):
        published.append(event.type)

    monkeypatch.setattr(get_event_bus(), "publish", capture)
    alice = make_user("alice")
    with paths.user_context(alice):
        get_or_create_companion(alice)
        set_persona(alice, "senior")
    await asyncio.sleep(0)
    assert published == [EventType.COMPANION_CREATED, EventType.COMPANION_PERSONA_SELECTED]
    assert all(isinstance(t, EventType) for t in published)
