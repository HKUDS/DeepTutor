"""Adapter bridging browser realtime sessions with a reverse-connected GPU voice worker."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from ..protocol import SessionState, TurnPolicy
from ..worker_hub import get_gpu_worker_hub
from .base import BaseRealtimeVoiceAdapter
from .local_duplex import LocalDuplexAdapter

if TYPE_CHECKING:
    from ..session import RealtimeVoiceSession

logger = logging.getLogger(__name__)


class _StageSessionProxy:
    """Proxies stage & caption emissions while routing speech synthesis to the GPU worker."""

    def __init__(self, session: RealtimeVoiceSession) -> None:
        self._session = session
        self._hub = get_gpu_worker_hub()
        self._sentence_buf: str = ""

    def __getattr__(self, name: str) -> Any:
        return getattr(self._session, name)

    async def set_state(self, new_state: SessionState, *, reason: str = "") -> None:
        await self._session.set_state(new_state, reason=reason)

    async def apply_turn_policy(self, policy: TurnPolicy) -> None:
        await self._session.apply_turn_policy(policy)
        await self._hub.send_json_to_worker(
            {"type": "vad.config", "vad_silence_ms": policy.pause_grace_ms}
        )

    async def enqueue_audio(self, pcm_chunk: bytes) -> None:
        # Suppress local 440Hz cue tone; real voice audio streams from the GPU worker.
        return

    async def emit_transcript(
        self,
        text: str,
        *,
        role: str = "assistant",
        final: bool = False,
        turn_id: int | None = None,
    ) -> None:
        await self._session.emit_transcript(text, role=role, final=final, turn_id=turn_id)
        if role == "assistant":
            self._sentence_buf += text
            if final:
                spoken = self._sentence_buf.strip()
                self._sentence_buf = ""
                if spoken:
                    await self._hub.send_json_to_worker(
                        {
                            "type": "tts.speak",
                            "turn_id": turn_id if turn_id is not None else self._session.turn_seq,
                            "text": spoken,
                        }
                    )

    def reset_buffer(self) -> None:
        self._sentence_buf = ""


class ReverseWorkerAdapter(BaseRealtimeVoiceAdapter):
    """Uses a reverse-connected RTX 2060 GPU worker for VAD/ASR/TTS and LocalDuplex for canvas."""

    name = "reverse_gpu_worker"

    def __init__(self) -> None:
        self._hub = get_gpu_worker_hub()
        self._stage_driver = LocalDuplexAdapter(chunk_delay_s=0.04)
        self._session: RealtimeVoiceSession | None = None
        self._proxy: _StageSessionProxy | None = None

    async def connect(self, session: RealtimeVoiceSession) -> None:
        self._session = session
        self._proxy = _StageSessionProxy(session)
        self._hub.bind_session(
            on_event=self._handle_worker_event,
            on_audio=self._handle_worker_audio,
        )
        await self._hub.send_json_to_worker(
            {
                "type": "session.init",
                "vad_silence_ms": session.turn_policy.pause_grace_ms,
                "sample_rate_in": 16000,
                "sample_rate_out": 24000,
            }
        )

    async def handle_audio(self, pcm_bytes: bytes, session: RealtimeVoiceSession) -> None:
        await self._hub.send_audio_to_worker(pcm_bytes)

    async def handle_text(self, text: str, session: RealtimeVoiceSession, turn_id: int) -> None:
        target = self._proxy or session
        if self._proxy is not None:
            self._proxy.reset_buffer()
        await self._stage_driver.handle_text(text, target, turn_id)  # type: ignore[arg-type]

    async def handle_ui_event(
        self,
        event_name: str,
        payload: dict[str, Any],
        session: RealtimeVoiceSession,
        turn_id: int,
    ) -> None:
        target = self._proxy or session
        if self._proxy is not None:
            self._proxy.reset_buffer()
        await self._stage_driver.handle_ui_event(event_name, payload, target, turn_id)  # type: ignore[arg-type]

    async def handle_barge_in(self, session: RealtimeVoiceSession) -> None:
        if self._proxy is not None:
            self._proxy.reset_buffer()
        await self._hub.send_json_to_worker({"type": "tts.cancel"})

    async def _handle_worker_event(self, msg: dict[str, Any]) -> None:
        session = self._session
        if session is None:
            return
        msg_type = str(msg.get("type") or "")
        if msg_type == "vad.speech_started":
            if session.state in {SessionState.SPEAKING, SessionState.THINKING}:
                await session.handle_barge_in(reason="gpu_vad_barge_in")
        elif msg_type == "asr.partial":
            partial = str(msg.get("text") or "").strip()
            if partial:
                await session.emit_transcript(partial, role="user", final=False)
        elif msg_type == "asr.final":
            text = str(msg.get("text") or "").strip()
            if text:
                await session.handle_text_input(text)

    async def _handle_worker_audio(self, pcm24k: bytes) -> None:
        session = self._session
        if session is None or not pcm24k:
            return
        if session.state != SessionState.SPEAKING:
            await session.set_state(SessionState.SPEAKING, reason="gpu_tts_audio")
        await session.enqueue_audio(pcm24k)

    async def close(self) -> None:
        self._hub.unbind_session(self._handle_worker_event)
        self._session = None
        self._proxy = None
