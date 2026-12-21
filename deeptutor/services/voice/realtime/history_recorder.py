"""Persist realtime voice sessions & transcripts into standard DeepTutor chat history."""

from __future__ import annotations

import asyncio
from contextlib import suppress
import logging
import re
from typing import Any

from deeptutor.services.llm.client import LLMClient
from deeptutor.services.llm.config import get_llm_config
from deeptutor.services.model_selection.tasks import TaskKind, task_llm_scope
from deeptutor.services.session import get_session_store

logger = logging.getLogger(__name__)

_SHORT_GREETING_RE = re.compile(
    r"^(你好|您好|嗨|哈喽|喂|在吗|在不在|有人吗|测试|试一下|好了吗|听得到吗|能听到吗|好|好的|嗯|ok|hello|hi|hey)"
    r"[呀啊吗呢吧哦！!。.,，？?\s]*$",
    re.IGNORECASE,
)
_INLINE_LATEX_WRAP_RE = re.compile(r"\\\(([\s\S]*?)\\\)|\\\[([\s\S]*?)\\\]")
_LATEX_SYMBOL_MAP = {
    r"\theta": "θ",
    r"\alpha": "α",
    r"\beta": "β",
    r"\gamma": "γ",
    r"\delta": "δ",
    r"\Delta": "Δ",
    r"\omega": "ω",
    r"\mu": "μ",
    r"\pi": "π",
    r"\sin": "sin",
    r"\cos": "cos",
    r"\tan": "tan",
    r"\times": "×",
    r"\cdot": "·",
    r"\leq": "≤",
    r"\geq": "≥",
    r"\neq": "≠",
}


def clean_voice_transcript_text(text: str) -> str:
    """Normalize raw speech ASR/TTS LaTeX wrappers like ``\\(\\theta\\)`` into readable math."""
    raw = str(text or "")
    if "\\" not in raw:
        return raw.strip()

    def _unwrap(match: re.Match[str]) -> str:
        inner = match.group(1) if match.group(1) is not None else (match.group(2) or "")
        for src, dst in _LATEX_SYMBOL_MAP.items():
            inner = inner.replace(src, dst)
        return inner.strip()

    cleaned = _INLINE_LATEX_WRAP_RE.sub(_unwrap, raw)
    for src, dst in _LATEX_SYMBOL_MAP.items():
        cleaned = cleaned.replace(src, dst)
    return cleaned.strip()


def is_substantive_learner_turn(text: str) -> bool:
    """Return True only when the learner says something beyond a short greeting/check."""
    cleaned = " ".join(str(text or "").split()).strip()
    if not cleaned:
        return False
    if _SHORT_GREETING_RE.match(cleaned):
        return False
    stripped_punct = re.sub(r"[\s，。！？、,.!?…~～]+", "", cleaned)
    return len(stripped_punct) >= 4


def _fallback_title(text: str) -> str:
    cleaned = " ".join(clean_voice_transcript_text(text).split()).strip()
    if not cleaned or not is_substantive_learner_turn(cleaned):
        return "实时语音教学"
    return cleaned[:28] + ("…" if len(cleaned) > 28 else "")


class RealtimeHistoryRecorder:
    """Writes realtime voice turns into the active SQLite/PocketBase session store."""

    def __init__(
        self,
        *,
        session_id: str | None = None,
        workspace_id: str = "",
    ) -> None:
        self.session_id: str | None = str(session_id or "").strip() or None
        self.workspace_id: str = str(workspace_id or "").strip()
        self.created_new: bool = False
        self._title_refined_for_topic: bool = bool(self.session_id)
        self._has_substantive_user_turn: bool = False
        self._substantive_user_text: str = ""
        self._closed: bool = False
        self._bg_tasks: set[asyncio.Task[None]] = set()
        self._lock = asyncio.Lock()

    async def load_recent_context(self, limit: int = 8) -> str:
        """Load recent conversation turns when attaching to an existing chat session."""
        if not self.session_id:
            return ""
        try:
            store = get_session_store()
            session = await store.get_session(self.session_id)
            if session is None:
                self.session_id = None
                return ""
            messages = await store.get_messages(self.session_id)
            recent = [m for m in messages if m.get("role") in {"user", "assistant"}][-limit:]
            if not recent:
                return ""
            lines = []
            for item in recent:
                role_label = "学生" if item.get("role") == "user" else "导师"
                content = str(item.get("content") or "").strip()
                if content:
                    lines.append(f"{role_label}: {content[:300]}")
            return "\n".join(lines)
        except Exception as exc:
            logger.debug("Failed to load recent context for %s: %s", self.session_id, exc)
            return ""

    async def ensure_bound_session(self, first_text: str = "") -> tuple[str, bool]:
        async with self._lock:
            return await self._ensure_bound_unlocked(first_text)

    async def _ensure_bound_unlocked(self, first_text: str = "") -> tuple[str, bool]:
        store = get_session_store()
        if self.session_id:
            existing = await store.get_session(self.session_id)
            if existing is not None:
                return self.session_id, False

        created = await store.create_session(title=_fallback_title(first_text))
        self.session_id = str(created.get("id") or created.get("session_id") or "")
        self.created_new = True
        self._title_refined_for_topic = False
        return self.session_id, True

    async def record_user_turn(
        self,
        content: str,
        *,
        attachments: list[dict[str, Any]] | None = None,
    ) -> tuple[str, bool]:
        cleaned = clean_voice_transcript_text(content)
        if not cleaned and not attachments:
            return self.session_id or "", False
        async with self._lock:
            is_substantive = is_substantive_learner_turn(cleaned) or bool(attachments)
            if is_substantive and not self._has_substantive_user_turn:
                self._has_substantive_user_turn = True
                self._substantive_user_text = cleaned or "图文资料讲题"
            sid, newly_created = await self._ensure_bound_unlocked(
                cleaned if is_substantive else ""
            )
            store = get_session_store()
            if (
                self.created_new
                and not newly_created
                and is_substantive
                and not self._title_refined_for_topic
                and cleaned
            ):
                with suppress(Exception):
                    await store.update_session_title(sid, _fallback_title(cleaned))
            await store.add_message(
                sid,
                "user",
                cleaned or "[发送了媒体资料]",
                capability="chat",
                attachments=attachments or None,
                metadata={"mode": "realtime_voice"},
            )
            return sid, newly_created

    async def record_assistant_turn(
        self,
        content: str,
        *,
        stage_scene_id: str = "",
        layers: dict[str, Any] | None = None,
    ) -> tuple[str, bool]:
        cleaned = clean_voice_transcript_text(content)
        if not cleaned:
            return self.session_id or "", False
        async with self._lock:
            sid, newly_created = await self._ensure_bound_unlocked("")
            store = get_session_store()
            await store.add_message(
                sid,
                "assistant",
                cleaned,
                capability="chat",
                metadata={
                    "mode": "realtime_voice",
                    "stage_scene_id": stage_scene_id,
                    "layers": layers or {},
                },
            )
            should_refine = (
                self.created_new
                and self._has_substantive_user_turn
                and not self._title_refined_for_topic
            )
            if should_refine and not self._closed:
                self._title_refined_for_topic = True
                task = asyncio.create_task(
                    self._maybe_refine_title(sid, self._substantive_user_text, cleaned)
                )
                self._bg_tasks.add(task)
                task.add_done_callback(self._bg_tasks.discard)
            return sid, newly_created

    async def close(self) -> None:
        """Cancel and await any pending background title-refinement tasks."""
        self._closed = True
        pending = [task for task in self._bg_tasks if not task.done()]
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        self._bg_tasks.clear()

    async def _maybe_refine_title(
        self, session_id: str, first_topic_question: str, assistant_snippet: str
    ) -> None:
        with suppress(Exception):
            store = get_session_store()
            topic_q = first_topic_question.strip()
            if not topic_q:
                msgs = await store.get_messages(session_id)
                user_texts = [
                    str(m.get("content") or "").strip()
                    for m in msgs
                    if m.get("role") == "user"
                    and is_substantive_learner_turn(str(m.get("content") or ""))
                ]
                topic_q = user_texts[0] if user_texts else ""
            if not topic_q:
                return
            prompt = (
                f"学生提问：{topic_q[:200]}\n导师讲解：{assistant_snippet[:200]}\n"
                "请提炼这段学科辅导的核心知识点，起一个简洁的中文标题（不超过14个字，严禁出现“你好”“初见”“问好”“导师”等寒暄词，不要引号或标点）。"
            )
            with task_llm_scope(TaskKind.SESSION_TITLE) as scoped_cfg:
                cfg = scoped_cfg or get_llm_config()
                if not str(cfg.model or "").strip():
                    return
                raw = await asyncio.wait_for(
                    LLMClient(cfg, configure_env=False).complete(
                        prompt,
                        system_prompt="只输出精准的学科知识点标题，不超过14个字，不要寒暄词和标点。",
                        max_retries=0,
                    ),
                    timeout=8.0,
                )
                title = " ".join(str(raw or "").strip().strip('"“”《》。，！？').split())[:40]
                if title and not _SHORT_GREETING_RE.match(title):
                    await store.update_session_title(session_id, title)


__all__ = [
    "RealtimeHistoryRecorder",
    "clean_voice_transcript_text",
    "is_substantive_learner_turn",
]
