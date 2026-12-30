"""每日一题的用户作答：对题、批改、写回和去重（A 层）。"""

from __future__ import annotations

import asyncio
from contextlib import closing
from dataclasses import dataclass
import json
import logging
import re
import sqlite3
import time
from typing import Any, Literal

from deeptutor.capabilities.partner.loop import PartnerExtension
from deeptutor.capabilities.partner.scope import require_scope
from deeptutor.capabilities.protocol import PromptBlock
from deeptutor.core.capability_protocol import CapabilityPrerequisiteError
from deeptutor.core.context import UnifiedContext
from deeptutor.core.tool_protocol import BaseTool, ToolDefinition, ToolParameter, ToolResult
from deeptutor.services.companion.daily_question import DailyQuestionPick, load_daily_question
from deeptutor.services.companion.telemetry import record

logger = logging.getLogger(__name__)

_ANSWER_EVENT = "companion.daily_question.answered"
_PENDING_SCAN_LIMIT = 50
_LEDGER_FILE = "daily_answers.sqlite3"
_NOT_AN_ANSWER_REPLY = (
    "这不是对每日一题的作答。不要判分、不要写回；按普通聊天处理。"
    "如果对方像是在答题，可以问对方指的是哪一道题。"
)
_ALREADY_ANSWERED_REPLY = (
    "这道每日一题已经答过了，不要重新判分、写练习记录或掌握度，也不要再记一次作答埋点。"
    "请明确告诉对方这道题已经答过。"
)
_MASTERY_FAILED_REPLY = (
    "这次作答没有记分：掌握度没有写进去。请向对方说明这次没有记分，请稍后再试；现在不要判分或写回。"
)
_SCHEMA = """
CREATE TABLE IF NOT EXISTS daily_answers (
    answer_id TEXT PRIMARY KEY,
    message_id TEXT NOT NULL,
    question_id TEXT NOT NULL,
    source TEXT NOT NULL,
    knowledge_point_id TEXT NOT NULL,
    result TEXT NOT NULL,
    created_at_ms INTEGER NOT NULL
)
"""

# 明显的提问或请求不作为作答。只做兜底；模型只有在确认对方在作答时才应调用工具。
_QUESTION = re.compile(
    r"(怎么|为什么|为何|什么|哪个|哪些|哪一|如何|能否|能不能|可以吗|可不可以|是不是|有没有|"
    r"请问|帮我|给我|讲讲|讲一下|解释|说明一下|不懂|没听懂|不明白|再讲|再说|继续讲|"
    r"换一题|下一题|出题|出个|提醒我|吗|呢)"
    r"|\b(?:what|why|how|which|where|when|who|can you|could you|please|explain|"
    r"help me|another question|next question|tell me|show me|do not understand|"
    r"don't understand)\b",
    re.I,
)

# 只有这些词（可组合）的消息按闲聊处理，不当作答案。
_SOCIAL_WORDS = (
    "谢谢你",
    "谢谢",
    "多谢",
    "感谢",
    "辛苦了",
    "不客气",
    "好的",
    "好吧",
    "好",
    "行",
    "可以",
    "嗯",
    "哦",
    "哈哈",
    "呵呵",
    "笑死",
    "你好",
    "您好",
    "在吗",
    "收到",
    "明白",
    "知道了",
    "了解了",
    "没事",
    "没关系",
    "ok",
    "okay",
    "thanks",
    "thankyou",
    "thx",
    "hi",
    "hello",
    "hey",
    "bye",
    "goodbye",
    "晚安",
    "早安",
    "早上好",
    "晚上好",
    "吃了吗",
    "最近怎么样",
    "我回来了",
    "回来了",
    "再见",
    "拜拜",
    "今天",
    "天气",
    "不错",
    "真",
    "很",
    "挺",
    "冷",
    "热",
    "呀",
    "啊",
    "啦",
    "吧",
    "的",
    "了",
    "我",
    "你",
    "您",
)


@dataclass(frozen=True, slots=True)
class DailyAnswerRecord:
    answer_id: str
    message_id: str
    question_id: str
    source: str
    knowledge_point_id: str
    result: str
    created_at_ms: int


@dataclass(frozen=True, slots=True)
class DailyAnswerOutcome:
    status: str
    reply: str
    result: str = ""
    message_id: str = ""
    question_id: str = ""
    source: str = ""
    knowledge_point_id: str = ""


@dataclass(frozen=True, slots=True)
class _Target:
    message_id: str
    learning_event: dict[str, Any]
    content: str = ""


class DailyAnswerLedger:
    """每个学伴一份的持久化作答记录，按用户消息 event_id 去重。"""

    def __init__(self, partner_id: str) -> None:
        from deeptutor.partners.config.paths import get_partner_dir

        self.path = get_partner_dir(partner_id) / "daily_answer" / _LEDGER_FILE
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as conn:
            conn.execute(_SCHEMA)
            conn.commit()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=30000")
        return conn

    def get(self, answer_id: str) -> DailyAnswerRecord | None:
        if not answer_id:
            return None
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT answer_id,message_id,question_id,source,knowledge_point_id,result,"
                "created_at_ms FROM daily_answers WHERE answer_id=?",
                (answer_id,),
            ).fetchone()
        return _record_from_row(row) if row is not None else None

    def is_answered(self, message_id: str) -> bool:
        if not message_id:
            return False
        with closing(self._connect()) as conn:
            return (
                conn.execute(
                    "SELECT 1 FROM daily_answers WHERE message_id=? LIMIT 1", (message_id,)
                ).fetchone()
                is not None
            )

    def save(self, record_row: DailyAnswerRecord) -> bool:
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                changed = conn.execute(
                    "INSERT OR IGNORE INTO daily_answers"
                    " (answer_id,message_id,question_id,source,knowledge_point_id,result,"
                    "created_at_ms) VALUES (?,?,?,?,?,?,?)",
                    (
                        record_row.answer_id,
                        record_row.message_id,
                        record_row.question_id,
                        record_row.source,
                        record_row.knowledge_point_id,
                        record_row.result,
                        record_row.created_at_ms,
                    ),
                ).rowcount
                conn.commit()
                return bool(changed)
            except Exception:
                conn.rollback()
                raise


def _record_from_row(row: sqlite3.Row) -> DailyAnswerRecord:
    return DailyAnswerRecord(
        answer_id=row["answer_id"],
        message_id=row["message_id"],
        question_id=row["question_id"],
        source=row["source"],
        knowledge_point_id=row["knowledge_point_id"],
        result=row["result"],
        created_at_ms=row["created_at_ms"],
    )


def _daily_event(events: Any) -> dict[str, Any] | None:
    if not isinstance(events, list):
        return None
    for item in reversed(events):
        if isinstance(item, dict) and item.get("kind") == "daily_question":
            return item
    return None


def _normalize_social(text: str) -> str:
    return re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "", (text or "").casefold())


def _is_social(text: str) -> bool:
    remaining = _normalize_social(text)
    if not remaining:
        return True
    words = sorted(_SOCIAL_WORDS, key=len, reverse=True)
    while remaining:
        for word in words:
            if remaining.startswith(word):
                remaining = remaining[len(word) :]
                break
        else:
            return False
    return True


def _looks_like_answer(text: str) -> bool:
    value = (text or "").strip()
    if not value:
        return False
    if value.endswith(("?", "？")):
        return False
    if not re.search(r"[0-9a-z\u4e00-\u9fff]", value, re.I):
        return False
    if _QUESTION.search(value):
        return False
    return not _is_social(value)


# 没有引用时的明确作答信号；剩下的内容仍须能对上这道题。
_ANSWER_PREFIX = re.compile(
    r"^\s*(?:"
    r"我的答案(?:是|为)[:：]?|我的答案[:：]|"
    r"答案(?:是|为)[:：]?|答案[:：]|答[:：]|"
    r"我(?:选择|选)(?:的是|了)?|(?:选择|选)(?:的是|了)?|"
    r"我觉得(?:是)?|我认为(?:是)?|应该(?:是)?|可能(?:是)?|"
    r"(?:my\s+|the\s+)?answer\s+is\s*[:：]?|"
    r"(?:my\s+|the\s+)?answer[:：]|"
    r"i\s+(?:choose|pick|select)|"
    r"i\s+think(?:\s+it(?:'s| is))?"
    r")\s*",
    re.I,
)
_SUFFIX_ANSWER = re.compile(r"(?:是|为|等于|=|＝)\s*([^，,。.!！?？;；\s]+)\s*$")
_LEADING_OPTION = re.compile(
    r"^\s*[\(（\[]?([A-Za-z0-9]{1,4})[\)）\]]?\s*(?:[，,。.:：、;；\-—]|(?=[\u4e00-\u9fff]))"
)
_TRUE_WORDS = frozenset({"true", "t", "对", "正确", "yes", "y", "1"})
_FALSE_WORDS = frozenset({"false", "f", "错", "错误", "no", "n", "0"})


def _fold_answer(text: str) -> str:
    value = str(text or "").strip().rstrip("。.!！,，;；")
    return " ".join(value.upper().split())


def _strip_answer_wrappers(text: str) -> str:
    return re.sub(r"[\s。.!！,，、;；:：\"'“”‘’()（）\[\]【】]+", "", str(text or "")).upper()


def _entry_options(entry: dict[str, Any] | None) -> dict[str, str]:
    raw = (entry or {}).get("options")
    if not raw:
        try:
            raw = json.loads(str((entry or {}).get("options_json") or "{}"))
        except (TypeError, ValueError):
            raw = {}
    if not isinstance(raw, dict):
        return {}
    return {str(key): str(value) for key, value in raw.items()}


def _option_keys(options: dict[str, str]) -> set[str]:
    return {str(key).strip().upper() for key in options if str(key).strip()}


def _matches_answer_shape(
    token: str,
    *,
    kind: str,
    options: dict[str, str],
    keys: set[str],
    expected: str,
) -> bool:
    value = str(token or "").strip()
    if not value:
        return False
    folded = _fold_answer(value)
    bare = _strip_answer_wrappers(value)
    if options:
        if bare and set(bare) <= keys and len(bare) <= len(keys):
            return True
        candidates = {_fold_answer(key) for key in options}
        candidates.update(_fold_answer(text) for text in options.values())
        candidates.update(_fold_answer(f"{key}. {text}") for key, text in options.items())
        candidates.update(_fold_answer(f"{key}) {text}") for key, text in options.items())
        if folded in candidates:
            return True
    if expected and folded == _fold_answer(expected):
        return True
    if kind in {"true_false", "concept"} and not options:
        if folded.casefold() in _TRUE_WORDS | _FALSE_WORDS:
            return True
    if expected:
        from deeptutor.learning.grading import numeric_equivalent

        expected_number = numeric_equivalent(expected, expected)
        if expected_number.comparable and not expected_number.ambiguous:
            candidate_number = numeric_equivalent(value, expected)
            if candidate_number.comparable and not candidate_number.ambiguous:
                return True
    return False


def _is_answer_remainder(
    value: str,
    *,
    kind: str,
    options: dict[str, str],
    keys: set[str],
    expected: str,
) -> bool:
    value = (value or "").strip()
    if not value:
        return False
    if _matches_answer_shape(value, kind=kind, options=options, keys=keys, expected=expected):
        return True
    bare = _strip_answer_wrappers(value)
    if not options and re.fullmatch(r"[A-Z]", bare):
        return True
    if options:
        leading = _LEADING_OPTION.match(value)
        if leading is not None:
            token = leading.group(1).upper()
            if token and set(token) <= keys:
                return True
    return False


def _is_explicit_no_quote_answer(raw: str, entry: dict[str, Any] | None) -> bool:
    """没有引用时，必须出现明确的作答信号，不能只靠「没有问号」。"""
    value = (raw or "").strip()
    if not value:
        return False
    kind = str((entry or {}).get("question_type") or "").strip().casefold()
    options = _entry_options(entry)
    keys = _option_keys(options)
    expected = str((entry or {}).get("correct_answer") or "").strip()
    prefix = _ANSWER_PREFIX.match(value)
    if prefix is not None and _is_answer_remainder(
        value[prefix.end() :],
        kind=kind,
        options=options,
        keys=keys,
        expected=expected,
    ):
        return True
    if _is_answer_remainder(value, kind=kind, options=options, keys=keys, expected=expected):
        return True
    suffix = _SUFFIX_ANSWER.search(value)
    if suffix is not None and _is_answer_remainder(
        suffix.group(1),
        kind=kind,
        options=options,
        keys=keys,
        expected=expected,
    ):
        return True
    return False


def _has_answer_prefix(text: str) -> bool:
    value = (text or "").strip()
    match = _ANSWER_PREFIX.match(value)
    return match is not None and bool(value[match.end() :].strip())


def _no_target_reply(detail: str) -> str:
    return (
        f"未确认这次是每日一题的作答（{detail}）。不要判分、不要写回；按普通聊天处理。"
        "如果对方像是在答题，可以问对方指的是哪一道题，但不要先记分。"
    )


def _resolve_target(
    queue: Any,
    owner_id: str,
    session_key: str,
    quoted_message_id: str,
    ledger: DailyAnswerLedger,
) -> tuple[_Target | None, str]:
    if quoted_message_id:
        message = queue.get_message(owner_id, message_id=quoted_message_id)
        if message is None:
            return None, _no_target_reply("找不到这条消息，或它不属于当前账户")
        delivered = queue.delivered_messages(
            owner_id,
            session_key=session_key,
            message_id=quoted_message_id,
            kind="daily_question",
            limit=1,
        )
        if not delivered:
            return None, _no_target_reply("这条消息不是当前会话里已投递的每日一题")
        event = _daily_event(message.learning_events)
        if event is None or not str(event.get("question_id") or "").strip():
            return None, _no_target_reply("这条消息没有可作答的题目")
        return _Target(message.message_id, event, message.content), ""
    records = queue.delivered_messages(
        owner_id, session_key=session_key, kind="daily_question", limit=_PENDING_SCAN_LIMIT
    )
    for item in records:
        event = _daily_event(item.get("learning_events"))
        if event is None:
            continue
        if not str(event.get("question_id") or "").strip() or event.get("source") == "none":
            # 最近一条每日一题只是「没有数据」的提示，不拿更早的题来批改。
            return None, _no_target_reply("当前会话最近一条每日一题没有可作答的题目")
        if ledger.is_answered(str(item.get("message_id") or "")):
            continue
        return (
            _Target(
                str(item.get("message_id") or ""),
                event,
                str(item.get("content") or ""),
            ),
            "",
        )
    return None, _no_target_reply("当前会话里没有已投递、尚未作答的每日一题")


async def _notebook_entry(question_id: str) -> dict[str, Any] | None:
    if not question_id.startswith("notebook:"):
        return None
    try:
        entry_id = int(question_id.split(":", 1)[1])
    except (IndexError, ValueError):
        return None
    from deeptutor.services.session import get_sqlite_session_store

    try:
        return await get_sqlite_session_store().get_notebook_entry(entry_id)
    except Exception:  # noqa: BLE001
        logger.exception("Failed to read notebook entry %s", entry_id)
        return None


def _reply_for(
    result: str,
    *,
    question_id: str,
    pick: DailyQuestionPick | None,
    entry: dict[str, Any] | None,
) -> str:
    if result == "ungraded":
        if question_id.startswith("journal:"):
            return (
                "这道题来自学习日志，没有标准答案；本次不记分，也不写掌握度。"
                "请根据题目和对方的回答进行讲解或给出参考思路。"
            )
        return (
            "这道题没有可核对的标准答案，或现有规则无法客观判定；本次不记分，也不写掌握度。"
            "请根据题目和对方的回答进行讲解，但不要判定对错分数。"
        )
    label = "正确" if result == "correct" else "错误"
    lines = [f"判分结果：{result}（{label}）。"]
    if pick is not None and pick.question:
        lines.append(f"题目：{pick.question}")
    if entry:
        correct_answer = str(entry.get("correct_answer") or "").strip()
        explanation = str(entry.get("explanation") or "").strip()
        if correct_answer:
            lines.append(f"标准答案：{correct_answer}")
        if explanation:
            lines.append(f"解析：{explanation}")
    lines.append("请先说明对错，再结合题目、标准答案和对方的回答讲解关键步骤；不要只报分数。")
    return "\n".join(lines)


def _fold_choice(text: str) -> str:
    return " ".join(str(text or "").strip().upper().split())


def _option_answer_keys(value: str, *, options: dict[str, str], kind: str) -> set[str]:
    """与 check_answer 的选项解析保持同一口径。"""
    text = str(value or "")
    folded = _fold_choice(text)
    for key, option_text in options.items():
        if folded in {
            _fold_choice(key),
            _fold_choice(option_text),
            _fold_choice(f"{key}. {option_text}"),
            _fold_choice(f"{key}) {option_text}"),
        }:
            return {key}
    parts = {part.strip().upper() for part in re.split(r"[,;，；\s]+", text) if part.strip()}
    if (
        kind in {"multi_choice", "multiple_select"}
        and len(parts) == 1
        and not parts <= options.keys()
    ):
        parts = set(text.strip().upper())
    return parts


def _boolean_value(value: str) -> bool | None:
    text = str(value or "").strip().casefold()
    if text in _TRUE_WORDS:
        return True
    if text in _FALSE_WORDS:
        return False
    return None


def _mastery_answers(entry: dict[str, Any], *, answer_text: str) -> tuple[str, str, str]:
    """把交给 grade_and_record 的答案对齐到 check_answer 的判定口径。"""
    kind = str(entry.get("question_type") or "").strip().casefold()
    options = _entry_options(entry)
    expected_answer = str(entry.get("correct_answer") or "").strip()
    if options:
        expected_keys = _option_answer_keys(expected_answer, options=options, kind=kind)
        if expected_keys:
            user_keys = _option_answer_keys(answer_text, options=options, kind=kind)
            canonical_expected = ",".join(sorted(expected_keys))
            canonical_user = ",".join(sorted(user_keys)) if user_keys else answer_text
            return canonical_user, canonical_expected, "choice"
        return answer_text, expected_answer, "choice"
    if kind in {"true_false", "concept"}:
        expected_bool = _boolean_value(expected_answer)
        if expected_bool is not None:
            user_bool = _boolean_value(answer_text)
            canonical_expected = "true" if expected_bool else "false"
            canonical_user = (
                ("true" if user_bool else "false") if user_bool is not None else answer_text
            )
            return canonical_user, canonical_expected, "choice"
        return answer_text, expected_answer, "choice"
    return answer_text, expected_answer, "short"


async def _write_mastery(
    entry: dict[str, Any], *, answer_text: str, objective_correct: bool
) -> bool | None:
    """写回掌握度。

    None: 没有可用关联或路径/知识点读不到，跳过（练习记录照常完成）。
    True: 写入成功且对错与 check_answer 一致。
    False: 关联可读但写入失败/对错对不上，本次作答不能算完成。
    """
    path_id = str(entry.get("mastery_path_id") or "").strip()
    knowledge_point_id = str(entry.get("knowledge_point_id") or "").strip()
    if not path_id or not knowledge_point_id:
        return None
    question_id = str(entry.get("question_id") or "").strip()
    expected_answer = str(entry.get("correct_answer") or "").strip()
    if not question_id or not expected_answer:
        return None

    def _write() -> bool | None:
        from deeptutor.learning.grading import grade_answer
        from deeptutor.learning.policy import find_knowledge_point
        from deeptutor.learning.service import LearningService
        from deeptutor.learning.storage import LearningStore

        try:
            store = LearningStore()
            progress = store.load(path_id)
            if progress is None or progress.book_id != path_id:
                return None
            knowledge_point, module_id, _ = find_knowledge_point(progress, knowledge_point_id)
            if knowledge_point is None:
                return None
        except Exception:  # noqa: BLE001
            logger.warning(
                "Mastery path is unreadable for question %s on path %s",
                question_id,
                path_id,
                exc_info=True,
            )
            return None

        user_for_mastery, expected_for_mastery, mastery_type = _mastery_answers(
            entry, answer_text=answer_text
        )
        if grade_answer(user_for_mastery, expected_for_mastery, mastery_type) != objective_correct:
            logger.error(
                "Mastery answer normalization does not match check_answer for question %s",
                question_id,
            )
            return False

        try:
            accepted = LearningService(store).grade_and_record(
                progress,
                question_id=question_id,
                knowledge_point_id=knowledge_point_id,
                # module_id 取路径上该知识点所属的 module，不新建 module/知识点。
                module_id=knowledge_point.module_id or module_id,
                user_answer=user_for_mastery,
                expected_answer=expected_for_mastery,
                question_type=mastery_type,
            )
        except Exception:  # noqa: BLE001
            logger.warning(
                "Mastery writeback failed for question %s on path %s",
                question_id,
                path_id,
                exc_info=True,
            )
            return False
        if bool(accepted) != bool(objective_correct):
            logger.error(
                "Mastery grade disagreed with objective grade for question %s", question_id
            )
            return False
        return True

    try:
        return await asyncio.to_thread(_write)
    except Exception:  # noqa: BLE001
        logger.warning(
            "Mastery writeback crashed for question %s on path %s",
            question_id,
            path_id,
            exc_info=True,
        )
        return False


async def _grade_target(
    *,
    answer_id: str,
    question_id: str,
    pick: DailyQuestionPick | None,
    entry: dict[str, Any] | None,
    answer_text: str,
) -> tuple[str | None, str]:
    if not question_id.startswith("notebook:"):
        return "ungraded", _reply_for("ungraded", question_id=question_id, pick=pick, entry=None)

    if entry is None:
        return "ungraded", _reply_for("ungraded", question_id=question_id, pick=pick, entry=None)

    has_answer = bool(str(entry.get("correct_answer") or "").strip())
    if pick is None or not pick.has_standard_answer or not has_answer:
        return "ungraded", _reply_for("ungraded", question_id=question_id, pick=pick, entry=entry)

    from deeptutor.services.practice.answers import check_answer
    from deeptutor.services.practice.storage import PracticeStore, ReviewConflict
    from deeptutor.services.session import get_sqlite_session_store

    verdict = check_answer(entry, answer_text)
    if verdict is None:
        return "ungraded", _reply_for("ungraded", question_id=question_id, pick=pick, entry=entry)

    store = get_sqlite_session_store()
    practice = PracticeStore(store.db_path)
    entry_id = int(entry["id"])
    rating: Literal["good", "again"] = "good" if verdict else "again"
    try:
        if not await asyncio.to_thread(practice.is_visible, entry_id):
            return "ungraded", _reply_for(
                "ungraded", question_id=question_id, pick=pick, entry=entry
            )
        for attempt in range(2):
            state = await asyncio.to_thread(practice.state, entry_id)
            try:
                await asyncio.to_thread(
                    practice.review,
                    entry_id,
                    answer_id,
                    int(state.get("version") or 0),
                    rating,
                    answer_text,
                    self_report=False,
                )
                break
            except ReviewConflict:
                if attempt:
                    raise
    except LookupError:
        return "ungraded", _reply_for("ungraded", question_id=question_id, pick=pick, entry=None)
    except (ReviewConflict, ValueError):
        logger.warning("Daily answer review failed for %s", answer_id, exc_info=True)
        return None, "批改结果没有写入，本次不记分；请稍后再试。"

    result = "correct" if verdict else "incorrect"
    mastery = await _write_mastery(entry, answer_text=answer_text, objective_correct=bool(verdict))
    if mastery is False:
        return None, _MASTERY_FAILED_REPLY
    return result, _reply_for(result, question_id=question_id, pick=pick, entry=entry)


async def _replay(owner_id: str, record_row: DailyAnswerRecord) -> DailyAnswerOutcome:
    from deeptutor.services.companion.module_service import get_scheduler

    pick: DailyQuestionPick | None = None
    if record_row.message_id:
        message = get_scheduler().queue.get_message(owner_id, message_id=record_row.message_id)
        event = _daily_event(message.learning_events) if message is not None else None
        if event is not None:
            pick = load_daily_question(event)
    entry = await _notebook_entry(record_row.question_id)
    reply = _reply_for(
        record_row.result,
        question_id=record_row.question_id,
        pick=pick,
        entry=entry,
    )
    return DailyAnswerOutcome(
        status="answered",
        reply=reply,
        result=record_row.result,
        message_id=record_row.message_id,
        question_id=record_row.question_id,
        source=record_row.source,
        knowledge_point_id=record_row.knowledge_point_id,
    )


async def answer_daily_question(
    *,
    owner_id: str,
    partner_id: str,
    session_key: str,
    answer_id: str,
    user_message: str,
    answer: str = "",
    quoted_message_id: str = "",
) -> DailyAnswerOutcome:
    """确认并批改一次每日一题作答；同一 answer_id 再次进入时直接返回首次结果。"""
    if not owner_id or not partner_id or not session_key or not answer_id:
        return DailyAnswerOutcome(status="error", reply="无法确认当前用户消息，不能批改。")

    ledger = DailyAnswerLedger(partner_id)
    previous = ledger.get(answer_id)
    if previous is not None:
        return await _replay(owner_id, previous)

    from deeptutor.services.companion.module_service import get_scheduler

    target, missing_reply = _resolve_target(
        get_scheduler().queue, owner_id, session_key, quoted_message_id, ledger
    )
    if target is None:
        return DailyAnswerOutcome(status="no_target", reply=missing_reply)

    raw = (user_message or "").strip()
    answer_text = str(answer or "").strip() or raw
    if not _looks_like_answer(raw) or not _looks_like_answer(answer_text):
        return DailyAnswerOutcome(status="not_an_answer", reply=_NOT_AN_ANSWER_REPLY)

    event = target.learning_event
    question_id = str(event.get("question_id") or "")
    source = str(event.get("source") or "")
    knowledge_point_id = str(event.get("knowledge_point_id") or "")
    if quoted_message_id and ledger.is_answered(target.message_id):
        return DailyAnswerOutcome(
            status="already_answered",
            reply=_ALREADY_ANSWERED_REPLY,
            message_id=target.message_id,
            question_id=question_id,
            source=source,
            knowledge_point_id=knowledge_point_id,
        )
    pick = load_daily_question(event)
    entry = await _notebook_entry(question_id)
    if not quoted_message_id:
        if question_id.startswith("journal:"):
            accepted = _has_answer_prefix(raw) or _is_explicit_no_quote_answer(raw, None)
        else:
            accepted = _is_explicit_no_quote_answer(raw, entry)
        if not accepted:
            return DailyAnswerOutcome(status="not_an_answer", reply=_NOT_AN_ANSWER_REPLY)
    result, reply = await _grade_target(
        answer_id=answer_id,
        question_id=question_id,
        pick=pick,
        entry=entry,
        answer_text=answer_text,
    )
    if result is None:
        return DailyAnswerOutcome(
            status="error",
            reply=reply,
            message_id=target.message_id,
            question_id=question_id,
            source=source,
            knowledge_point_id=knowledge_point_id,
        )

    row = DailyAnswerRecord(
        answer_id=answer_id,
        message_id=target.message_id,
        question_id=question_id,
        source=source,
        knowledge_point_id=knowledge_point_id,
        result=result,
        created_at_ms=int(time.time() * 1000),
    )
    if not ledger.save(row):
        existing = ledger.get(answer_id)
        if existing is not None:
            return await _replay(owner_id, existing)
        return DailyAnswerOutcome(
            status="error",
            reply="作答记录写入冲突，本次不记分；请稍后再试。",
            message_id=target.message_id,
            question_id=question_id,
            source=source,
            knowledge_point_id=knowledge_point_id,
        )

    # 埋点只记编号与结果类别；不记用户原文、题目原文、答案或标准答案。
    record(
        _ANSWER_EVENT,
        partner_id,
        {
            "answer_id": answer_id,
            "message_id": target.message_id,
            "question_id": question_id,
            "source": source,
            "knowledge_point_id": knowledge_point_id,
            "result": result,
        },
    )
    return DailyAnswerOutcome(
        status="answered",
        reply=reply,
        result=result,
        message_id=target.message_id,
        question_id=question_id,
        source=source,
        knowledge_point_id=knowledge_point_id,
    )


class AnswerDailyQuestionTool(BaseTool):
    def get_definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="answer_daily_question",
            description=(
                "Grade and record the learner's answer to the daily question they are "
                "answering in this conversation. The server resolves the quoted daily "
                "question or the latest delivered unanswered one. Call only when the "
                "learner is answering that question; do not call for chit-chat, further "
                "questions, or when you cannot tell which question they mean."
            ),
            parameters=[
                ToolParameter(
                    name="answer",
                    type="string",
                    description=(
                        "The answer the learner gave (for example an option letter, a "
                        "number, or a short answer), copied from their message."
                    ),
                    required=True,
                )
            ],
        )

    async def execute(self, **kwargs: Any) -> ToolResult:
        context = kwargs.get("_partner_context")
        if not isinstance(context, UnifiedContext):
            return ToolResult(success=False, content="A verified partner conversation is required.")
        try:
            scope = require_scope(context)
        except CapabilityPrerequisiteError:
            return ToolResult(success=False, content="A verified partner conversation is required.")
        if scope.proactive is not None:
            return ToolResult(success=False, content="作答工具只能在用户对话轮使用。")
        if not scope.user_inputs:
            return ToolResult(success=False, content="无法确认当前用户消息，不能批改。")
        current = scope.user_inputs[-1]
        event_id = str(getattr(current, "event_id", "") or "")
        user_message = str(getattr(current, "prompt", "") or context.user_message or "")
        quoted_message_id = str(context.extension("partner").get("quoted_message_id") or "").strip()
        try:
            outcome = await answer_daily_question(
                owner_id=scope.owner_id,
                partner_id=scope.partner_id,
                session_key=scope.session_key,
                answer_id=event_id,
                user_message=user_message,
                answer=str(kwargs.get("answer") or ""),
                quoted_message_id=quoted_message_id,
            )
        except Exception:  # noqa: BLE001
            logger.exception("Daily answer failed for event %s", event_id)
            return ToolResult(
                success=False,
                content="批改暂时不可用，本次不记分；请稍后再试。",
                metadata={"daily_question_answer": {"status": "error", "result": ""}},
            )
        return ToolResult(
            success=outcome.status == "answered",
            content=outcome.reply,
            metadata={
                "daily_question_answer": {
                    "status": outcome.status,
                    "result": outcome.result,
                    "message_id": outcome.message_id,
                    "question_id": outcome.question_id,
                }
            },
        )


class PartnerDailyAnswerExtension(PartnerExtension):
    name = "partner_daily_answer"
    owned_tools = ("answer_daily_question",)

    def is_active(self, context: UnifiedContext) -> bool:
        if not super().is_active(context):
            return False
        scope = context.extension("partner")["scope"]
        return scope.proactive is None

    def system_block(
        self, context: UnifiedContext, *, language: str, prompts: dict[str, Any]
    ) -> PromptBlock:
        return PromptBlock("partner_daily_answer", prompts["daily_answer"])

    def augment_kwargs(
        self, tool_name: str, kwargs: dict[str, Any], context: UnifiedContext
    ) -> dict[str, Any]:
        if tool_name == "answer_daily_question":
            return {**kwargs, "_partner_context": context}
        return kwargs


__all__ = [
    "AnswerDailyQuestionTool",
    "DailyAnswerLedger",
    "DailyAnswerOutcome",
    "DailyAnswerRecord",
    "PartnerDailyAnswerExtension",
    "answer_daily_question",
]
