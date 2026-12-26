from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import date
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from deeptutor.coco import notify
from deeptutor.coco.daily import (
    Balance,
    DayReport,
    daily_notice,
    daily_text,
    day_report,
    redemption_text,
    summary_text,
)
from deeptutor.coco.notify import NotifySettings, load_settings, send_daily, send_via_partner
from deeptutor.coco.store import CocoStore, Redemption
from tests.coco.test_progress import TZ, at, seed


@pytest.fixture
def databases(tmp_path: Path):
    databases = replace(seed(tmp_path), coco=tmp_path / "coco" / "coco.sqlite3")
    store = CocoStore(databases.coco)
    store.record_video_day("m1", 0.95, now=at("2026-12-01", 18))
    store.record_video_day("m2", 0.44, now=at("2026-12-01", 19))
    return databases


# -- what she did on a day ----------------------------------------------------
def test_day_report_counts_only_that_day(databases) -> None:
    report = day_report(databases, date(2026, 12, 1), TZ)
    assert report.videos == (("第1集", 0.95), ("第2集", 0.44))
    assert (report.practiced, report.right, report.wrong_questions) == (1, 1, ())
    assert report.asked == 3  # chat in every conversation counts, the deleted one does not


def test_day_report_lists_wrong_questions(databases) -> None:
    report = day_report(databases, date(2026, 12, 2), TZ)
    assert report.videos == () and report.asked == 0
    assert (report.practiced, report.right, report.wrong_questions) == (2, 0, ("题二", "题三"))


def test_summary_text(databases) -> None:
    text = daily_text("coco", databases, date(2026, 12, 1), TZ)
    assert text == "\n".join(
        [
            "【coco 今日学习】12月1日",
            "📺 视频 2 集：「第1集」看完；「第2集」看到 44%",
            "✏️ 练习：做了 1 题，对 1 题，错 0 题",
            "💬 问 AI 老师 3 次",
            "⭐ 积分：现在 19 分",
        ]
    )


def test_a_day_without_study_becomes_a_reminder(databases) -> None:
    CocoStore(databases.coco).redeem(
        SimpleNamespace(reward_id="r", title="贴纸", cost=4), earned=19, now=1
    )
    text = daily_text("coco", databases, date(2026, 11, 29), TZ)
    assert text == "\n".join(
        [
            "【coco 学习提醒】11月29日",
            "coco 今天还没有学习记录（没看视频、没做练习、没问 AI 老师）。",
            "⭐ 积分：现在 15 分（有 1 个奖励等你兑现）",
        ]
    )


def test_the_summary_has_one_value_per_template_line(databases) -> None:
    fields = dict(daily_notice("coco", databases, date(2026, 12, 2), TZ).fields)
    assert fields == {
        "who": "coco 12月2日",
        "homework": "无",
        "video": "没看",
        "practice": "做了 2 题，对 0 题，错 2 题",
        "wrong": "题二；题三",
        "ask": "没问",
        "points": fields["points"],
    }
    assert fields["points"].startswith("现在 ")
    idle = dict(daily_notice("coco", databases, date(2026, 11, 29), TZ).fields)
    assert idle["who"] == "coco 11月29日（今天还没有学习记录）"
    assert (idle["video"], idle["practice"], idle["wrong"], idle["ask"]) == (
        "没看",
        "没做",
        "无",
        "没问",
    )


def test_homework_is_in_the_evening_summary(databases) -> None:
    from deeptutor.coco.homework import HomeworkStore

    HomeworkStore(databases.coco).create(
        "课后", "all", date(2026, 12, 2), (2, 3), now=at("2026-12-01", 8)
    )
    notice = daily_notice("coco", databases, date(2026, 12, 2), TZ)
    assert dict(notice.fields)["homework"] == "课后 完成 2 题，对 0 题"
    assert "📌 作业：课后 完成 2 题，对 0 题" in notice.text.splitlines()


def test_long_mistake_lists_are_shortened() -> None:
    wrong = tuple(f"第{n}题" for n in range(5))
    report = DayReport(date(2026, 12, 2), (), 5, 0, wrong, 0)
    lines = summary_text("coco", report, Balance(0, 0)).splitlines()
    assert lines[2:6] == [
        "   错题：第0题",
        "   错题：第1题",
        "   错题：第2题",
        "   还有 2 道错题，在「学习进度」页查看",
    ]


def test_long_questions_are_clipped(databases) -> None:
    import sqlite3

    with sqlite3.connect(databases.chat) as db:
        db.execute("UPDATE notebook_entries SET question = ? WHERE id = 2", ("很长" * 20,))
    (first, _second) = day_report(databases, date(2026, 12, 2), TZ).wrong_questions
    assert len(first) == 30 and first.endswith("…")


def test_redemption_text() -> None:
    row = Redemption("rdm", "r", "看电影", 100, "pending", 1, None)
    assert redemption_text("coco", row).startswith(
        "【coco 兑换奖励】coco 用 100 分换了「看电影」。"
    )


# -- settings -----------------------------------------------------------------
def test_settings_default_and_ignore_bad_values(tmp_path: Path) -> None:
    path = tmp_path / "notify.json"
    assert load_settings(path) == NotifySettings()
    path.write_text(json.dumps({"daily_at": "20:30", "enabled": "yes", "x": 1}), encoding="utf-8")
    assert load_settings(path) == NotifySettings(daily_at="20:30")
    path.write_text("{broken", encoding="utf-8")
    assert load_settings(path) == NotifySettings()
    assert NotifySettings(daily_at="nine").daily_time.hour == 21


# -- the evening send ---------------------------------------------------------
@pytest.fixture
def evening(databases, tmp_path: Path, monkeypatch):
    admin = SimpleNamespace(get_workspace_dir=lambda: tmp_path / "admin")
    monkeypatch.setattr(notify, "get_admin_path_service", lambda: admin)
    monkeypatch.setattr(notify, "learner_accounts", lambda: [("u_coco", "coco")])
    monkeypatch.setattr(notify, "learner_databases", lambda user_id: ("coco", databases))
    sent: list[str] = []
    replies: list[bool] = []

    async def send(settings: NotifySettings, notice) -> bool:
        sent.append(notice.text)
        return replies.pop(0) if replies else True

    return send, sent, replies


def test_nothing_is_sent_before_nine(evening) -> None:
    send, sent, _replies = evening
    assert asyncio.run(send_daily(at("2026-12-01", 20), NotifySettings(), send))
    assert sent == []


def test_summary_goes_out_once_a_day(evening) -> None:
    send, sent, _replies = evening
    asyncio.run(send_daily(at("2026-12-01", 21), NotifySettings(), send))
    asyncio.run(send_daily(at("2026-12-01", 23), NotifySettings(), send))  # e.g. a restart
    assert len(sent) == 1 and sent[0].startswith("【coco 今日学习】12月1日")
    asyncio.run(send_daily(at("2026-12-02", 21), NotifySettings(), send))
    assert len(sent) == 2


def test_failed_send_is_tried_again(evening) -> None:
    send, sent, replies = evening
    replies.append(False)
    assert not asyncio.run(send_daily(at("2026-12-01", 21), NotifySettings(), send))
    assert asyncio.run(send_daily(at("2026-12-01", 22), NotifySettings(), send))
    assert len(sent) == 2


def test_disabled_and_custom_time(evening) -> None:
    send, sent, _replies = evening
    asyncio.run(send_daily(at("2026-12-01", 22), NotifySettings(enabled=False), send))
    asyncio.run(send_daily(at("2026-12-01", 21), NotifySettings(daily_at="22:00"), send))
    assert sent == []


# -- delivery through the partner ----------------------------------------------
class _Bus:
    def __init__(self) -> None:
        self.messages: list = []

    async def publish_outbound(self, message) -> None:
        self.messages.append(message)


def _partner(monkeypatch, tmp_path: Path, *, running: bool, users: dict) -> _Bus:
    from deeptutor.partners.config import paths
    from deeptutor.services import partners

    bus = _Bus()
    instance = SimpleNamespace(running=running, runner=SimpleNamespace(bus=bus))
    manager = SimpleNamespace(get_partner=lambda pid: instance if pid == "coco" else None)
    monkeypatch.setattr(partners, "get_partner_manager", lambda: manager)
    state = tmp_path / "weixin"
    state.mkdir()
    (state / "account.json").write_text(json.dumps({"context_tokens": users}), encoding="utf-8")
    monkeypatch.setattr(paths, "get_partner_channel_dir", lambda pid, channel: state)
    return bus


def test_sends_to_the_one_wechat_user(monkeypatch, tmp_path: Path) -> None:
    bus = _partner(monkeypatch, tmp_path, running=True, users={"parent@im.wechat": "t"})
    assert asyncio.run(send_via_partner(NotifySettings(), "你好"))
    (message,) = bus.messages
    assert (message.channel, message.chat_id, message.content) == (
        "weixin",
        "parent@im.wechat",
        "你好",
    )


def test_does_not_guess_between_several_users(monkeypatch, tmp_path: Path) -> None:
    bus = _partner(monkeypatch, tmp_path, running=True, users={"a": "t", "b": "t"})
    assert not asyncio.run(send_via_partner(NotifySettings(), "你好"))
    assert asyncio.run(send_via_partner(NotifySettings(chat_id="b"), "你好"))
    assert [m.chat_id for m in bus.messages] == ["b"]


def test_stopped_or_missing_partner_is_not_sent(monkeypatch, tmp_path: Path) -> None:
    _partner(monkeypatch, tmp_path, running=False, users={"a": "t"})
    assert not asyncio.run(send_via_partner(NotifySettings(), "你好"))
    assert not asyncio.run(send_via_partner(NotifySettings(partner_id="other"), "你好"))
