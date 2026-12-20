"""Native Google Gemini Live (BidiGenerateContent) full-duplex voice adapter."""

from __future__ import annotations

import asyncio
import base64
from contextlib import suppress
import json
import logging
import math
import re
import struct
import time
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

from ..capabilities import (
    VoiceCapabilityTool,
    VoiceTaskSnapshot,
    build_voice_capabilities,
    render_gemini_declarations,
)
from ..commentary import CommentaryQueue, DialoguePhase, ModelTraits
from ..history_recorder import clean_voice_transcript_text
from ..orchestrator import build_learner_profile_snippet
from ..protocol import SessionState, StageOverlayAction, make_event
from .base import BaseRealtimeVoiceAdapter

if TYPE_CHECKING:
    from ..session import RealtimeVoiceSession

logger = logging.getLogger(__name__)

DEFAULT_GEMINI_LIVE_URL = (
    "wss://generativelanguage.googleapis.com/ws/"
    "google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent"
)
DEFAULT_GEMINI_LIVE_MODEL = "models/gemini-4-live"
DEFAULT_GEMINI_LIVE_VOICE = "Aoede"
DEFAULT_GEMINI_MEDIA_RESOLUTION = "MEDIA_RESOLUTION_HIGH"

# Declarative capability profiles (data, not model-name conditionals in core Harness).
GEMINI_FAST_TRAITS = ModelTraits(
    name="gemini_fast",
    filler_strategy="harness_filler",
    result_scheduling="native_scheduling",
    silent_context="native_silent",
    turn_idle_signal="turn_complete",
    filler_delay_s=4.8,
    answer_wait_s=7.5,
    handoff_hint_delay_s=9.0,
)

# Exported for callers/tests inspecting canonical Gemini function declarations.
_VOICE_CAPABILITIES: dict[str, VoiceCapabilityTool] = build_voice_capabilities()
_GEMINI_STAGE_TOOLS: list[dict[str, Any]] = render_gemini_declarations(
    _VOICE_CAPABILITIES, force_non_blocking=True
)


_PAUSE_TOLERANCE_VAD_MS: dict[str, int] = {
    "fast": 1000,
    "balanced": 1500,
    "patient": 2300,
}

_TEACHING_STYLE_GUIDANCE: dict[str, str] = {
    "adaptive": (
        "【当前授课风格：自适应（Vibe Learning × GitLearnOS 三段闭环）】\n"
        "- **总流程**：讲解（EXPLAIN，金字塔从上往下逐层拆深）→ 做题（PRACTICE，先渐隐例题再变式题）→ 以教代学（TEACH_OTHERS，请学习者用自己的话复述，对照纠错并沉淀为可复用思维模型/Artifact）。\n"
        "- **小步可视化**：每次只讲 1 个微变化（对齐白板 `data-step` / `operate_stage_control`），新术语必讲真名并紧跟 1 句大白话；口播与白板分工，不把同一句话念两遍。\n"
        "- **讲解微观节拍（绝不自问自答）**：1) **先提问**：每 1~2 个微变化抛 1 个 5~10 秒能答的简单快问，立刻停下来等待；2) **再提示**：答不出或犹豫时，亲口给 L1 方向提示，仍卡住再给 L2 线索提示并指明观察白板哪一处（严禁只在底部弹字不出声）；3) **再解答**：两级提示后仍答不出，干脆用大白话直接解答并记录疑似卡点，询问是否开学习分支深挖。\n"
        "- **分支与证据纪律**：生词轻问题 1 句口答不打断主线；深卡点建议开分支解决再合并回主干。不把「刚讲完」等同于「已掌握」，必须由独立答对/迁移复述证明。"
    ),
    "lecture_first": (
        "【当前授课风格：先讲透再练（Vibe Learning 分步板书 + 快检收束）】\n"
        "- 优先按金字塔从上往下把核心规律与因果结合白板逐步演示清楚，每一步只亮 1 个变化并给真术语+大白话，建板等待期先口头铺垫生活直觉不冷场。\n"
        "- 每讲完一个小模块做 1 次「先提问 → 再提示（L1/L2 亲口说出）→ 再解答」快检，讲完衔接渐隐例题与 Teach Others 复述。"
    ),
    "socratic": (
        "【当前授课风格：苏格拉底启发追问（分层脚手架 × 分支差诊）】\n"
        "- 每次只推进 1 个小步并配合白板展示 1 个变化，立即抛出简单问题把下一步推理留给学习者；答不出时严格按 L1 方向提示 → L2 白板线索提示 → 直接解答的阶梯递进，绝不自问自答或跳过提示直接给答案。\n"
        "- 发现误区时记录竞争假设而非草率归因粗心，必要时切入学习分支单独验证再回到主干。"
    ),
}


_HANDOFF_SPOKEN_CUES: tuple[str, ...] = (
    "轮到你",
    "你试试",
    "你来",
    "试着",
    "试试看",
    "动手",
    "自己拖",
    "你把",
    "拉到",
    "调到",
    "调回",
    "拖到",
    "点一下",
    "your turn",
    "try dragging",
    "try adjusting",
)


def _already_spoke_handoff(utterance: str, handoff_prompt: str) -> bool:
    """Return True if the tutor already spoke the handoff invitation aloud in this turn."""
    norm_u = re.sub(r"\s+", "", str(utterance or "").lower())
    if not norm_u:
        return False
    if any(cue in norm_u for cue in _HANDOFF_SPOKEN_CUES):
        return True
    hp_core = re.sub(r"[\W_]+", "", str(handoff_prompt or "").lower())
    if len(hp_core) >= 4:
        return any(hp_core[i : i + 4] in norm_u for i in range(len(hp_core) - 3))
    return bool(hp_core) and hp_core in norm_u


def _normalize_gemini_model(model: str) -> str:
    cleaned = str(model or "").strip() or DEFAULT_GEMINI_LIVE_MODEL
    if cleaned.startswith(("models/", "publishers/")):
        return cleaned
    return f"models/{cleaned}"


def _build_gemini_ws_url(endpoint_url: str, api_key: str) -> str:
    base = str(endpoint_url or "").strip() or DEFAULT_GEMINI_LIVE_URL
    key = str(api_key or "").strip()
    if not key or "key=" in base:
        return base
    sep = "&" if "?" in base else "?"
    return f"{base}{sep}key={quote(key, safe='')}"


class GeminiLiveRealtimeAdapter(BaseRealtimeVoiceAdapter):
    """Connects directly to Google Gemini Live API (``BidiGenerateContent``)."""

    name = "gemini_live"
    handles_ui_events_natively = True

    def __init__(
        self,
        *,
        api_key: str = "",
        endpoint_url: str = "",
        model: str = "",
        voice: str = "",
        system_instruction: str = "",
        proactive_video: bool = True,
        vad_silence_duration_ms: int | None = None,
        media_resolution: str = DEFAULT_GEMINI_MEDIA_RESOLUTION,
        traits: ModelTraits | None = None,
    ) -> None:
        self.api_key = str(api_key or "").strip()
        self.endpoint_url = str(endpoint_url or "").strip() or DEFAULT_GEMINI_LIVE_URL
        self.model = _normalize_gemini_model(model)
        self.voice = str(voice or "").strip() or DEFAULT_GEMINI_LIVE_VOICE
        self.system_instruction = str(system_instruction or "").strip()
        self.proactive_video = bool(proactive_video)
        self.media_resolution = str(media_resolution or "").strip()
        self._explicit_vad_silence_ms: int | None = (
            max(600, min(5000, int(vad_silence_duration_ms)))
            if vad_silence_duration_ms is not None
            else None
        )
        self.vad_silence_duration_ms = (
            self._explicit_vad_silence_ms
            if self._explicit_vad_silence_ms is not None
            else _PAUSE_TOLERANCE_VAD_MS["balanced"]
        )
        self.traits = traits if traits is not None else GEMINI_FAST_TRAITS
        self.capabilities: dict[str, VoiceCapabilityTool] = build_voice_capabilities()

        self._ws: Any = None
        self._recv_task: asyncio.Task[None] | None = None
        self._idle_watchdog_task: asyncio.Task[None] | None = None
        self._tool_tasks: dict[str, tuple[asyncio.Task[None], str]] = {}
        self._anon_tool_tasks: set[asyncio.Task[None]] = set()
        self._cancelled_call_ids: set[str] = set()
        self._send_lock = asyncio.Lock()
        self._wake_lock = asyncio.Lock()
        self._closing = False
        self._standby = False
        self._resumption_handle: str = ""
        self._standby_audio_buf: list[bytes] = []
        self._last_wire_uplink_ts: float = time.monotonic()
        self.standby_idle_s: float = 90.0
        self._drop_current_model_turn = False
        self._voice_turn_seq = 0
        self._pending_user_transcript: list[str] = []
        self._pending_assistant_transcript: list[str] = []
        self._last_flushed_assistant_text: str = ""
        self._pending_handoff_prompt: str = ""
        self._emitted_output_transcript_this_turn = False
        self._spoke_in_current_turn = False
        self._last_user_turn_text: str = ""
        self._last_model_output_ts: float = 0.0
        self._last_user_speech_ts: float = 0.0
        self._vad_speech_frames: int = 0
        self._narration_grace_s: float = 2.8
        self._narration_max_wait_s: float = 12.0
        self._last_narrated_stage_key: tuple[str, int] | None = None
        self._commentary: CommentaryQueue | None = None
        self._session_ref: RealtimeVoiceSession | None = None

    def _scrub(self, text: Any) -> str:
        raw = str(text or "")
        if self.api_key:
            raw = raw.replace(self.api_key, "***")
            encoded = quote(self.api_key, safe="")
            if encoded:
                raw = raw.replace(encoded, "***")
        return raw

    def _resolve_vad_silence_ms(self, session: RealtimeVoiceSession) -> int:
        if self._explicit_vad_silence_ms is not None:
            return self._explicit_vad_silence_ms
        pref = str(getattr(session, "pause_tolerance", "balanced") or "balanced").strip().lower()
        return _PAUSE_TOLERANCE_VAD_MS.get(pref, _PAUSE_TOLERANCE_VAD_MS["balanced"])

    def _build_system_instruction(self, session: RealtimeVoiceSession) -> str:
        if self.system_instruction:
            return self.system_instruction
        layers = session.layer_summary or {}
        dispatcher_model = (layers.get("dispatcher") or {}).get("model") or "后台白板模型"
        thinker_model = (layers.get("thinker") or {}).get("model") or "后台解题模型"
        style_key = (
            str(getattr(session, "teaching_style", "adaptive") or "adaptive").strip().lower()
        )
        style_block = _TEACHING_STYLE_GUIDANCE.get(style_key, _TEACHING_STYLE_GUIDANCE["adaptive"])

        parts = [
            "你是 DeepTutor 全双工实时共控语音导师。请用自然、简洁、口语化的语言与学习者一对一交流"
            "（默认随学习者所用语言自然回复），不要读出裸 LaTeX 斜杠或内部工具名，公式和单位按自然口语表达。\n"
            "【画面布局与实时教学协作】\n"
            "- 互动白板位于全屏画面**正中央**；一律说“看屏幕正中央的白板”，绝对不要说白板在“右边”或“左边”。\n"
            f"- 你（{self.model}）是实时语音主导师，负责直接解答日常问题、讲解与操控白板；后台工作模型（{dispatcher_model or thinker_model}）按需通过 `dispatch_teaching_stage` 构建互动实验板，或仅在复杂多步推导/错题核验/变式出题时通过 `consult_problem_solver` 协助。\n"
            f"{style_block}\n"
            "【通用交互与诚实铁律】\n"
            "1. **未挂载不空吹、真操控不干讲**：自定义白板后台构建期间可自然口头铺垫或提轻松热身问题，但严禁假装白板已画好；白板就绪后用 `operate_stage_control` 边操作边讲解；填了 `handoff_prompt` 时务必在语音里亲口说出挑战。\n"
            "2. **尊重思考、不自问自答**：向学习者提问或交棒后停下来等待回应，绝不自己抢答自己的问题。\n"
            "3. **演示不乱换板**：学习者说“演示一下/动一下”时在当前白板调用 `operate_stage_control`，不要重建白板；只有切换新知识点才调用 `dispatch_teaching_stage`。\n"
            "4. **按学习者匹配深浅与真实视觉核验**：依据学习者自身学段、学习记忆与已挂载知识库控制深度（不超纲也不低幼化），需查资料时调 `search_textbook_kb`；拍题或点选图片某处时结合 `stage_overlay` 定位讲解；可适时用 `record_learning_note` 记录关键突破或薄弱点；学习者质疑没看到画面时调 `inspect_stage_state` 核实；学习者要求退出时简短道别并立即调 `end_realtime_session`。"
        ]
        learner_profile = build_learner_profile_snippet(session)
        if learner_profile:
            parts.append(
                f"\n【当前学习者个人档案与知识库（请优先遵循其个人偏好与当前水平）】\n{learner_profile}"
            )
        recent_ctx = session.format_recent_context()
        if recent_ctx:
            parts.append(f"\n【最近对话上下文（无缝续接）】\n{recent_ctx}")
        live_stage = session.stage.describe_live_stage()
        if live_stage.get("mounted"):
            parts.append(
                f"\n【当前正中央白板实时状态】scene_id={live_stage.get('scene_id')} "
                f"dom={json.dumps(live_stage.get('live_dom') or {}, ensure_ascii=False)[:600]}"
            )
        return "\n".join(parts)

    def _active_output_turn_id(self, session: RealtimeVoiceSession) -> int:
        if self._voice_turn_seq <= session.turn_seq:
            self._voice_turn_seq = max(1, session.turn_seq)
        return self._voice_turn_seq

    def _advance_output_turn(self, session: RealtimeVoiceSession) -> None:
        self._voice_turn_seq = max(self._voice_turn_seq, session.turn_seq) + 1
        self._emitted_output_transcript_this_turn = False
        self._spoke_in_current_turn = False

    async def _open_upstream_ws(self, session: RealtimeVoiceSession) -> None:
        import websockets

        connect_url = _build_gemini_ws_url(self.endpoint_url, self.api_key)
        instruction = self._build_system_instruction(session)
        declarations = render_gemini_declarations(self.capabilities, force_non_blocking=True)

        async def _dial(
            resumption_handle: str,
            *,
            include_vad_config: bool = True,
            include_media_resolution: bool = True,
        ) -> Any:
            ws = await websockets.connect(
                connect_url,
                max_size=16 * 1024 * 1024,
                open_timeout=12,
                ping_interval=30,
                ping_timeout=60,
                close_timeout=5,
            )
            gen_cfg: dict[str, Any] = {
                "responseModalities": ["AUDIO"],
                "speechConfig": {
                    "voiceConfig": {
                        "prebuiltVoiceConfig": {
                            "voiceName": self.voice,
                        }
                    }
                },
            }
            if include_media_resolution and self.media_resolution:
                gen_cfg["mediaResolution"] = self.media_resolution

            setup_body: dict[str, Any] = {
                "model": self.model,
                "generationConfig": gen_cfg,
                "inputAudioTranscription": {},
                "outputAudioTranscription": {},
                "contextWindowCompression": {"slidingWindow": {}},
                "sessionResumption": {"handle": resumption_handle} if resumption_handle else {},
                "systemInstruction": {
                    "parts": [{"text": instruction}],
                },
                "tools": [{"functionDeclarations": declarations}],
            }
            if include_vad_config:
                vad_ms = self._resolve_vad_silence_ms(session)
                self.vad_silence_duration_ms = vad_ms
                setup_body["realtimeInputConfig"] = {
                    "automaticActivityDetection": {
                        "endOfSpeechSensitivity": (
                            "END_SENSITIVITY_LOW" if vad_ms >= 1500 else "END_SENSITIVITY_HIGH"
                        ),
                        "silenceDurationMs": vad_ms,
                        "prefixPaddingMs": 300,
                    }
                }
            if self.proactive_video:
                setup_body["proactivity"] = {"proactiveVideo": True}

            self._ws = ws
            await self._send_upstream({"setup": setup_body})
            raw_ack = await asyncio.wait_for(ws.recv(), timeout=10)
            ack_text = (
                raw_ack.decode("utf-8", errors="replace") if isinstance(raw_ack, bytes) else raw_ack
            )
            ack = json.loads(ack_text)
            if "setupComplete" not in ack:
                with suppress(Exception):
                    await ws.close()
                self._ws = None
                raise RuntimeError(
                    f"Unexpected Gemini Live setup response: {self._scrub(ack_text[:200])}"
                )
            self._last_wire_uplink_ts = time.monotonic()
            return ws

        try:
            await _dial(
                self._resumption_handle,
                include_vad_config=True,
                include_media_resolution=True,
            )
        except Exception as first_exc:
            err_lower = str(first_exc).lower()
            if "mediaresolution" in err_lower or "media_resolution" in err_lower:
                logger.info(
                    "Gemini Live rejected mediaResolution; retrying with default resolution"
                )
                await _dial(
                    self._resumption_handle,
                    include_vad_config=True,
                    include_media_resolution=False,
                )
                return
            if "realtimeinputconfig" in err_lower or "automaticactivitydetection" in err_lower:
                logger.info("Gemini Live rejected realtimeInputConfig; retrying without VAD tuning")
                await _dial(
                    self._resumption_handle,
                    include_vad_config=False,
                    include_media_resolution=True,
                )
                return
            if not self._resumption_handle:
                raise
            logger.info("Gemini Live resumption handle rejected; retrying fresh handshake")
            self._resumption_handle = ""
            await _dial("", include_vad_config=True, include_media_resolution=True)

    def _get_commentary(self, session: RealtimeVoiceSession) -> CommentaryQueue:
        if self._commentary is None:
            self._commentary = CommentaryQueue(
                is_busy=session.is_speaker_busy,
                deliver_spoken=lambda text: self._send_system_turn(session, text),
                deliver_silent=lambda text: self.inject_silent_context(session, text),
                max_wait_s=self._narration_max_wait_s,
                traits=self.traits,
            )
        else:
            self._commentary.max_wait_s = self._narration_max_wait_s
            self._commentary.traits = self.traits
        return self._commentary

    async def inject_silent_context(self, session: RealtimeVoiceSession, text: str) -> None:
        """Append silent background context without triggering speech or interrupting."""
        if self._standby or not str(text or "").strip():
            return
        await self._send_upstream(
            {
                "clientContent": {
                    "turns": [{"role": "user", "parts": [{"text": text}]}],
                    "turnComplete": False,
                }
            }
        )

    async def on_handoff_timeout(self, session: RealtimeVoiceSession, hint_text: str) -> None:
        """Deliver a gentle spoken L1 scaffold when the learner stays silent after handoff."""
        if self._closing or session._closed:
            return
        nudge = (
            f"[系统提示：学生沉默思考了一会儿还没动手。请用一句非常温和、不催促的话给一个 L1 小启发"
            f"{f'（参考：{hint_text}）' if hint_text else ''}，绝不要直接替他做完或说出最终答案。]"
        )
        self._get_commentary(session).enqueue(
            key="handoff:l1_hint",
            text=nudge,
            priority=2,
            grace_s=0.15,
            require_silence_since=None,
            consume_budget=False,
            respect_question_wait=False,
        )

    def _start_idle_watchdog(self, session: RealtimeVoiceSession) -> None:
        if self._idle_watchdog_task is not None and not self._idle_watchdog_task.done():
            return

        async def _watch_idle() -> None:
            try:
                while not self._closing and not session._closed:
                    interval = min(5.0, max(0.05, self.standby_idle_s / 3.0))
                    await asyncio.sleep(interval)
                    if self._closing or session._closed or self._standby or self._ws is None:
                        continue
                    if session.is_speaker_busy() or self._tool_tasks or session._bg_stage_tasks:
                        continue
                    idle_s = time.monotonic() - self._last_wire_uplink_ts
                    if idle_s >= self.standby_idle_s:
                        await self._enter_standby(session, reason="silent_thinking")
            except asyncio.CancelledError:
                return

        self._idle_watchdog_task = asyncio.create_task(_watch_idle())

    async def _enter_standby(self, session: RealtimeVoiceSession, *, reason: str) -> None:
        async with self._wake_lock:
            if self._standby or self._closing or session._closed:
                return
            self._standby = True
            session.standby_active = True
            ws = self._ws
            if ws is not None:
                with suppress(Exception):
                    await self._send_upstream({"realtimeInput": {"audioStreamEnd": True}})
            recv = self._recv_task
            self._recv_task = None
            if recv is not None and not recv.done():
                recv.cancel()
                with suppress(asyncio.CancelledError, Exception):
                    await recv
            self._ws = None
            if ws is not None:
                with suppress(Exception):
                    await ws.close()
            await session._send_json(make_event("session.standby", active=True, reason=reason))

    async def _ensure_awake(self, session: RealtimeVoiceSession) -> bool:
        if not self._standby and self._ws is not None:
            return True
        if self._closing or session._closed:
            return False
        async with self._wake_lock:
            if not self._standby and self._ws is not None:
                return True
            if self._closing or session._closed:
                return False
            try:
                await self._open_upstream_ws(session)
            except Exception as exc:
                logger.warning("Gemini Live standby resume failed: %s", self._scrub(exc))
                return False
            self._standby = False
            session.standby_active = False
            self._recv_task = asyncio.create_task(self._receive_loop(session))
            await session._send_json(make_event("session.standby", active=False, reason="resumed"))
            if self._standby_audio_buf:
                buffered = list(self._standby_audio_buf)
                self._standby_audio_buf.clear()
                for chunk in buffered:
                    await self._send_upstream(
                        {
                            "realtimeInput": {
                                "audio": {
                                    "mimeType": "audio/pcm;rate=16000",
                                    "data": base64.b64encode(chunk).decode("ascii"),
                                }
                            }
                        }
                    )
            return True

    async def on_preferences_updated(
        self,
        session: RealtimeVoiceSession,
        *,
        proactive_video_changed: bool = False,
        teaching_style_changed: bool = False,
        pause_tolerance_changed: bool = False,
    ) -> None:
        """Apply updated live preferences; inject style update or hot-refresh setup on idle."""
        self.proactive_video = bool(session.proactive_video)
        if self._closing or session._closed:
            return
        if teaching_style_changed and not self._standby and self._ws is not None:
            style_key = str(getattr(session, "teaching_style", "adaptive") or "adaptive")
            style_text = _TEACHING_STYLE_GUIDANCE.get(
                style_key, _TEACHING_STYLE_GUIDANCE["adaptive"]
            )
            await self.inject_silent_context(
                session,
                f"[系统偏好更新：学习者已将本会话授课风格切换为 {style_key}，请从下一轮起严格遵循：\n{style_text}]",
            )
        if not (proactive_video_changed or pause_tolerance_changed):
            return
        if self._standby or self._ws is None or session.is_speaker_busy():
            return
        async with self._wake_lock:
            if self._standby or self._ws is None or self._closing:
                return
            old_ws = self._ws
            old_recv = self._recv_task
            self._recv_task = None
            if old_recv is not None and not old_recv.done():
                old_recv.cancel()
                with suppress(asyncio.CancelledError, Exception):
                    await old_recv
            self._ws = None
            if old_ws is not None:
                with suppress(Exception):
                    await old_ws.close()
            try:
                await self._open_upstream_ws(session)
                self._recv_task = asyncio.create_task(self._receive_loop(session))
            except Exception as exc:
                logger.warning("Gemini Live preference refresh failed: %s", self._scrub(exc))

    async def connect(self, session: RealtimeVoiceSession) -> None:
        if not self.api_key and "key=" not in self.endpoint_url:
            raise ValueError("gemini_live adapter requires api_key")
        self._closing = False
        self._standby = False
        self._session_ref = session
        self.proactive_video = bool(getattr(session, "proactive_video", self.proactive_video))
        try:
            await self._open_upstream_ws(session)
        except Exception as exc:
            await self.close()
            raise RuntimeError(f"Gemini Live handshake failed: {self._scrub(exc)}") from None

        self._recv_task = asyncio.create_task(self._receive_loop(session))
        self._start_idle_watchdog(session)

    async def handle_text(self, text: str, session: RealtimeVoiceSession, turn_id: int) -> None:
        if self._standby:
            await self._ensure_awake(session)
        self._drop_current_model_turn = False
        self._voice_turn_seq = max(self._voice_turn_seq + 1, turn_id)
        self._emitted_output_transcript_this_turn = False
        self._spoke_in_current_turn = False
        self._pending_user_transcript.clear()
        self._pending_assistant_transcript.clear()
        self._last_flushed_assistant_text = ""
        self._last_user_turn_text = str(text or "").strip()
        self._get_commentary(session).reset_user_turn()
        await self._send_upstream(
            {
                "clientContent": {
                    "turns": [{"role": "user", "parts": [{"text": text}]}],
                    "turnComplete": True,
                }
            }
        )

    async def handle_audio(self, pcm_bytes: bytes, session: RealtimeVoiceSession) -> None:
        if not pcm_bytes:
            return
        if self._standby:
            if len(self._standby_audio_buf) < 16:
                self._standby_audio_buf.append(pcm_bytes)
            await self._ensure_awake(session)
            return
        # Require sustained RMS speech energy across consecutive frames (and ignore when
        # tutor audio is playing) before downgrading pending stage narrations.
        sample_count = len(pcm_bytes) // 2
        if (
            sample_count >= 16
            and self._commentary is not None
            and self._commentary.pending_count > 0
            and not session.is_speaker_busy()
        ):
            step = max(1, sample_count // 64)
            samples = struct.unpack(f"<{sample_count}h", pcm_bytes[: sample_count * 2])
            sampled = [samples[i] for i in range(0, sample_count, step)]
            rms = math.sqrt(sum(s * s for s in sampled) / max(1, len(sampled)))
            if rms >= 1000.0:
                self._vad_speech_frames += 1
                if self._vad_speech_frames >= 3:
                    self._vad_speech_frames = 0
                    self._last_user_speech_ts = time.monotonic()
                    await self._commentary.on_user_speech()
            else:
                self._vad_speech_frames = 0
        else:
            self._vad_speech_frames = 0
        await self._send_upstream(
            {
                "realtimeInput": {
                    "audio": {
                        "mimeType": "audio/pcm;rate=16000",
                        "data": base64.b64encode(pcm_bytes).decode("ascii"),
                    }
                }
            }
        )

    async def handle_video_status(
        self, *, source: str, active: bool, session: RealtimeVoiceSession
    ) -> None:
        if self._standby and active:
            await self._ensure_awake(session)
        label = "电脑屏幕共享" if source == "screen" else "摄像头实时看题"
        if active:
            note = (
                f"[系统视觉通道通知：学生刚刚开启了{label}。"
                "接下来收到的实时视频帧来自学生的外部画面（课件/桌面/纸面），而非正中央的互动白板。]"
            )
        else:
            note = f"[系统视觉通道通知：学生已关闭{label}，现在视觉焦点回到画面正中央的互动白板。]"
        await self.inject_silent_context(session, note)

    async def handle_video_frame(
        self, mime_type: str, b64_data: str, session: RealtimeVoiceSession
    ) -> None:
        if not b64_data:
            return
        if self._standby:
            await self._ensure_awake(session)
        await self._send_upstream(
            {
                "realtimeInput": {
                    "video": {
                        "mimeType": mime_type or "image/jpeg",
                        "data": b64_data,
                    }
                }
            }
        )

    async def handle_media_input(
        self,
        *,
        kind: str,
        filename: str,
        mime_type: str,
        b64_data: str,
        extracted_text: str,
        session: RealtimeVoiceSession,
    ) -> None:
        if self._standby:
            await self._ensure_awake(session)
        self._drop_current_model_turn = False
        self._voice_turn_seq = max(self._voice_turn_seq, session.turn_seq) + 1
        self._emitted_output_transcript_this_turn = False
        self._spoke_in_current_turn = False
        self._pending_assistant_transcript.clear()
        self._get_commentary(session).reset_user_turn()

        if kind == "image" and b64_data:
            parts: list[dict[str, Any]] = [
                {"inlineData": {"mimeType": mime_type or "image/jpeg", "data": b64_data}},
                {
                    "text": (
                        f"[系统通知：学习者刚刚将题目/图片《{filename}》定格展示在正中央白板上。"
                        "请简短自然地确认你已经看到这张图，并邀请学习者指出卡住的地方（或直接在图上点一下）开始一步步排错。]"
                    )
                },
            ]
        else:
            snippet = (extracted_text or "")[:2500]
            parts = [
                {
                    "text": (
                        f"[系统通知：学习者刚刚在正中央白板上传了学习资料《{filename}》，完整文本已接入后台供检索。"
                        f"以下是开头内容摘录：\n{snippet}\n\n"
                        "请简短自然地确认你已经看到这份资料摆在中央白板上了，并询问学习者想重点讨论哪一部分。]"
                    )
                }
            ]
        await self._send_upstream(
            {
                "clientContent": {
                    "turns": [{"role": "user", "parts": parts}],
                    "turnComplete": True,
                }
            }
        )

    async def _send_system_turn(self, session: RealtimeVoiceSession, text: str) -> None:
        if self._standby:
            await self._ensure_awake(session)
        self._drop_current_model_turn = False
        self._voice_turn_seq = max(self._voice_turn_seq, session.turn_seq) + 1
        self._emitted_output_transcript_this_turn = False
        self._spoke_in_current_turn = False
        self._pending_assistant_transcript.clear()
        await self._send_upstream(
            {
                "clientContent": {
                    "turns": [{"role": "user", "parts": [{"text": text}]}],
                    "turnComplete": True,
                }
            }
        )

    def _schedule_narration_watchdog(
        self,
        session: RealtimeVoiceSession,
        *,
        since_ts: float,
        nudge_text: str,
        key: str = "narration:stage",
    ) -> None:
        self._get_commentary(session).enqueue(
            key=key,
            text=nudge_text,
            priority=1,
            grace_s=self._narration_grace_s,
            require_silence_since=since_ts,
            consume_budget=True,
        )

    async def handle_ui_event(
        self,
        event_name: str,
        payload: dict[str, Any],
        session: RealtimeVoiceSession,
        turn_id: int,
    ) -> None:
        if self._standby:
            await self._ensure_awake(session)
        arbiter = self._get_commentary(session)
        arbiter.mark_ui_interaction()

        # Enrich with latest live DOM readouts so the tutor always sees exact numbers
        live_dom = session.stage.describe_live_stage().get("live_dom") or {}
        readouts = payload.get("readouts") or live_dom.get("readouts") or []
        readout_txt = " / ".join(str(r) for r in readouts[:4])

        if event_name == "image_point_clicked":
            x_pct = payload.get("x_pct")
            y_pct = payload.get("y_pct")
            title = str(payload.get("title") or "白板图片")
            if x_pct is not None and y_pct is not None:
                with suppress(Exception):
                    await session.emit_overlay(
                        StageOverlayAction(
                            action="spotlight",
                            target={
                                "x": float(x_pct),
                                "y": float(y_pct),
                                "width": 16,
                                "height": 16,
                            },
                            label="学生点选位置",
                            duration_ms=4000,
                        )
                    )
            summary = (
                f"[学生在中央白板题目图片《{title}》上点选了位置 ({x_pct}%, {y_pct}%)，"
                "请结合你看到的那张图片对应区域，简短回应并引导他一起定位这一步的思路或错因。]"
            )
        else:
            summary = (
                f"[学生在正中央互动白板动手操作] event={event_name} "
                f"state={json.dumps(payload, ensure_ascii=False)}"
                f"{f' 当前白板读数：{readout_txt}' if readout_txt else ''}"
            )

        busy = session.is_speaker_busy()
        if not busy:
            arbiter.reset_user_turn()
            self._drop_current_model_turn = False
            self._voice_turn_seq = max(self._voice_turn_seq + 1, turn_id)
            self._emitted_output_transcript_this_turn = False
            self._spoke_in_current_turn = False
            self._pending_assistant_transcript.clear()
            await self._send_upstream(
                {
                    "clientContent": {
                        "turns": [{"role": "user", "parts": [{"text": summary}]}],
                        "turnComplete": True,
                    }
                }
            )
            return

        await self.inject_silent_context(session, summary)
        arbiter.enqueue(
            key=f"ui:{event_name}",
            text=f"{summary} 请针对学生刚才的白板操作和最新读数给出简短精准的反馈。",
            priority=2,
            grace_s=0.25,
            require_silence_since=None,
            consume_budget=False,
            respect_question_wait=False,
        )

    def _cancel_tool_tasks(
        self,
        ids: list[str] | None = None,
        *,
        respect_keep_policy: bool = False,
    ) -> list[asyncio.Task[None]]:
        cancelled: list[asyncio.Task[None]] = []
        if ids is not None:
            for cid in ids:
                key = str(cid)
                self._cancelled_call_ids.add(key)
                entry = self._tool_tasks.get(key)
                if entry is None:
                    continue
                task, policy = entry
                if respect_keep_policy and policy == "keep":
                    continue
                self._tool_tasks.pop(key, None)
                if not task.done():
                    task.cancel()
                    cancelled.append(task)
            return cancelled

        for key, (task, policy) in list(self._tool_tasks.items()):
            if respect_keep_policy and policy == "keep":
                continue
            self._tool_tasks.pop(key, None)
            if not task.done():
                task.cancel()
                cancelled.append(task)
        if not respect_keep_policy:
            for task in list(self._anon_tool_tasks):
                if not task.done():
                    task.cancel()
                    cancelled.append(task)
            self._anon_tool_tasks.clear()
        return cancelled

    async def handle_barge_in(self, session: RealtimeVoiceSession) -> None:
        self._drop_current_model_turn = True
        self._pending_handoff_prompt = ""
        self._get_commentary(session).reset_user_turn()
        self._cancel_tool_tasks(respect_keep_policy=True)
        await self._flush_assistant_transcript(session)
        self._advance_output_turn(session)

    async def _send_upstream(self, payload: dict[str, Any]) -> None:
        if self._ws is None:
            return
        encoded = json.dumps(payload, ensure_ascii=False)
        async with self._send_lock:
            if self._ws is not None:
                await self._ws.send(encoded)
                self._last_wire_uplink_ts = time.monotonic()

    async def _flush_user_transcript(self, session: RealtimeVoiceSession) -> None:
        if not self._pending_user_transcript:
            return
        joined = clean_voice_transcript_text("".join(self._pending_user_transcript))
        self._pending_user_transcript.clear()
        if joined:
            self._last_flushed_assistant_text = ""
            self._pending_handoff_prompt = ""
            self._last_user_turn_text = joined
            await session.finalize_user_voice_turn(joined)

    async def _flush_assistant_transcript(self, session: RealtimeVoiceSession) -> None:
        if not self._pending_assistant_transcript:
            return
        joined = clean_voice_transcript_text("".join(self._pending_assistant_transcript))
        self._pending_assistant_transcript.clear()
        if joined and joined != self._last_flushed_assistant_text:
            self._last_flushed_assistant_text = joined
            self._get_commentary(session).note_assistant_utterance(joined)
            await session.finalize_assistant_turn(joined)

    async def _receive_loop(self, session: RealtimeVoiceSession) -> None:
        reconnect_attempts = 0
        try:
            while not self._closing and not session._closed and self._ws is not None:
                should_reconnect = False
                try:
                    async for raw in self._ws:
                        reconnect_attempts = 0
                        raw_text = (
                            raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else raw
                        )
                        try:
                            msg = json.loads(raw_text)
                        except json.JSONDecodeError:
                            continue
                        if not isinstance(msg, dict):
                            continue

                        if "sessionResumptionUpdate" in msg:
                            upd = msg.get("sessionResumptionUpdate")
                            if (
                                isinstance(upd, dict)
                                and upd.get("resumable")
                                and upd.get("newHandle")
                            ):
                                self._resumption_handle = str(upd["newHandle"])
                            continue

                        if "goAway" in msg:
                            logger.info("Gemini Live sent GoAway; refreshing upstream session")
                            should_reconnect = True
                            break

                        if "toolCallCancellation" in msg:
                            cancel_obj = msg.get("toolCallCancellation")
                            if isinstance(cancel_obj, dict) and isinstance(
                                cancel_obj.get("ids"), list
                            ):
                                # Decouple speech barge-in from slow keep-alive background tasks
                                self._cancel_tool_tasks(
                                    [str(i) for i in cancel_obj["ids"] if i],
                                    respect_keep_policy=True,
                                )
                            continue

                        if "toolCall" in msg:
                            await self._flush_user_transcript(session)
                            self._spawn_tool_call_tasks(msg["toolCall"], session)
                            continue

                        if "error" in msg:
                            await session._send_json(
                                make_event("error", detail=self._scrub(msg["error"]))
                            )
                            continue

                        top_status = msg.get("interactionStatus")
                        sc = msg.get("serverContent")
                        if isinstance(sc, dict):
                            await self._handle_server_content(
                                sc, session, top_interaction_status=top_status
                            )
                        elif top_status == "IDLE" and (
                            self.traits.turn_idle_signal == "interaction_status_idle"
                        ):
                            await self._finish_model_turn(session)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    if self._standby or self._closing or session._closed:
                        break
                    cleaned = self._scrub(exc)
                    logger.warning("Gemini Live receive loop interrupted: %s", cleaned)
                    should_reconnect = not self._closing and not session._closed

                with suppress(Exception):
                    await self._flush_user_transcript(session)
                    await self._flush_assistant_transcript(session)

                if not should_reconnect or self._standby or self._closing or session._closed:
                    break

                reconnect_attempts += 1
                if reconnect_attempts > 3:
                    await session._send_json(
                        make_event(
                            "error", detail="实时语音云端连接已断开，请点击重连或重新打开 Live。"
                        )
                    )
                    break

                with suppress(Exception):
                    if self._ws is not None:
                        await self._ws.close()
                self._ws = None
                await asyncio.sleep(0.8 * reconnect_attempts)
                try:
                    await self._open_upstream_ws(session)
                    await session._send_json(
                        make_event(
                            "layer.activity",
                            layer="talker",
                            model=self.model,
                            action="reconnected",
                        )
                    )
                except Exception as rec_exc:
                    logger.warning(
                        "Gemini Live auto-reconnect attempt %s failed: %s",
                        reconnect_attempts,
                        self._scrub(rec_exc),
                    )
        finally:
            with suppress(Exception):
                await self._flush_user_transcript(session)
                await self._flush_assistant_transcript(session)

    async def _finish_model_turn(self, session: RealtimeVoiceSession) -> None:
        if self._spoke_in_current_turn:
            self._get_commentary(session).discard("narration:stage")
        if self._pending_handoff_prompt:
            prompt = self._pending_handoff_prompt
            self._pending_handoff_prompt = ""
            arbiter = self._get_commentary(session)
            arbiter.discard("handoff:speak_if_silent")
            if not _already_spoke_handoff(self._last_flushed_assistant_text, prompt):
                arbiter.enqueue(
                    key="handoff:speak_missing",
                    text=(
                        f"[系统通知：白板底部已弹出动手挑战“{prompt}”，但你刚才还没亲口邀请学生操作。"
                        "请用一句自然口语邀请学生动手试一下，说完停下等学生操作。]"
                    ),
                    priority=2,
                    grace_s=0.25,
                    require_silence_since=None,
                    consume_budget=False,
                    respect_question_wait=False,
                )
        if session.state in {SessionState.SPEAKING, SessionState.THINKING}:
            has_active_handoff = session.stage.snapshot.owner == "user" and bool(
                str(session.stage.snapshot.handoff_prompt or "").strip()
            )
            next_state = (
                SessionState.WAITING_HANDOFF if has_active_handoff else SessionState.LISTENING
            )
            await session.set_state(next_state, reason="gemini_turn_complete")

    async def _handle_server_content(
        self,
        sc: dict[str, Any],
        session: RealtimeVoiceSession,
        *,
        top_interaction_status: str | None = None,
    ) -> None:
        if sc.get("interrupted"):
            self._drop_current_model_turn = False
            self._cancel_tool_tasks(respect_keep_policy=True)
            await self._flush_user_transcript(session)
            await self._flush_assistant_transcript(session)
            session.clear_audio_queue()
            await session.tool_bridge.cancel_on_barge_in()
            await session.set_state(SessionState.INTERRUPTED, reason="gemini_server_interrupted")
            await session.set_state(SessionState.LISTENING, reason="gemini_server_interrupted")
            self._advance_output_turn(session)

        in_tx = sc.get("inputTranscription")
        if isinstance(in_tx, dict) and in_tx.get("text"):
            self._last_user_speech_ts = time.monotonic()
            await self._get_commentary(session).on_user_speech()
            self._pending_user_transcript.append(str(in_tx["text"]))

        if self._drop_current_model_turn:
            if sc.get("turnComplete"):
                self._drop_current_model_turn = False
                self._advance_output_turn(session)
            return

        out_tx = sc.get("outputTranscription")
        if isinstance(out_tx, dict) and out_tx.get("text"):
            text_chunk = clean_voice_transcript_text(str(out_tx["text"]))
            if text_chunk:
                self._last_model_output_ts = time.monotonic()
                self._spoke_in_current_turn = True
                self._get_commentary(session).mark_model_output()
                await self._flush_user_transcript(session)
                self._emitted_output_transcript_this_turn = True
                self._pending_assistant_transcript.append(text_chunk)
                await session.emit_transcript(
                    text_chunk,
                    role="assistant",
                    final=False,
                    turn_id=self._active_output_turn_id(session),
                )

        model_turn = sc.get("modelTurn")
        if isinstance(model_turn, dict):
            parts = model_turn.get("parts") or []
            for part in parts:
                if not isinstance(part, dict):
                    continue
                inline = part.get("inlineData")
                if isinstance(inline, dict) and inline.get("data"):
                    self._last_model_output_ts = time.monotonic()
                    self._spoke_in_current_turn = True
                    self._get_commentary(session).mark_model_output()
                    await self._flush_user_transcript(session)
                    if session.state != SessionState.SPEAKING:
                        await session.set_state(SessionState.SPEAKING, reason="gemini_audio_delta")
                    await session.enqueue_audio(base64.b64decode(inline["data"]))
                    continue

                if part.get("thought") is True:
                    continue
                text_val = part.get("text")
                if text_val and not self._emitted_output_transcript_this_turn:
                    text_str = clean_voice_transcript_text(str(text_val))
                    if text_str:
                        self._last_model_output_ts = time.monotonic()
                        self._spoke_in_current_turn = True
                        self._get_commentary(session).mark_model_output()
                        await self._flush_user_transcript(session)
                        self._pending_assistant_transcript.append(text_str)
                        await session.emit_transcript(
                            text_str,
                            role="assistant",
                            final=False,
                            turn_id=self._active_output_turn_id(session),
                        )

        status = sc.get("interactionStatus") or top_interaction_status
        if sc.get("turnComplete"):
            await self._flush_user_transcript(session)
            await self._flush_assistant_transcript(session)
            self._advance_output_turn(session)
            if self.traits.turn_idle_signal == "turn_complete" or status == "IDLE":
                await self._finish_model_turn(session)
        elif self.traits.turn_idle_signal == "interaction_status_idle" and status == "IDLE":
            await self._flush_user_transcript(session)
            await self._flush_assistant_transcript(session)
            self._advance_output_turn(session)
            await self._finish_model_turn(session)

    def _spawn_tool_call_tasks(
        self, tool_call: dict[str, Any], session: RealtimeVoiceSession
    ) -> None:
        calls = tool_call.get("functionCalls")
        if not isinstance(calls, list) or not calls:
            return
        valid_calls = [c for c in calls if isinstance(c, dict)]
        if not valid_calls:
            return

        has_slow = any(
            (cap := self.capabilities.get(str(c.get("name") or ""))) is not None
            and cap.voice_meta.latency_class == "slow"
            for c in valid_calls
        )
        if not has_slow or len(valid_calls) == 1:
            first_name = str(valid_calls[0].get("name") or "")
            cap = self.capabilities.get(first_name)
            policy = cap.voice_meta.on_barge_in if cap is not None else "cancel"
            call_ids = [str(c.get("id") or "") for c in valid_calls if c.get("id")]
            task = asyncio.create_task(self._handle_tool_batch(valid_calls, session))
            if len(call_ids) == 1:
                cid = call_ids[0]
                self._tool_tasks[cid] = (task, policy)
                task.add_done_callback(lambda _t, k=cid: self._tool_tasks.pop(k, None))
            else:
                self._anon_tool_tasks.add(task)
                task.add_done_callback(self._anon_tool_tasks.discard)
            return

        for single in valid_calls:
            cid = str(single.get("id") or "")
            sname = str(single.get("name") or "")
            cap = self.capabilities.get(sname)
            policy = cap.voice_meta.on_barge_in if cap is not None else "cancel"
            task = asyncio.create_task(self._handle_tool_batch([single], session))
            if cid:
                self._tool_tasks[cid] = (task, policy)
                task.add_done_callback(lambda _t, k=cid: self._tool_tasks.pop(k, None))
            else:
                self._anon_tool_tasks.add(task)
                task.add_done_callback(self._anon_tool_tasks.discard)

    def _choose_scheduling(
        self,
        name: str,
        args: dict[str, Any],
        result: dict[str, Any],
        *,
        spoke_before_tool: bool,
        in_question_wait: bool,
    ) -> str | None:
        if self.traits.result_scheduling != "native_scheduling":
            return None
        cap = self.capabilities.get(name)
        if cap is None:
            return "WHEN_IDLE"
        if not result.get("ok", True):
            return "WHEN_IDLE"
        if name == "operate_stage_control" and str(args.get("handoff_prompt") or "").strip():
            # Keep inline handoff speech from triggering a duplicate WHEN_IDLE turn;
            # _finish_model_turn + silent fallback guarantee spoken invitation if omitted.
            return "SILENT"
        if name == "dispatch_teaching_stage" and in_question_wait:
            # Don't steal the learner's answer window right after a warm-up question!
            return "SILENT"
        if cap.voice_meta.result_speech == "silent_if_spoke":
            return "SILENT" if spoke_before_tool else "WHEN_IDLE"
        return "WHEN_IDLE"

    async def _handle_tool_batch(
        self, calls: list[dict[str, Any]], session: RealtimeVoiceSession
    ) -> None:
        call_ts = time.monotonic()
        spoke_before_tool = self._spoke_in_current_turn
        arbiter = self._get_commentary(session)
        responses: list[dict[str, Any]] = []
        executed: list[tuple[str, str, dict[str, Any], dict[str, Any], str | None]] = []
        try:
            for call in calls:
                call_id = str(call.get("id") or "")
                name = str(call.get("name") or "")
                args = call.get("args") if isinstance(call.get("args"), dict) else {}
                cap = self.capabilities.get(name)
                if name == "dispatch_teaching_stage":
                    arbiter.enter_building(str(args.get("topic") or "互动白板"))
                snapshot = (
                    VoiceTaskSnapshot(
                        gen=session._stage_build_gen + 1,
                        topic=str(args.get("topic") or ""),
                        recent_context=session.format_recent_context(),
                    )
                    if cap is not None and cap.voice_meta.snapshot
                    else None
                )
                try:
                    result = await self._execute_single_tool(name, args, session, snapshot=snapshot)
                finally:
                    if name == "dispatch_teaching_stage":
                        arbiter.exit_building()

                if call_id and call_id in self._cancelled_call_ids:
                    self._cancelled_call_ids.discard(call_id)
                    # Keep-alive board finished after a brief "嗯嗯" cancelled upstream call_id:
                    # deliver via arbiter instead of sending a stale toolResponse id.
                    if name == "dispatch_teaching_stage" and result.get("mounted"):
                        topic = str(args.get("topic") or "互动白板")
                        arbiter.enqueue(
                            key="stage:mounted_after_cancel",
                            text=(
                                f"[系统通知：《{topic}》的新互动白板已在屏幕正中央挂载完成。"
                                "请自然承接刚才的话题，结合白板开始演示讲解。]"
                            ),
                            priority=2,
                            grace_s=0.3,
                            require_silence_since=None,
                            consume_budget=True,
                        )
                    continue

                scheduling = self._choose_scheduling(
                    name,
                    args,
                    result,
                    spoke_before_tool=spoke_before_tool or self._spoke_in_current_turn,
                    in_question_wait=arbiter.in_question_wait_window(),
                )
                fn_resp: dict[str, Any] = {
                    "id": call_id,
                    "name": name,
                    "response": result,
                }
                if scheduling is not None:
                    fn_resp["scheduling"] = scheduling
                responses.append(fn_resp)
                executed.append((call_id, name, args, result, scheduling))

            if responses:
                await self._send_upstream({"toolResponse": {"functionResponses": responses}})

            after_send_ts = time.monotonic()
            for _cid, name, args, result, scheduling in executed:
                if name == "dispatch_teaching_stage" and result.get("mounted"):
                    topic = str(args.get("topic") or "互动白板")
                    stage_key = (
                        str(result.get("scene_id") or session.stage.snapshot.scene_id or topic),
                        int(getattr(session.stage.snapshot, "revision", 0) or 0),
                    )
                    if stage_key == self._last_narrated_stage_key:
                        continue
                    self._last_narrated_stage_key = stage_key
                    vs = result.get("visual_summary")
                    summary_txt = (
                        str(vs.get("summary_text") or vs.get("summary") or "")[:160]
                        if isinstance(vs, dict)
                        else ""
                    )
                    nudge = (
                        f"[系统通知：正中央白板已切换为《{topic}》（{summary_txt or '已挂载'}）。"
                        "请结合白板主动连推 2~3 步动态演示并讲清楚，不要干等学生催促。]"
                    )
                    if scheduling == "SILENT":
                        # Deferred because tutor asked a warm-up question; deliver after answer wait
                        arbiter.enqueue(
                            key="narration:stage",
                            text=nudge,
                            priority=1,
                            grace_s=0.4,
                            require_silence_since=after_send_ts,
                            consume_budget=True,
                            respect_question_wait=True,
                        )
                    else:
                        self._schedule_narration_watchdog(
                            session, since_ts=after_send_ts, nudge_text=nudge
                        )
                elif (
                    name == "operate_stage_control"
                    and result.get("ok")
                    and str(args.get("handoff_prompt") or "").strip()
                ):
                    hp = str(args.get("handoff_prompt") or "").strip()
                    self._pending_handoff_prompt = hp
                    arbiter.enqueue(
                        key="handoff:speak_if_silent",
                        text=(
                            f"[系统通知：白板底部已弹出动手挑战“{hp}”，但你还没有开口。"
                            "请用一句自然口语邀请学生动手试一下，说完停下等学生操作。]"
                        ),
                        priority=2,
                        grace_s=2.0,
                        require_silence_since=after_send_ts,
                        consume_budget=False,
                        respect_question_wait=False,
                    )
                elif (
                    name == "operate_stage_control"
                    and result.get("ok")
                    and scheduling == "SILENT"
                    and not arbiter.in_question_wait_window()
                    and arbiter.phase != DialoguePhase.AWAITING_HANDOFF
                ):
                    op = str(result.get("operation") or args.get("operation") or "operate")
                    tgt = str(result.get("target") or args.get("target") or "")
                    live_dom = (result.get("live_stage") or {}).get("live_dom") or {}
                    readouts = live_dom.get("readouts") if isinstance(live_dom, dict) else []
                    readout_txt = " / ".join(str(r) for r in (readouts or [])[:3]) or "画面已更新"
                    nudge = (
                        f"[系统通知：你刚刚在白板上执行了 {op}({tgt})，当前读数：{readout_txt}。"
                        "请用一两句话点出这个变化说明了什么；如果已经讲过就不要重复。]"
                    )
                    self._schedule_narration_watchdog(session, since_ts=call_ts, nudge_text=nudge)
                elif name == "consult_problem_solver" and result.get("ok"):
                    hint_l1 = str(result.get("unlocked_hint_l1") or "").strip()
                    nudge = (
                        f"[系统通知：后台解题模型已完成验算"
                        f"{f'（L1 引导：{hint_l1}）' if hint_l1 else ''}。"
                        "请结合白板把关键思路或第一步启发讲给学生，不要剧透最终答案。]"
                    )
                    self._schedule_narration_watchdog(
                        session, since_ts=after_send_ts, nudge_text=nudge, key="narration:solver"
                    )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            cleaned = self._scrub(exc)
            logger.warning("Gemini Live tool call failed: %s", cleaned)
            with suppress(Exception):
                await session._send_json(make_event("error", detail=f"工具执行异常: {cleaned}"))

    async def _execute_single_tool(
        self,
        name: str,
        args: dict[str, Any],
        session: RealtimeVoiceSession,
        *,
        snapshot: VoiceTaskSnapshot | None = None,
    ) -> dict[str, Any]:
        cap = self.capabilities.get(name)
        if cap is not None:
            return await session.tool_bridge.run(
                name,
                lambda: cap.execute_voice(args, session, snapshot=snapshot),
                on_barge_in=cap.voice_meta.on_barge_in,
            )
        return await session.tool_bridge.invoke_registry_tool(name, args)

    async def close(self) -> None:
        self._closing = True
        self._standby = False
        if self._idle_watchdog_task is not None and not self._idle_watchdog_task.done():
            self._idle_watchdog_task.cancel()
            with suppress(asyncio.CancelledError, Exception):
                await self._idle_watchdog_task
        self._idle_watchdog_task = None
        if self._commentary is not None:
            await self._commentary.close()
        self._commentary = None
        cancelled_tools = self._cancel_tool_tasks(respect_keep_policy=False)
        for task in cancelled_tools:
            with suppress(asyncio.CancelledError, Exception):
                await task
        if self._recv_task is not None and not self._recv_task.done():
            self._recv_task.cancel()
            with suppress(asyncio.CancelledError):
                await self._recv_task
        self._recv_task = None
        if self._ws is not None:
            with suppress(Exception):
                await self._ws.close()
        self._ws = None
