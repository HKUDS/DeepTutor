"""Targeted unit tests for Explain -> Practice -> Teach Others and Ask/Hint/Explain ladder."""

from __future__ import annotations

import asyncio

from deeptutor.services.voice.realtime.adapters.gemini_live import _TEACHING_STYLE_GUIDANCE
from deeptutor.services.voice.realtime.commentary import (
    CommentaryQueue,
    DialoguePhase,
    MicroCheckStep,
    TeachStage,
)


def test_micro_check_ask_hint_explain_ladder() -> None:
    spoken: list[str] = []

    async def _deliver(text: str) -> None:
        spoken.append(text)

    async def _run() -> None:
        q = CommentaryQueue(is_busy=lambda: False, deliver_spoken=_deliver)
        q.set_teach_stage(TeachStage.EXPLAIN)
        # Queue a stale silence nudge; begin_micro_ask must drop it immediately.
        q.enqueue("nudge", "你怎么不说话", require_silence_since=0.0)
        q.begin_micro_ask("中性碳原子有几个核外电子？")
        assert q.phase == DialoguePhase.AWAITING_ANSWER
        assert q.micro_step == MicroCheckStep.ASK
        assert q.pending_count == 0

        step1, msg1 = q.advance_micro_check("看质子数")
        assert step1 == MicroCheckStep.HINT_L1
        assert "L1" in msg1 and "看质子数" in msg1

        step2, msg2 = q.advance_micro_check("质子数=6")
        assert step2 == MicroCheckStep.HINT_L2
        assert "L2" in msg2 and "白板" in msg2

        step3, msg3 = q.advance_micro_check()
        assert step3 == MicroCheckStep.DIRECT_EXPLAIN
        assert "suspected-blocker" in msg3 and "分支" in msg3

        ev = q.resolve_micro_check("explained")
        assert ev["stage"] == "explain"
        assert ev["hints_used"] == 2
        assert ev["outcome"] == "explained"
        assert q.micro_step == MicroCheckStep.IDLE
        await q.close()

    asyncio.run(_run())


def test_handoff_delivers_l1_and_l2_spoken_hints() -> None:
    spoken: list[str] = []
    hints = iter(["先观察斜率符号", "把滑块拖到负数区看看"])

    async def _deliver(text: str) -> None:
        spoken.append(text)

    async def _supply() -> str | None:
        return next(hints, None)

    async def _run() -> None:
        q = CommentaryQueue(is_busy=lambda: False, deliver_spoken=_deliver)
        q.enter_handoff(hint_supplier=_supply, delay_s=0.2, max_spoken_hints=2)
        await asyncio.sleep(0.75)
        await q.close()

    asyncio.run(_run())
    assert len(spoken) == 2
    assert "L1" in spoken[0] and "先观察斜率符号" in spoken[0]
    assert "L2" in spoken[1] and "把滑块拖到负数区看看" in spoken[1]


def test_teaching_style_guidance_contains_pedagogy_invariants() -> None:
    adaptive = _TEACHING_STYLE_GUIDANCE["adaptive"]
    for token in (
        "先提问",
        "再提示",
        "再解答",
        "TEACH_OTHERS",
        "分支",
        "data-step",
        "绝不自问自答",
    ):
        assert token in adaptive
    assert "L1" in _TEACHING_STYLE_GUIDANCE["socratic"]
    assert "L2" in _TEACHING_STYLE_GUIDANCE["socratic"]
    assert "Teach Others" in _TEACHING_STYLE_GUIDANCE["lecture_first"]
