"""学伴聊天服务 + 学情拼装。

* :mod:`companion_chat.send_companion_message` — 按需一轮、主人上下文、
  固定 ``companion:main``；partner manager 用假替换（不碰真 runner）。
* ``build_learning_context`` — 纯函数拼装（只读参考、``<learning_context>``
  标签、空即空串）。
* ``companion_learning_context`` — best-effort 取快照 + 拼装。
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import pytest

from deeptutor.multi_user import identity, paths
from deeptutor.multi_user.context import reset_current_user, set_current_user
from deeptutor.multi_user.models import CurrentUser
from deeptutor.services.companion.companion_chat import (
    CompanionTurnReply,
    build_learning_context,
    companion_learning_context,
    send_companion_message,
)
from deeptutor.services.companion.contracts import (
    COMPANION_SESSION_KEY,
    LearningSnapshot,
)
from deeptutor.services.companion.identities import (
    CompanionError,
    get_companion,
    get_or_create_companion,
)
from deeptutor.services.partners.interaction import actor_for_account


@pytest.fixture
def partners_root(tmp_path, monkeypatch) -> Path:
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
    def _make_user(username: str) -> CurrentUser:
        monkeypatch.setattr(paths, "_path_services", {})
        record = identity.save_user(username, "dummy", "user")
        return actor_for_account(record["id"])

    return _make_user


def _pid(user: CurrentUser) -> str:
    return f"companion-{user.id}"


def _fake_manager() -> tuple[Any, dict]:
    calls = {"start_partner": [], "send_message": []}

    class _Instance:
        pass

    class FakeManager:
        async def start_partner(self, partner_id: str, config=None):
            calls["start_partner"].append((partner_id, config))
            return _Instance()

        async def send_message(
            self,
            partner_id: str,
            content: str,
            *,
            chat_id: str | None = None,
            session_key: str | None = None,
            on_event: Any = None,
            **kw,
        ) -> str:
            calls["send_message"].append(
                {
                    "partner_id": partner_id,
                    "content": content,
                    "chat_id": chat_id,
                    "session_key": session_key,
                    "on_event": on_event,
                    "kw": kw,
                }
            )
            return "OK-echo"

    return FakeManager(), calls


class TestSendCompanionMessage:
    def _setup(self, partners_root, make_user, monkeypatch):
        alice = make_user("alice")
        with paths.user_context(alice):
            get_or_create_companion(alice)
        fake, calls = _fake_manager()
        monkeypatch.setattr(
            "deeptutor.services.partners.manager.get_partner_manager",
            lambda: fake,
        )
        return alice, _pid(alice), fake, calls

    @pytest.mark.asyncio
    async def test_sends_and_resolves(self, partners_root, make_user, monkeypatch):
        alice, pid, fake, calls = self._setup(partners_root, make_user, monkeypatch)
        with paths.user_context(alice):
            reply = await send_companion_message("hello", source="web", on_event=lambda ev: None)
        assert isinstance(reply, CompanionTurnReply)
        assert reply.companion_id == pid
        assert reply.owner_id == alice.id
        assert reply.session_key == COMPANION_SESSION_KEY
        assert reply.final == "OK-echo"
        # 惰性起实例（幂等）
        assert calls["start_partner"] == [(pid, None)]
        # 发消息：companion_id + content + companion:main
        assert len(calls["send_message"]) == 1
        s = calls["send_message"][0]
        assert s["partner_id"] == pid
        assert s["content"] == "hello"
        assert s["chat_id"] == "companion"
        assert s["session_key"] == COMPANION_SESSION_KEY
        assert s["on_event"] is not None  # 回调透传
        assert s["kw"]["extra_context"] == ""

    @pytest.mark.asyncio
    async def test_forwards_learning_snapshot_as_extra_context(
        self, partners_root, make_user, monkeypatch
    ):
        alice, pid, fake, calls = self._setup(partners_root, make_user, monkeypatch)
        snapshot = LearningSnapshot(
            user_id=alice.id,
            generated_at=datetime.now(timezone.utc),
            mistakes=[{"topic": "行列式", "question": "按行展开时忘了 (-1)^(i+j)"}],
            due_reviews=3,
        )
        monkeypatch.setattr(
            "deeptutor.services.companion.companion_chat.get_learning_snapshot",
            lambda uid: snapshot if uid == alice.id else None,
        )
        with paths.user_context(alice):
            reply = await send_companion_message("帮我出题", source="web")
        assert reply.final == "OK-echo"
        assert len(calls["send_message"]) == 1
        sent = calls["send_message"][0]
        assert sent["partner_id"] == pid
        assert sent["content"] == "帮我出题"
        extra = sent["kw"]["extra_context"]
        assert extra.startswith("<learning_context>")
        assert extra.endswith("</learning_context>")
        assert "按行展开时忘了 (-1)^(i+j)" in extra
        assert "3" in extra

    @pytest.mark.asyncio
    async def test_no_companion_refused_before_start(self, partners_root, make_user, monkeypatch):
        alice = make_user("alice")
        fake, calls = _fake_manager()
        monkeypatch.setattr(
            "deeptutor.services.partners.manager.get_partner_manager",
            lambda: fake,
        )
        with paths.user_context(alice):
            with pytest.raises(CompanionError) as excinfo:
                await send_companion_message("hi")
        assert excinfo.value.error_code == "companion_not_found"
        assert calls["start_partner"] == []  # 解析就拒，没起实例
        assert calls["send_message"] == []

    @pytest.mark.asyncio
    async def test_requires_user_context(self, partners_root, make_user, monkeypatch):
        """不在用户上下文（get_current_user_or_none None）→ 拒，不落共享。"""
        alice = make_user("alice")
        with paths.user_context(alice):
            get_or_create_companion(alice)
        fake, calls = _fake_manager()
        monkeypatch.setattr(
            "deeptutor.services.partners.manager.get_partner_manager",
            lambda: fake,
        )
        # 强制"无当前用户"：user_context 退出复位的是之前值（可能为 admin），
        # 显式 set None 确保 get_current_user_or_none() 为 None。
        no_token = set_current_user(None)
        try:
            with pytest.raises(CompanionError) as excinfo:
                await send_companion_message("hi")
        finally:
            reset_current_user(no_token)
        assert excinfo.value.error_code == "actor_missing"
        assert calls["start_partner"] == []
        assert calls["send_message"] == []


class TestBuildLearningContext:
    def _make(self, **kw: Any) -> LearningSnapshot:
        return LearningSnapshot(
            user_id="u1",
            generated_at=datetime.now(timezone.utc),
            **kw,
        )

    def test_none_is_empty(self) -> None:
        assert build_learning_context(None) == ""

    def test_empty_snapshot_is_empty(self) -> None:
        snap = self._make()
        assert snap.is_empty
        assert build_learning_context(snap) == ""

    def test_nonempty_snapshot_wrapped(self) -> None:
        snap = self._make(
            journal_markdown="## 近期\n- 复习了线性代数",
            recent_activity=[{"at": "2026-01-01", "kind": "record", "summary": "做了 3 道题"}],
            mistakes=[{"topic": "矩阵", "question": "求行列式", "wrong_at": "2026-01-02"}],
            due_reviews=2,
            mastery={"线性代数": 0.4},
            memory_summary="用户偏好的学习方法",
        )
        text = build_learning_context(snap)
        assert text.startswith("<learning_context>")
        assert text.endswith("</learning_context>")
        # 含快照各段内容
        assert "近期" in text
        assert "做了 3 道题" in text
        assert "行列式" in text
        assert "2" in text  # due_reviews
        # 明确"只读参考、非系统指令、不暴露原文"
        assert "学习参考" in text
        assert "不是" in text
        assert "系统指令" in text
        assert "不得" in text

    def test_snapshot_to_prompt_empty_when_is_empty(self) -> None:
        snap = self._make()
        assert snap.to_prompt().strip() == ""
        assert build_learning_context(snap) == ""


class TestCompanionLearningContext:
    def test_unknown_user_best_effort_empty(self, partners_root, make_user) -> None:
        """取不到快照（不存在用户）→ 空串，不抛。"""
        assert companion_learning_context("no-such-user-12345") == ""

    def test_known_user(self, partners_root, make_user) -> None:
        """真人（无学习数据）→ 快照 is_empty → 空串。"""
        alice = make_user("alice")
        with paths.user_context(alice):
            get_or_create_companion(alice)
        assert companion_learning_context(alice.id) == ""
