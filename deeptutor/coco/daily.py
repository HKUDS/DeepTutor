"""What a learner did on one day, and the WeChat messages sent to the parent.

Everything here is read from the learning records and written as plain text;
no LLM is involved, so the parent never gets an invented number.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from zoneinfo import ZoneInfo

from deeptutor.coco.homework import HomeworkStore, day_line
from deeptutor.coco.points import earned_points
from deeptutor.coco.progress import (
    WATCHED_AT,
    LearnerDatabases,
    read_lessons,
    read_messages,
    read_practice,
)
from deeptutor.coco.store import CocoStore, Redemption, read_video_days

QUESTION_CLIP = 30
WRONG_SHOWN = 3


@dataclass(frozen=True)
class DayReport:
    day: date
    videos: tuple[tuple[str, float], ...]  # (title, furthest fraction watched that day)
    practiced: int
    right: int
    wrong_questions: tuple[str, ...]
    asked: int

    @property
    def studied(self) -> bool:
        return bool(self.videos or self.practiced or self.asked)


@dataclass(frozen=True)
class Balance:
    points: int
    pending: int  # redemptions waiting for the parent


def _on(day: date, moment: float, zone: ZoneInfo) -> bool:
    return datetime.fromtimestamp(moment, zone).date() == day


def _clip(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= QUESTION_CLIP else text[: QUESTION_CLIP - 1] + "…"


def day_report(databases: LearnerDatabases, day: date, zone: ZoneInfo) -> DayReport:
    lessons, _sessions = read_lessons(databases.catalog)
    titles = {ep.material_id: ep.title for lesson in lessons for ep in lesson.episodes}
    videos = tuple(
        (titles.get(material_id) or "一个视频", fraction)
        for material_id, fraction in read_video_days(databases.coco, day.isoformat()).items()
    )
    practiced = right = 0
    wrong: list[str] = []
    for entry in read_practice(databases.chat):
        reviews = [review for review in entry.reviews if _on(day, review.at, zone)]
        if not reviews:
            continue
        practiced += 1
        if any(review.correct for review in reviews):
            right += 1
        elif any(review.wrong for review in reviews):
            wrong.append(_clip(entry.question))
    asked = sum(1 for message in read_messages(databases.chat, None) if _on(day, message.at, zone))
    return DayReport(day, videos, practiced, right, tuple(wrong), asked)


def balance_of(databases: LearnerDatabases, zone: ZoneInfo) -> Balance:
    earned = earned_points(databases, zone)["total"]
    if databases.coco is None:
        return Balance(earned, 0)
    store = CocoStore(databases.coco)
    pending = sum(1 for row in store.redemptions() if row.status == "pending")
    return Balance(earned - store.spent(), pending)


def _day_label(day: date) -> str:
    return f"{day.month}月{day.day}日"


def _video_line(title: str, fraction: float) -> str:
    return (
        f"「{title}」看完"
        if fraction >= WATCHED_AT
        else f"「{title}」看到 {round(fraction * 100)}%"
    )


def _balance_line(balance: Balance) -> str:
    line = f"⭐ 积分：现在 {balance.points} 分"
    if balance.pending:
        line += f"（有 {balance.pending} 个奖励等你兑现）"
    return line


def summary_text(name: str, report: DayReport, balance: Balance, homework: str = "") -> str:
    lines = [f"【{name} 今日学习】{_day_label(report.day)}"]
    if homework:
        lines.append(f"📌 作业：{homework}")
    if report.videos:
        shown = "；".join(_video_line(title, fraction) for title, fraction in report.videos)
        lines.append(f"📺 视频 {len(report.videos)} 集：{shown}")
    if report.practiced:
        wrong = len(report.wrong_questions)
        lines.append(f"✏️ 练习：做了 {report.practiced} 题，对 {report.right} 题，错 {wrong} 题")
        for question in report.wrong_questions[:WRONG_SHOWN]:
            lines.append(f"   错题：{question}")
        if wrong > WRONG_SHOWN:
            lines.append(f"   还有 {wrong - WRONG_SHOWN} 道错题，在「学习进度」页查看")
    if report.asked:
        lines.append(f"💬 问 AI 老师 {report.asked} 次")
    lines.append(_balance_line(balance))
    return "\n".join(lines)


def idle_text(name: str, day: date, balance: Balance, homework: str = "") -> str:
    lines = [
        f"【{name} 学习提醒】{_day_label(day)}",
        f"{name} 今天还没有学习记录（没看视频、没做练习、没问 AI 老师）。",
    ]
    if homework:
        lines.append(f"📌 作业：{homework}")
    return "\n".join([*lines, _balance_line(balance)])


def redemption_text(name: str, redemption: Redemption) -> str:
    return (
        f"【{name} 兑换奖励】{name} 用 {redemption.cost} 分换了「{redemption.title}」。\n"
        "兑现后请在「学习进度」页点「已兑现」；不同意的话点「退回积分」。"
    )


@dataclass(frozen=True)
class Notice:
    """A message for the parent: plain text, plus one value per line of the
    WeChat template when the message has a fixed shape (the evening summary)."""

    text: str
    fields: tuple[tuple[str, str], ...] = ()


#: Keys of the evening template, in the order its lines appear.
DAILY_FIELDS = ("who", "homework", "video", "practice", "wrong", "ask", "points")


def _points_value(balance: Balance) -> str:
    value = f"现在 {balance.points} 分"
    if balance.pending:
        value += f"（有 {balance.pending} 个奖励等你兑现）"
    return value


def summary_fields(
    name: str, report: DayReport, balance: Balance, homework: str = ""
) -> tuple[tuple[str, str], ...]:
    wrong = report.wrong_questions
    shown = "；".join(wrong[:WRONG_SHOWN])
    if len(wrong) > WRONG_SHOWN:
        shown += f"（还有 {len(wrong) - WRONG_SHOWN} 道）"
    videos = "；".join(_video_line(title, fraction) for title, fraction in report.videos)
    values = (
        f"{name} {_day_label(report.day)}",
        homework or "无",
        f"{len(report.videos)} 集：{videos}" if report.videos else "没看",
        f"做了 {report.practiced} 题，对 {report.right} 题，错 {len(wrong)} 题"
        if report.practiced
        else "没做",
        shown or "无",
        f"{report.asked} 次" if report.asked else "没问",
        _points_value(balance),
    )
    return tuple(zip(DAILY_FIELDS, values, strict=True))


def idle_fields(
    name: str, day: date, balance: Balance, homework: str = ""
) -> tuple[tuple[str, str], ...]:
    values = (
        f"{name} {_day_label(day)}（今天还没有学习记录）",
        homework or "无",
        "没看",
        "没做",
        "无",
        "没问",
        _points_value(balance),
    )
    return tuple(zip(DAILY_FIELDS, values, strict=True))


def daily_notice(name: str, databases: LearnerDatabases, day: date, zone: ZoneInfo) -> Notice:
    """The evening message: a summary if she studied, else a gentle reminder."""
    report = day_report(databases, day, zone)
    balance = balance_of(databases, zone)
    homework = _homework(databases, day, zone)
    if report.studied:
        return Notice(
            summary_text(name, report, balance, homework),
            summary_fields(name, report, balance, homework),
        )
    return Notice(
        idle_text(name, day, balance, homework), idle_fields(name, day, balance, homework)
    )


def _homework(databases: LearnerDatabases, day: date, zone: ZoneInfo) -> str:
    if databases.coco is None or not databases.coco.exists():
        return ""
    return day_line(HomeworkStore(databases.coco), read_practice(databases.chat), day, zone)


def daily_text(name: str, databases: LearnerDatabases, day: date, zone: ZoneInfo) -> str:
    return daily_notice(name, databases, day, zone).text
