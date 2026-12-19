"""Data-driven speech arbiter and commentary queue for multi-model realtime voice."""

from __future__ import annotations

import asyncio
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import dataclass, field
from enum import StrEnum
import re
import time
from typing import Literal

FillerStrategy = Literal["model_native", "harness_filler", "none"]
ResultSchedulingStrategy = Literal["native_scheduling", "harness_decides"]
SilentContextStrategy = Literal["native_silent", "buffer_until_next_turn"]
TurnIdleSignal = Literal["turn_complete", "interaction_status_idle"]


@dataclass(frozen=True, slots=True)
class ModelTraits:
    """Declarative capability dimensions for a realtime voice model profile.

    Harness core logic inspects these dimensions rather than model names.
    """

    name: str = "generic"
    filler_strategy: FillerStrategy = "harness_filler"
    result_scheduling: ResultSchedulingStrategy = "native_scheduling"
    silent_context: SilentContextStrategy = "native_silent"
    turn_idle_signal: TurnIdleSignal = "turn_complete"
    filler_delay_s: float = 4.8
    answer_wait_s: float = 7.5
    handoff_hint_delay_s: float = 9.0


class DialoguePhase(StrEnum):
    """Explicit teaching dialogue phase managed by the Harness arbiter."""

    TEACHING = "teaching"
    BUILDING = "building"
    AWAITING_ANSWER = "awaiting_answer"
    AWAITING_HANDOFF = "awaiting_handoff"


class TeachStage(StrEnum):
    """Macro three-stage learning loop: Explain -> Practice -> Teach Others."""

    EXPLAIN = "explain"
    PRACTICE = "practice"
    TEACH_OTHERS = "teach_others"


class MicroCheckStep(StrEnum):
    """Micro check cadence inside Explain/Practice: Ask -> Hint L1/L2 -> Explain."""

    IDLE = "idle"
    ASK = "ask"
    HINT_L1 = "hint_l1"
    HINT_L2 = "hint_l2"
    DIRECT_EXPLAIN = "direct_explain"


_QUESTION_TAIL_RE = re.compile(
    r"(?:[？?]|(?:吗|呢|对不对|是不是|对吧|行不行|好不好|可以吗|多少|几个|哪[里个些种]|为什么|怎么[样变]|谁会更大))[。！!….\s\"”’）)]*$"
)


def looks_like_question(text: str) -> bool:
    """Return True when the tutor's utterance ends by posing a question to the learner."""
    cleaned = str(text or "").strip()
    if not cleaned:
        return False
    return bool(_QUESTION_TAIL_RE.search(cleaned))


@dataclass(slots=True)
class CommentaryItem:
    """Single queued narration / feedback prompt waiting for a natural speaking gap."""

    key: str
    text: str
    priority: int = 0
    created_ts: float = field(default_factory=time.monotonic)
    grace_s: float = 0.25
    require_silence_since: float | None = None
    consume_budget: bool = True
    respect_question_wait: bool = True


class CommentaryQueue:
    """Speech arbiter that coalesces background updates and protects learner thinking time.

    - Rapid updates with the same ``key`` (e.g. slider drags) overwrite earlier stale values.
    - Waits for ``grace_s`` + ``not is_busy()`` before triggering a spoken turn.
    - Never self-answers: drops ``require_silence_since`` nudges during ``AWAITING_ANSWER``
      and defers background completions until the learner replies or ``answer_wait_s`` elapses.
    - Provides one-shot ``BUILDING`` filler (only when ``traits.filler_strategy == 'harness_filler'``)
      and one-shot ``AWAITING_HANDOFF`` spoken scaffold after ``handoff_hint_delay_s``.
    - If the learner starts speaking before delivery, pending items downgrade to silent
      context (``deliver_silent``) so the AI never talks over the learner.
    """

    def __init__(
        self,
        *,
        is_busy: Callable[[], bool],
        deliver_spoken: Callable[[str], Awaitable[None]],
        deliver_silent: Callable[[str], Awaitable[None]] | None = None,
        max_wait_s: float = 12.0,
        max_auto_flushes_per_user_turn: int = 2,
        traits: ModelTraits | None = None,
    ) -> None:
        self._is_busy = is_busy
        self._deliver_spoken = deliver_spoken
        self._deliver_silent = deliver_silent
        self.max_wait_s = max_wait_s
        self.max_auto_flushes_per_user_turn = max_auto_flushes_per_user_turn
        self.traits: ModelTraits = traits or ModelTraits()

        self._items: OrderedDict[str, CommentaryItem] = OrderedDict()
        self._drain_task: asyncio.Task[None] | None = None
        self._filler_task: asyncio.Task[None] | None = None
        self._handoff_task: asyncio.Task[None] | None = None
        self._closed = False
        self.phase: DialoguePhase = DialoguePhase.TEACHING
        self.teach_stage: TeachStage = TeachStage.EXPLAIN
        self.micro_step: MicroCheckStep = MicroCheckStep.IDLE
        self.micro_hint_level: int = 0
        self.micro_question: str = ""
        self.question_asked_ts: float = 0.0
        self.last_model_output_ts: float = 0.0
        self.last_user_speech_ts: float = 0.0
        self._auto_flushes_since_user: int = 0
        self._handoff_hint_emitted: bool = False
        self._building_filler_emitted: bool = False

    @property
    def pending_count(self) -> int:
        return len(self._items)

    def in_question_wait_window(self, now: float | None = None) -> bool:
        """True if tutor recently asked a question and learner hasn't answered yet."""
        if self.phase != DialoguePhase.AWAITING_ANSWER:
            return False
        if self.last_user_speech_ts > self.question_asked_ts:
            return False
        cur = time.monotonic() if now is None else now
        anchor = max(self.question_asked_ts, self.last_model_output_ts)
        return (cur - anchor) < self.traits.answer_wait_s

    def note_assistant_utterance(self, text: str) -> None:
        """Inspect completed assistant text to protect learner answer time."""
        if looks_like_question(text):
            if self.phase != DialoguePhase.AWAITING_HANDOFF:
                self.phase = DialoguePhase.AWAITING_ANSWER
            self.question_asked_ts = time.monotonic()
            # Drop stale "you forgot to speak" nudges immediately when tutor just asked a question
            for k in list(self._items.keys()):
                if self._items[k].require_silence_since is not None:
                    self._items.pop(k, None)

    def enter_building(self, topic: str) -> None:
        """Track slow stage build and optionally schedule a single harness filler."""
        self.phase = DialoguePhase.BUILDING
        self._building_filler_emitted = False
        self._cancel_filler()
        if self.traits.filler_strategy != "harness_filler" or self._closed:
            return
        delay_s = max(0.5, float(self.traits.filler_delay_s))

        async def _wait_and_fill() -> None:
            try:
                await asyncio.sleep(delay_s)
                if (
                    self._closed
                    or self.phase != DialoguePhase.BUILDING
                    or self._building_filler_emitted
                ):
                    return
                # Wait briefly if teacher or learner is currently talking
                for _ in range(15):
                    if self._closed or self.phase != DialoguePhase.BUILDING:
                        return
                    if not self._is_busy():
                        break
                    await asyncio.sleep(0.3)
                if (
                    self._closed
                    or self.phase != DialoguePhase.BUILDING
                    or self._building_filler_emitted
                    or self.in_question_wait_window()
                ):
                    return
                if (time.monotonic() - self.last_model_output_ts) < max(1.5, delay_s * 0.65):
                    return
                if (time.monotonic() - self.last_user_speech_ts) < 2.5:
                    return
                self._building_filler_emitted = True
                await self._deliver_spoken(
                    f"[系统提示：互动白板《{topic}》还在后台生成，请先用一两句生活直觉或轻松热身问题和学生互动铺垫，不要假装白板已经画好。]"
                )
            except asyncio.CancelledError:
                return

        self._filler_task = asyncio.create_task(_wait_and_fill())

    def exit_building(self) -> None:
        self._cancel_filler()
        if self.phase == DialoguePhase.BUILDING:
            self.phase = DialoguePhase.TEACHING

    def set_teach_stage(self, stage: TeachStage) -> None:
        """Switch macro learning stage (explain -> practice -> teach_others)."""
        self.teach_stage = stage
        self.micro_step = MicroCheckStep.IDLE
        self.micro_hint_level = 0
        self.micro_question = ""

    def begin_micro_ask(self, prompt: str = "") -> None:
        """Enter ``ASK`` phase and drop stale nudges so the tutor never self-answers."""
        self.phase = DialoguePhase.AWAITING_ANSWER
        self.micro_step = MicroCheckStep.ASK
        self.micro_hint_level = 0
        self.micro_question = str(prompt or "").strip()
        self.question_asked_ts = time.monotonic()
        for k in list(self._items.keys()):
            if self._items[k].require_silence_since is not None:
                self._items.pop(k, None)

    def advance_micro_check(self, hint_text: str | None = None) -> tuple[MicroCheckStep, str]:
        """Advance ``ASK -> HINT_L1 -> HINT_L2 -> DIRECT_EXPLAIN`` with spoken guidance."""
        ref = f"（参考：{hint_text.strip()}）" if hint_text and hint_text.strip() else ""
        if self.micro_step in {MicroCheckStep.IDLE, MicroCheckStep.ASK}:
            self.micro_step = MicroCheckStep.HINT_L1
            self.micro_hint_level = 1
            self.phase = DialoguePhase.AWAITING_ANSWER
            self.question_asked_ts = time.monotonic()
            return (
                self.micro_step,
                f"[教学节拍：再提示 L1] 学生暂时卡住，请亲口给一个方向性小提示{ref}，不露最终答案，说完停下来等学生想。",
            )
        if self.micro_step == MicroCheckStep.HINT_L1:
            self.micro_step = MicroCheckStep.HINT_L2
            self.micro_hint_level = 2
            self.phase = DialoguePhase.AWAITING_ANSWER
            self.question_asked_ts = time.monotonic()
            return (
                self.micro_step,
                f"[教学节拍：再提示 L2] 学生仍未想起来，请结合白板位置亲口缩小范围给线索{ref}，仍保留最后一步给学生说。",
            )
        self.micro_step = MicroCheckStep.DIRECT_EXPLAIN
        self.phase = DialoguePhase.TEACHING
        return (
            self.micro_step,
            "[教学节拍：再解答] 两级提示后仍答不出，请干脆用大白话配合图示直接讲清答案与因果，把该点记为疑似卡点（suspected-blocker），并询问是否开学习分支深挖。",
        )

    def resolve_micro_check(self, outcome: str = "passed") -> dict[str, object]:
        """Close the active micro-check and return timeline-ready evidence metadata."""
        evidence = {
            "stage": self.teach_stage.value,
            "outcome": str(outcome or "passed"),
            "question": self.micro_question,
            "hints_used": self.micro_hint_level,
            "final_step": self.micro_step.value,
        }
        self.micro_step = MicroCheckStep.IDLE
        self.micro_hint_level = 0
        self.micro_question = ""
        if self.phase == DialoguePhase.AWAITING_ANSWER:
            self.phase = DialoguePhase.TEACHING
        return evidence

    def enter_handoff(
        self,
        *,
        hint_supplier: Callable[[], Awaitable[str | None]],
        delay_s: float | None = None,
        max_spoken_hints: int = 1,
    ) -> None:
        """Enter ``AWAITING_HANDOFF`` and deliver spoken progressive L1/L2 hints."""
        self.phase = DialoguePhase.AWAITING_HANDOFF
        self._handoff_hint_emitted = False
        self._cancel_handoff()
        if self._closed:
            return
        wait_s = max(
            0.2, float(delay_s if delay_s is not None else self.traits.handoff_hint_delay_s)
        )
        max_hints = max(1, min(2, int(max_spoken_hints)))

        async def _wait_handoff() -> None:
            try:
                idle_settle = 0.0 if wait_s < 1.0 else 0.4
                for level in range(1, max_hints + 1):
                    for _ in range(240):
                        if self._closed or self.phase != DialoguePhase.AWAITING_HANDOFF:
                            return
                        if not self._is_busy() and (
                            idle_settle <= 0.0
                            or (time.monotonic() - self.last_model_output_ts) >= idle_settle
                        ):
                            break
                        await asyncio.sleep(0.25)
                    if self._closed or self.phase != DialoguePhase.AWAITING_HANDOFF:
                        return
                    entered_idle_ts = time.monotonic()
                    await asyncio.sleep(wait_s)
                    if (
                        self._closed
                        or self.phase != DialoguePhase.AWAITING_HANDOFF
                        or self._is_busy()
                        or self.last_user_speech_ts > entered_idle_ts
                    ):
                        return
                    self._handoff_hint_emitted = True
                    hint = await hint_supplier()
                    cue = (
                        f"给一个 L{level} 小启发"
                        if level == 1
                        else f"再给一个 L{level} 更具体的线索提示并指明白板观察处"
                    )
                    nudge = (
                        f"[系统提示：学生沉默思考了一会儿还没动手。请用一句非常温和、不催促的话{cue}"
                        f"{f'（参考：{hint}）' if hint else ''}，绝不要直接替他做完或说出最终答案。]"
                    )
                    await self._deliver_spoken(nudge)
            except asyncio.CancelledError:
                return

        self._handoff_task = asyncio.create_task(_wait_handoff())

    def discard(self, key: str) -> None:
        """Drop a queued commentary item by key if still pending."""
        self._items.pop(key, None)

    def mark_ui_interaction(self) -> None:
        """Learner interacted with the whiteboard; clear waiting/handoff timers."""
        self._cancel_handoff()
        if self.phase in {DialoguePhase.AWAITING_HANDOFF, DialoguePhase.AWAITING_ANSWER}:
            self.phase = DialoguePhase.TEACHING

    def mark_model_output(self) -> None:
        self.last_model_output_ts = time.monotonic()

    def mark_user_speech(self) -> list[CommentaryItem]:
        """Record learner speech, cancel pending spoken flush, and return drained items."""
        self.last_user_speech_ts = time.monotonic()
        self._auto_flushes_since_user = 0
        self._cancel_handoff()
        if self.phase in {DialoguePhase.AWAITING_ANSWER, DialoguePhase.AWAITING_HANDOFF}:
            self.phase = DialoguePhase.TEACHING
        self._cancel_drain()
        if not self._items:
            return []
        drained = list(self._items.values())
        self._items.clear()
        return drained

    async def on_user_speech(self) -> None:
        """Downgrade any queued commentary to silent context when learner speaks first."""
        drained = self.mark_user_speech()
        if not drained or self._deliver_silent is None or self._closed:
            return
        contextual = [it.text for it in drained if it.require_silence_since is None]
        if contextual:
            with suppress(Exception):
                await self._deliver_silent("\n".join(contextual[:2]))

    def reset_user_turn(self) -> None:
        """Reset auto-flush budget on explicit user text/UI/barge-in."""
        self.last_user_speech_ts = time.monotonic()
        self._auto_flushes_since_user = 0
        self._cancel_handoff()
        if self.phase in {DialoguePhase.AWAITING_ANSWER, DialoguePhase.AWAITING_HANDOFF}:
            self.phase = DialoguePhase.TEACHING
        self._cancel_drain()
        self._items.clear()

    def enqueue(
        self,
        key: str,
        text: str,
        *,
        priority: int = 0,
        grace_s: float = 0.25,
        require_silence_since: float | None = None,
        consume_budget: bool = True,
        respect_question_wait: bool = True,
    ) -> None:
        if self._closed or not text.strip():
            return
        # Never schedule a pure "you forgot to speak" nudge right after tutor asked a question
        if (
            respect_question_wait
            and require_silence_since is not None
            and self.in_question_wait_window()
        ):
            return
        clean_key = str(key or "default").strip() or "default"
        if clean_key in self._items:
            del self._items[clean_key]
        self._items[clean_key] = CommentaryItem(
            key=clean_key,
            text=text.strip(),
            priority=priority,
            grace_s=max(0.02, float(grace_s)),
            require_silence_since=require_silence_since,
            consume_budget=consume_budget,
            respect_question_wait=respect_question_wait,
        )
        self._ensure_drain()

    def _cancel_drain(self) -> None:
        if self._drain_task is not None and not self._drain_task.done():
            self._drain_task.cancel()
        self._drain_task = None

    def _cancel_filler(self) -> None:
        if self._filler_task is not None and not self._filler_task.done():
            self._filler_task.cancel()
        self._filler_task = None

    def _cancel_handoff(self) -> None:
        if self._handoff_task is not None and not self._handoff_task.done():
            self._handoff_task.cancel()
        self._handoff_task = None

    def _ensure_drain(self) -> None:
        if self._drain_task is not None and not self._drain_task.done():
            return
        self._drain_task = asyncio.create_task(self._drain_loop())

    async def _drain_loop(self) -> None:
        try:
            while not self._closed and self._items:
                now = time.monotonic()
                soonest_ready = min(it.created_ts + it.grace_s for it in self._items.values())
                wait_s = soonest_ready - now
                if wait_s > 0:
                    await asyncio.sleep(wait_s)

                if self._closed or not self._items:
                    return

                to_drop: list[str] = []
                for k, it in self._items.items():
                    if self.last_user_speech_ts > it.created_ts:
                        to_drop.append(k)
                        continue
                    if (
                        it.require_silence_since is not None
                        and self.last_model_output_ts > it.require_silence_since
                    ):
                        to_drop.append(k)
                        continue
                    if (
                        it.respect_question_wait
                        and it.require_silence_since is not None
                        and self.in_question_wait_window()
                    ):
                        to_drop.append(k)
                for k in to_drop:
                    self._items.pop(k, None)
                if not self._items:
                    return

                oldest_ts = min(it.created_ts for it in self._items.values())
                if self._is_busy():
                    if time.monotonic() - oldest_ts > self.max_wait_s:
                        self._items.clear()
                        return
                    await asyncio.sleep(0.2)
                    continue

                # If tutor just posed a question, hold non-urgent background arrivals briefly
                # so we don't steal the learner's thinking window.
                if self.in_question_wait_window() and all(
                    it.respect_question_wait for it in self._items.values()
                ):
                    await asyncio.sleep(0.25)
                    continue

                now = time.monotonic()
                ready_items: list[CommentaryItem] = []
                for k in list(self._items.keys()):
                    it = self._items[k]
                    if self.last_user_speech_ts > it.created_ts:
                        self._items.pop(k, None)
                        continue
                    if (
                        it.require_silence_since is not None
                        and self.last_model_output_ts > it.require_silence_since
                    ):
                        self._items.pop(k, None)
                        continue
                    if now >= it.created_ts + it.grace_s:
                        ready_items.append(self._items.pop(k))

                if not ready_items:
                    await asyncio.sleep(0.05)
                    continue

                needs_budget = any(it.consume_budget for it in ready_items)
                if (
                    needs_budget
                    and self._auto_flushes_since_user >= self.max_auto_flushes_per_user_turn
                ):
                    return

                ready_items.sort(key=lambda x: (-x.priority, x.created_ts))
                combined = "\n".join(it.text for it in ready_items[:2])
                if needs_budget:
                    self._auto_flushes_since_user += 1
                await self._deliver_spoken(combined)
                return
        except asyncio.CancelledError:
            return

    async def close(self) -> None:
        self._closed = True
        self._items.clear()
        for task in (self._drain_task, self._filler_task, self._handoff_task):
            if task is not None and not task.done():
                task.cancel()
                with suppress(asyncio.CancelledError, Exception):
                    await task
        self._drain_task = None
        self._filler_task = None
        self._handoff_task = None


__all__ = [
    "CommentaryItem",
    "CommentaryQueue",
    "DialoguePhase",
    "FillerStrategy",
    "MicroCheckStep",
    "ModelTraits",
    "ResultSchedulingStrategy",
    "SilentContextStrategy",
    "TeachStage",
    "TurnIdleSignal",
    "looks_like_question",
]
