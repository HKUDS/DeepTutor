"""学伴会话解析：统一入口解析。

覆盖：

* Web / IM / 主动三源解析到同一 (companion_id, owner_id, companion:main)；
* 同一会话键 → 同一历史（同 owner 的私目录）；
* 禁用 / 删除账号直接拒（不落共享历史）；
* 主人身份一致性（``personal_actor_id`` 返回主人 id，非 None）；
* 错误码（companion_not_found / cross_account / slot_not_companion /
  account_unavailable 等）。
"""

from __future__ import annotations

from pathlib import Path
from typing import Callable

import pytest

from deeptutor.multi_user import identity, paths
from deeptutor.multi_user.models import CurrentUser
from deeptutor.partners.config.paths import get_partner_dir
from deeptutor.services.companion.companion_session import (
    CompanionTurnSession,
    companion_session_key,
    resolve_by_companion,
    resolve_by_user,
)
from deeptutor.services.companion.contracts import COMPANION_SESSION_KEY
from deeptutor.services.companion.identities import (
    CompanionError,
    get_companion,
    get_or_create_companion,
)
from deeptutor.services.partners.interaction import actor_for_account, personal_actor_id
from deeptutor.services.partners.manager import PartnerConfig, get_partner_manager


@pytest.fixture
def partners_root(tmp_path, monkeypatch) -> Path:
    """把 admin 工作区与多用户根固定到 ``tmp_path``（同 test_identities.py）。"""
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
    monkeypatch.setattr(
        identity,
        "LEGACY_USERS_FILE",
        project_root / "legacy_users.json",
    )
    monkeypatch.setattr(
        identity,
        "LEGACY_SECRET_FILE",
        project_root / "legacy_secret",
    )

    admin_root.mkdir(parents=True, exist_ok=True)
    with paths.user_context(paths.local_admin_user()):
        identity.save_user("root", "dummy", "admin")
        yield admin_root / "partners"


@pytest.fixture
def make_user(monkeypatch) -> Callable[[str], CurrentUser]:
    """建一个普通（非 admin）账号，返回其 actor。"""

    def _make_user(username: str) -> CurrentUser:
        monkeypatch.setattr(paths, "_path_services", {})
        record = identity.save_user(username, "dummy", "user")
        return actor_for_account(record["id"])

    return _make_user


def _pid(user: CurrentUser) -> str:
    return f"companion-{user.id}"


def _create(alice: CurrentUser) -> CompanionTurnSession:
    with paths.user_context(alice):
        get_or_create_companion(alice)
        return resolve_by_user(alice)


class TestCompanionSessionKey:
    def test_is_companion_main(self) -> None:
        assert companion_session_key() == COMPANION_SESSION_KEY == "companion:main"


class TestResolveByUser:
    def test_returns_canonical_session(self, partners_root, make_user) -> None:
        """返回 (companion_id, owner_id, companion:main, source)。"""
        alice = make_user("alice")
        session = _create(alice)
        assert isinstance(session, CompanionTurnSession)
        assert session.companion_id == _pid(alice)
        assert session.owner_id == alice.id
        assert session.session_key == COMPANION_SESSION_KEY
        assert session.source == "web"
        # 确认真的是同一个伙伴
        with paths.user_context(alice):
            ident = get_companion(alice)
        assert ident.partner_id == session.companion_id

    def test_missing_companion_refused(self, partners_root, make_user) -> None:
        """用户还没有学伴 → companion_not_found（不建、不共享）。"""
        alice = make_user("alice")
        with paths.user_context(alice):
            with pytest.raises(CompanionError) as excinfo:
                resolve_by_user(alice)
            assert excinfo.value.error_code == "companion_not_found"
            assert get_companion(alice) is None

    def test_bad_actor_refused(self, partners_root) -> None:
        """坏 actor（None / 空 / 非 user_id）→ 对应 error_code。"""
        for actor in (None, "", 12345):
            with pytest.raises(CompanionError) as excinfo:
                resolve_by_user(actor)
            assert excinfo.value.error_code in {
                "actor_missing",
                "actor_invalid",
                "actor_empty",
                "account_unavailable",
            }

    def test_account_unavailable_refused(self, partners_root, make_user, monkeypatch):
        """禁用 / 删除账号 → actor_for_account None → 拒（error_code
        account_unavailable），绝不落共享。"""
        alice = make_user("alice")
        monkeypatch.setattr(
            "deeptutor.services.companion.identities.actor_for_account",
            lambda user_id, **_kw: None,
        )
        with paths.user_context(alice):
            with pytest.raises(CompanionError) as excinfo:
                resolve_by_user(alice)
            assert excinfo.value.error_code == "account_unavailable"

    def test_cross_account_refused(self, partners_root, make_user) -> None:
        """插槽被另一账号占用 → cross_account（bob 占 alice 的槽）。"""
        alice = make_user("alice")
        bob = make_user("bob")
        partner_id = _pid(alice)
        with paths.user_context(alice):
            get_partner_manager().save_config(
                partner_id,
                PartnerConfig(
                    name="Companion",
                    owner_id=bob.id,
                    workspace_id="ws-bob",
                    soul_origin={},
                ),
                auto_start=False,
            )
            with pytest.raises(CompanionError) as excinfo:
                resolve_by_user(alice)
            assert excinfo.value.error_code == "cross_account"
        assert (get_partner_manager().load_config(partner_id).owner_id) == bob.id

    def test_non_companion_slot_refused(self, partners_root, make_user) -> None:
        """插槽是普通 partner（非学伴）→ slot_not_companion。"""
        carol = make_user("carol")
        partner_id = _pid(carol)
        with paths.user_context(carol):
            get_partner_manager().save_config(
                partner_id,
                PartnerConfig(
                    name="Soul Library",
                    owner_id=carol.id,
                    workspace_id="ws-carol",
                    soul_origin={"type": "soul", "id": "legacy"},
                ),
                auto_start=False,
            )
            with pytest.raises(CompanionError) as excinfo:
                resolve_by_user(carol)
            assert excinfo.value.error_code == "slot_not_companion"


class TestResolveByCompanion:
    def test_resolves_owner_and_session(self, partners_root, make_user) -> None:
        """主动路：给 companion_id → (companion_id, owner_id, companion:main)。"""
        alice = make_user("alice")
        with paths.user_context(alice):
            get_or_create_companion(alice)
        partner_id = _pid(alice)
        session = resolve_by_companion(partner_id, source="auto")
        assert session.companion_id == partner_id
        assert session.owner_id == alice.id
        assert session.session_key == COMPANION_SESSION_KEY
        assert session.source == "auto"

    def test_not_found(self, partners_root) -> None:
        with pytest.raises(CompanionError) as excinfo:
            resolve_by_companion("companion-never-created")
        assert excinfo.value.error_code == "companion_not_found"

    def test_not_a_companion(self, partners_root, make_user) -> None:
        alice = make_user("alice")
        partner_id = _pid(alice)
        with paths.user_context(alice):
            get_partner_manager().save_config(
                partner_id,
                PartnerConfig(
                    name="Regular",
                    owner_id=alice.id,
                    workspace_id="ws-a",
                    soul_origin={"type": "soul", "id": "legacy"},
                ),
                auto_start=False,
            )
            with pytest.raises(CompanionError) as excinfo:
                resolve_by_companion(partner_id)
            assert excinfo.value.error_code == "slot_not_companion"

    def test_disabled_owner_refused(self, partners_root, make_user, monkeypatch) -> None:
        """主动路：主人账号被禁用 / 删除 → 拒（account_unavailable），
        不悄悄对着死账号跑一轮。"""
        zeta = make_user("zeta")
        with paths.user_context(zeta):
            get_or_create_companion(zeta)
        partner_id = _pid(zeta)
        original = actor_for_account
        monkeypatch.setattr(
            "deeptutor.services.companion.companion_session.actor_for_account",
            lambda uid: None if uid == zeta.id else original(uid),
        )
        with pytest.raises(CompanionError) as excinfo:
            resolve_by_companion(partner_id)
        assert excinfo.value.error_code == "account_unavailable"


class TestThreeSourcesSameHistory:
    def test_three_sources_resolve_identical(self, partners_root, make_user) -> None:
        """假测试（无 IM/主动真实通道）：同一用户经不同入口
        （Web / IM / 主动恢复）解析到同一 (companion_id, session_key,
        owner_id) —— 即读同一历史。"""
        alice = make_user("alice")
        with paths.user_context(alice):
            get_or_create_companion(alice)
            partner_id = _pid(alice)
            for source in ("web", "im", "auto"):
                session = resolve_by_user(alice, source=source)
                assert session.companion_id == partner_id
                assert session.owner_id == alice.id
                assert session.session_key == COMPANION_SESSION_KEY
            # 关键：三源 session_key 完全相同 → 同 owner 的同一历史目录
            keys = {resolve_by_user(alice, source=s).session_key for s in ("web", "im", "auto")}
            assert keys == {COMPANION_SESSION_KEY}

    def test_session_key_consistent_across_sources(self, partners_root, make_user) -> None:
        """不同 source 标签不改会话键（仅日志用）。"""
        alice = make_user("alice")
        with paths.user_context(alice):
            get_or_create_companion(alice)
            web = resolve_by_user(alice, source="web")
            im = resolve_by_user(alice, source="im")
        auto = resolve_by_companion(web.companion_id, source="auto")
        assert web.session_key == im.session_key == auto.session_key
        assert web.companion_id == im.companion_id == auto.companion_id


class TestOwnerIdentity:
    def test_owner_not_admin_not_shared(self, partners_root, make_user) -> None:
        """解析出的主人是真人（非 admin、非 partner 式 id）：
        personal_actor_id 返回主人 id（非 None）→ 历史目录指向主人私目录，
        而非共享区。Web / IM / 主动三路径对同一主人算出的身份一致。"""
        alice = make_user("alice")
        with paths.user_context(alice):
            get_or_create_companion(alice)
            session = resolve_by_user(alice)
        # 主人必须是可重建的真人 actor
        owner_actor = actor_for_account(session.owner_id)
        assert owner_actor is not None
        assert not owner_actor.is_admin
        # 非 partner 式 id → personal_actor_id 返回主人 id（非 None）
        assert personal_actor_id(owner_actor) == alice.id
        # 三源经 resolve_by_companion / resolve_by_user 都指向同一 owner
        assert resolve_by_companion(session.companion_id).owner_id == session.owner_id
