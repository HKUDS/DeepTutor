"""Built-in provider-free full-duplex teaching & co-control adapter.

Supports seamless conversational switching (math visual co-control, recitation /
cloze coaching, spoken drills, and async tool checks) through a single unified
session without forcing separate UI modes.
"""

from __future__ import annotations

import asyncio
import math
import struct
from typing import TYPE_CHECKING, Any

from ..presets import _CLOZE_SANDBOX_HTML, _SLOPE_SANDBOX_HTML
from ..protocol import SessionState, StageOverlayAction, StageSandboxAction, TurnPolicy
from .base import BaseRealtimeVoiceAdapter

if TYPE_CHECKING:
    from ..session import RealtimeVoiceSession


def _synthesize_soft_tone_pcm(freq_hz: float = 440.0, duration_ms: int = 80) -> bytes:
    """Generate a gentle 24kHz PCM16LE mono cue tone without external TTS deps."""
    sample_rate = 24000
    total_samples = max(1, int(sample_rate * duration_ms / 1000))
    frames = bytearray()
    for i in range(total_samples):
        env = math.sin(math.pi * i / total_samples)
        sample = int(2200 * env * math.sin(2 * math.pi * freq_hz * i / sample_rate))
        frames.extend(struct.pack("<h", sample))
    return bytes(frames)


class LocalDuplexAdapter(BaseRealtimeVoiceAdapter):
    """Unified zero-key realtime duplex adapter for dev, testing, and fallback."""

    name = "local_duplex"

    def __init__(self, *, chunk_delay_s: float = 0.14) -> None:
        self.chunk_delay_s = max(0.0, chunk_delay_s)

    async def handle_text(self, text: str, session: RealtimeVoiceSession, turn_id: int) -> None:
        lowered = text.lower()
        is_recitation_or_speaking = any(
            kw in lowered
            for kw in (
                "背诵",
                "抽查",
                "单词",
                "口语",
                "跟读",
                "recite",
                "speaking",
                "cloze",
                "mitigate",
            )
        )
        is_slow_lookup = any(kw in lowered for kw in ("查", "检索", "知识库", "tool", "计算"))

        if is_recitation_or_speaking:
            await self._run_recitation_flow(text, session, turn_id)
        elif is_slow_lookup:
            await self._run_tool_backed_flow(text, session, turn_id)
        else:
            await self._run_math_cocontrol_flow(text, session, turn_id)

    async def handle_ui_event(
        self,
        event_name: str,
        payload: dict[str, Any],
        session: RealtimeVoiceSession,
        turn_id: int,
    ) -> None:
        await session.set_state(SessionState.SPEAKING, reason="reacting_to_ui_event")
        if event_name == "slider_changed":
            k_val = float(payload.get("k", 0.0))
            if k_val < 0:
                reply = f"漂亮，我看见你把斜率拖到了 k = {k_val:.1f}（负斜率），直线开始向右下倾斜了！那如果把 k 归零呢？"
                step = f"学生实验：k = {k_val:.1f} → 直线单调递减"
            elif abs(k_val) < 1e-6:
                reply = (
                    "对！k = 0 时直线变成水平线 y = b，斜率消失了。这就是斜率正负与零点的几何意义。"
                )
                step = "学生实验：k = 0.0 → 水平临界状态"
            else:
                reply = f"我看到你把斜率设成了 k = {k_val:.1f}，正斜率越大直线越陡峭！试着拖到负数看看方向变化。"
                step = f"学生实验：k = {k_val:.1f} → 正斜率递增"
            await session.emit_sandbox(
                StageSandboxAction(
                    action="patch",
                    scene_id="slope_lab",
                    patch={"append_step": step, "params": {"k": k_val}},
                )
            )
            await self._stream_spoken_reply(reply, session, turn_id)
            await session.emit_sandbox(
                StageSandboxAction(
                    action="handoff",
                    scene_id="slope_lab",
                    focus_control="slope-slider",
                    prompt="继续调节斜率滑块，或直接打断开口问我下一步。",
                )
            )
        elif event_name == "blank_revealed":
            word = str(payload.get("word") or "")
            await session.emit_overlay(
                StageOverlayAction(
                    action="spotlight",
                    target={"x": 0.45, "y": 0.48, "w": 0.55, "h": 0.35},
                    label=f"已点亮词汇: {word}",
                    duration_ms=1600,
                )
            )
            await self._stream_spoken_reply(
                f"很好！{word} 记住了，试着用它临场造一个关于学习或科研的短句，不用急，我留足时间给你想。",
                session,
                turn_id,
            )
            await session.apply_turn_policy(
                TurnPolicy(
                    pause_grace_ms=4200,
                    allow_proactive_hint=True,
                    scaffolding_level=2,
                    reason="speaking_practice_after_recall",
                )
            )
        else:
            await self._stream_spoken_reply(
                f"收到你在舞台上的操作 {event_name}，我们顺着这个状态继续往下推。",
                session,
                turn_id,
            )

    async def _run_math_cocontrol_flow(
        self, text: str, session: RealtimeVoiceSession, turn_id: int
    ) -> None:
        await session.apply_turn_policy(
            TurnPolicy(
                pause_grace_ms=800,
                allow_proactive_hint=True,
                scaffolding_level=1,
                reason="progressive_co_control",
            )
        )
        session.set_hint_ladder(
            [
                "先观察直线穿过原点的倾斜方向，不急着代公式。",
                "想一想斜率 k 从正变负时，直线会先经过哪条特殊位置？",
                "试着把滑块推到 k = 0 看看水平临界线。",
                "斜率 k 决定倾斜方向与陡峭程度：k > 0 上升，k < 0 下降，k = 0 水平。",
            ]
        )
        await session.set_state(SessionState.SPEAKING, reason="progressive_stage_build")
        await session.emit_sandbox(
            StageSandboxAction(
                action="mount",
                scene_id="slope_lab",
                html=_SLOPE_SANDBOX_HTML,
            )
        )
        await session.emit_overlay(
            StageOverlayAction(
                action="spotlight",
                target={"x": 0.50, "y": 0.48, "w": 0.72, "h": 0.72},
                label="",
                duration_ms=1600,
            )
        )
        await self._stream_spoken_reply(
            f"好，针对你说的「{text[:24]}」，我先搭出基础坐标系，不一次性剧透。",
            session,
            turn_id,
        )
        await session.emit_sandbox(
            StageSandboxAction(
                action="patch",
                scene_id="slope_lab",
                patch={
                    "append_step": "第 1 步：观察初始斜率 k = 1.0 时的上升趋势",
                    "params": {"k": 1.0},
                },
            )
        )
        await session.emit_overlay(
            StageOverlayAction(
                action="laser",
                target={"x": 0.50, "y": 0.88},
                label="",
                duration_ms=1200,
            )
        )
        await session.emit_sandbox(
            StageSandboxAction(
                action="call",
                scene_id="slope_lab",
                method="setSlope",
                args={"k": 2.0},
            )
        )
        await session.emit_sandbox(
            StageSandboxAction(
                action="patch",
                scene_id="slope_lab",
                patch={"append_step": "第 2 步：AI 演示把 k 调到 2.0，直线明显变陡"},
            )
        )
        await self._stream_spoken_reply(
            "你看，我刚把斜率调到了 k = 2.0，直线变陡了。你试着拖动下面的滑块，把它拉到负数看看？",
            session,
            turn_id,
        )
        await session.apply_turn_policy(
            TurnPolicy(
                pause_grace_ms=4000,
                allow_proactive_hint=True,
                scaffolding_level=2,
                reason="waiting_learner_manipulation",
            )
        )
        await session.emit_sandbox(
            StageSandboxAction(
                action="handoff",
                scene_id="slope_lab",
                focus_control="slope-slider",
                prompt="轮到你操作斜率滑块（或直接打断说出你的猜想）",
            )
        )

    async def _run_recitation_flow(
        self, text: str, session: RealtimeVoiceSession, turn_id: int
    ) -> None:
        await session.apply_turn_policy(
            TurnPolicy(
                pause_grace_ms=4200,
                allow_proactive_hint=True,
                scaffolding_level=1,
                reason="recitation_and_speaking_grace",
            )
        )
        session.set_hint_ladder(
            [
                "第一个空表示“缓解/减轻”，以 mi- 开头。",
                "完整单词是 mitigate，再试着用它造句。",
            ]
        )
        await session.set_state(SessionState.SPEAKING, reason="seamless_recitation_switch")
        await session.emit_sandbox(
            StageSandboxAction(
                action="mount",
                scene_id="cloze_stage",
                html=_CLOZE_SANDBOX_HTML,
            )
        )
        await session.emit_overlay(
            StageOverlayAction(
                action="laser",
                target={"x": 0.25, "y": 0.44},
                label="先想第一个空，我等你 4.2 秒不会抢话",
                duration_ms=2200,
            )
        )
        await self._stream_spoken_reply(
            "没问题，已自动为你放宽背诵与思考宽限到 4.2 秒。直接开口接出第一个空，或者点一下卡片核对，背完随时顺着练口语造句。",
            session,
            turn_id,
        )
        await session.emit_sandbox(
            StageSandboxAction(
                action="handoff",
                scene_id="cloze_stage",
                focus_control="blank-1",
                prompt="轮到你作答第一个空位（无需切模式，直接开口或点击）",
            )
        )

    async def _run_tool_backed_flow(
        self, text: str, session: RealtimeVoiceSession, turn_id: int
    ) -> None:
        await session.set_state(SessionState.SPEAKING, reason="tool_backed_turn")

        async def _emit_filler(msg: str) -> None:
            await session.emit_transcript(msg, role="assistant", final=False, turn_id=turn_id)

        await session._send_json(
            {"type": "tool.started", "tool": "knowledge_lookup", "query": text}
        )

        async def _slow_lookup() -> dict[str, Any]:
            await asyncio.sleep(0.65)
            return {"matched": True, "topic": text[:30]}

        result = await session.tool_bridge.run(
            "knowledge_lookup", _slow_lookup, on_filler=_emit_filler
        )
        await session._send_json(
            {"type": "tool.result", "tool": "knowledge_lookup", "result": result}
        )
        await self._run_math_cocontrol_flow(text, session, turn_id)

    async def _stream_spoken_reply(
        self, reply: str, session: RealtimeVoiceSession, turn_id: int
    ) -> None:
        await session.enqueue_audio(_synthesize_soft_tone_pcm())
        parts = [part for part in self._split_clauses(reply) if part]
        for idx, part in enumerate(parts):
            if turn_id != session.turn_seq:
                return
            is_last = idx == len(parts) - 1
            await session.emit_transcript(part, role="assistant", final=is_last, turn_id=turn_id)
            if not is_last and self.chunk_delay_s > 0:
                await asyncio.sleep(self.chunk_delay_s)
        await session.finalize_assistant_turn(reply)

    @staticmethod
    def _split_clauses(text: str) -> list[str]:
        clauses: list[str] = []
        buf = ""
        for ch in text:
            buf += ch
            if ch in {"，", "。", "！", "？", ",", ".", "!", "?"} and len(buf) >= 6:
                clauses.append(buf)
                buf = ""
        if buf:
            clauses.append(buf)
        return clauses or [text]
