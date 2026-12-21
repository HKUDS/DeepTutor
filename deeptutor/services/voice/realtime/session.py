"""Unified realtime voice & co-control session state machine."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from contextlib import suppress
import hashlib
import logging
import time
from typing import Any

from .history_recorder import RealtimeHistoryRecorder, clean_voice_transcript_text
from .orchestrator import MultiLayerTeachingOrchestrator, resolve_layer_summary
from .protocol import (
    SessionState,
    StageOverlayAction,
    StageSandboxAction,
    TurnPolicy,
    make_event,
)
from .stage_controller import StageController
from .tool_bridge import RealtimeToolBridge

logger = logging.getLogger(__name__)

JsonSender = Callable[[dict[str, Any]], Awaitable[None]]
AudioSender = Callable[[bytes], Awaitable[None]]


class RealtimeVoiceSession:
    """Single unified realtime session with adaptive turn policy & barge-in."""

    def __init__(
        self,
        *,
        send_json: JsonSender,
        send_audio: AudioSender | None = None,
        tool_bridge: RealtimeToolBridge | None = None,
        stage: StageController | None = None,
        orchestrator: MultiLayerTeachingOrchestrator | None = None,
    ) -> None:
        self._send_json = send_json
        self._send_audio = send_audio
        self.tool_bridge = tool_bridge or RealtimeToolBridge()
        self.stage = stage or StageController()
        self.orchestrator = orchestrator or MultiLayerTeachingOrchestrator()
        self.history: RealtimeHistoryRecorder | None = None
        self.learning_journal_store: Any = None
        self.handoff_spoken_delay_s: float | None = None
        self.isolated_profile: bool = False
        self.teaching_style: str = "adaptive"  # "adaptive" | "lecture_first" | "socratic"
        self.pause_tolerance: str = "balanced"  # "fast" | "balanced" | "patient"
        self.persona_name: str = ""
        self.custom_instruction: str = ""
        self.knowledge_bases: list[str] = []
        self.media_items: list[dict[str, Any]] = []
        self.latest_video_frame: dict[str, str] | None = None
        self.initial_context_text: str = ""
        self.layer_summary: dict[str, dict[str, Any]] = {}
        self.recent_turns: list[tuple[str, str]] = []

        self.state: SessionState = SessionState.IDLE
        self.turn_policy: TurnPolicy = TurnPolicy()
        self.hint_level: int = 1
        self.hint_ladder: list[str] = []
        self.thinking_mode: str = "auto"
        self.proactive_video: bool = True
        self.standby_active: bool = False

        self.client_audio_playing: bool = False
        self.client_audio_until_ts: float = 0.0
        self._last_stage_frame_ts: float = 0.0
        self._last_video_digest_by_source: dict[str, tuple[str, float]] = {}

        self._adapter: Any = None
        self._turn_seq: int = 0
        self._turn_task: asyncio.Task[None] | None = None
        self._grace_task: asyncio.Task[None] | None = None
        self._end_task: asyncio.Task[None] | None = None
        self._bg_stage_tasks: set[asyncio.Task[Any]] = set()
        self._stage_build_gen: int = 0
        self._audio_queue: asyncio.Queue[bytes] = asyncio.Queue()
        self._audio_pump_task: asyncio.Task[None] | None = None
        self._closed: bool = False

    @property
    def turn_seq(self) -> int:
        return self._turn_seq

    def attach_adapter(self, adapter: Any) -> None:
        self._adapter = adapter

    def update_client_playback(self, *, playing: bool, remaining_ms: int = 0) -> None:
        """Record browser speaker playback state so background wakeups never cut off audio."""
        self.client_audio_playing = bool(playing)
        if playing and remaining_ms > 0:
            self.client_audio_until_ts = time.time() + min(15.0, remaining_ms / 1000.0)
        elif not playing:
            self.client_audio_until_ts = 0.0

    def is_speaker_busy(self) -> bool:
        if self.state == SessionState.SPEAKING:
            return True
        if not self._audio_queue.empty():
            return True
        if self.client_audio_playing and time.time() < self.client_audio_until_ts + 0.15:
            return True
        return False

    async def bind_context(
        self,
        *,
        session_id: str | None = None,
        workspace_id: str = "",
        knowledge_bases: list[str] | None = None,
        default_pause_grace_ms: int | None = None,
    ) -> None:
        """Bind standard chat history persistence, workspace KBs, and layer info."""
        if self.history is None or (session_id and session_id != self.history.session_id):
            self.history = RealtimeHistoryRecorder(
                session_id=session_id,
                workspace_id=workspace_id,
            )
            self.initial_context_text = await self.history.load_recent_context()
        elif workspace_id:
            self.history.workspace_id = workspace_id

        if knowledge_bases is not None:
            self.knowledge_bases = [str(k).strip() for k in knowledge_bases if str(k).strip()]
        if not self.layer_summary:
            with suppress(Exception):
                self.layer_summary = resolve_layer_summary()
        if default_pause_grace_ms:
            self.turn_policy = TurnPolicy(
                pause_grace_ms=max(300, int(default_pause_grace_ms)),
                allow_proactive_hint=self.turn_policy.allow_proactive_hint,
                scaffolding_level=self.turn_policy.scaffolding_level,
                reason="configured_default",
            )

    def _remember_turn(self, role: str, text: str) -> None:
        cleaned = str(text or "").strip()
        if not cleaned:
            return
        self.recent_turns.append((role, cleaned[:280]))
        if len(self.recent_turns) > 12:
            self.recent_turns = self.recent_turns[-12:]

    def format_recent_context(self) -> str:
        lines: list[str] = []
        if self.initial_context_text:
            lines.append(self.initial_context_text)
        for role, content in self.recent_turns[-8:]:
            label = "学生" if role == "user" else "导师"
            lines.append(f"{label}: {content}")
        return "\n".join(lines).strip()

    async def _persist_user_turn(
        self, content: str, *, attachments: list[dict[str, Any]] | None = None
    ) -> None:
        self._remember_turn("user", content)
        if self.history is None:
            return
        try:
            sid, newly_created = await self.history.record_user_turn(
                content, attachments=attachments
            )
            if sid:
                if newly_created:
                    await self._send_json(make_event("session.bound", session_id=sid))
                await self._send_json(make_event("history.saved", session_id=sid, role="user"))
        except Exception as exc:
            logger.debug("Realtime user history persistence failed: %s", exc)

    async def finalize_user_voice_turn(self, text: str) -> None:
        cleaned = clean_voice_transcript_text(text)
        if not cleaned:
            return
        await self.emit_transcript(cleaned, role="user", final=True)
        await self._persist_user_turn(cleaned)

    async def finalize_assistant_turn(self, text: str) -> None:
        cleaned = clean_voice_transcript_text(text)
        if not cleaned:
            return
        self._remember_turn("assistant", cleaned)
        if self.history is None:
            return
        try:
            sid, newly_created = await self.history.record_assistant_turn(
                cleaned,
                stage_scene_id=self.stage.snapshot.scene_id,
                layers=self.layer_summary,
            )
            if sid:
                if newly_created:
                    await self._send_json(make_event("session.bound", session_id=sid))
                await self._send_json(make_event("history.saved", session_id=sid, role="assistant"))
        except Exception as exc:
            logger.debug("Realtime assistant history persistence failed: %s", exc)

    async def request_graceful_end(self, reason: str = "user_voice_exit") -> None:
        """Allow brief farewell audio to finish draining before closing the session."""
        if self._end_task is not None and not self._end_task.done():
            return

        async def _delayed_end() -> None:
            try:
                await asyncio.sleep(0.35)
                for _ in range(8):
                    if self._closed:
                        return
                    if not self.is_speaker_busy():
                        break
                    await asyncio.sleep(0.2)
                if not self._closed:
                    await self._send_json(make_event("session.ended", reason=reason))
            except asyncio.CancelledError:
                return

        self._end_task = asyncio.create_task(_delayed_end())

    async def start(self) -> None:
        if self._send_audio is not None and self._audio_pump_task is None:
            self._audio_pump_task = asyncio.create_task(self._pump_audio())
        await self.set_state(SessionState.LISTENING, reason="session_started")
        await self.apply_turn_policy(self.turn_policy)

    async def set_state(self, new_state: SessionState, *, reason: str = "") -> None:
        self.state = new_state
        await self._send_json(
            make_event(
                "state.change",
                state=new_state.value,
                owner=self.stage.snapshot.owner,
                reason=reason,
            )
        )

    async def apply_turn_policy(self, policy: TurnPolicy) -> None:
        self.turn_policy = policy
        await self._send_json(make_event("turn.policy", **policy.to_payload()))

    async def emit_transcript(
        self,
        text: str,
        *,
        role: str = "assistant",
        final: bool = False,
        turn_id: int | None = None,
    ) -> None:
        cleaned = clean_voice_transcript_text(text) if final else text
        await self._send_json(
            make_event(
                "transcript.delta",
                role=role,
                text=cleaned,
                final=final,
                turn_id=turn_id if turn_id is not None else self._turn_seq,
            )
        )

    async def emit_overlay(self, action: StageOverlayAction) -> None:
        await self._send_json(self.stage.build_overlay_event(action))

    async def emit_sandbox(self, action: StageSandboxAction) -> None:
        await self._send_json(self.stage.build_sandbox_event(action))
        if action.action == "handoff":
            await self.set_state(SessionState.WAITING_HANDOFF, reason="stage_handoff")
            if not self._schedule_spoken_handoff_hint():
                self._schedule_grace_hint()

    async def emit_visualizer(
        self,
        *,
        renderer: str,
        payload: dict[str, Any],
        presentation: dict[str, Any] | None = None,
    ) -> None:
        await self._send_json(
            self.stage.build_visualizer_event(
                renderer=renderer, payload=payload, presentation=presentation
            )
        )

    async def enqueue_audio(self, pcm_chunk: bytes) -> None:
        if self._closed or self._send_audio is None or not pcm_chunk:
            return
        # Track approximate 24kHz PCM16 duration (48000 bytes/sec) for speaker busy guard
        dur_s = len(pcm_chunk) / 48000.0
        now = time.time()
        base = max(now, self.client_audio_until_ts)
        self.client_audio_until_ts = min(now + 14.0, base + dur_s)
        self.client_audio_playing = True
        await self._audio_queue.put(pcm_chunk)

    def clear_audio_queue(self) -> int:
        cleared = 0
        self.client_audio_playing = False
        self.client_audio_until_ts = 0.0
        while not self._audio_queue.empty():
            with suppress(asyncio.QueueEmpty):
                self._audio_queue.get_nowait()
                self._audio_queue.task_done()
                cleared += 1
        return cleared

    def set_hint_ladder(self, hints: list[str], *, unlock_level: int = 1) -> None:
        """Store L1-L4 progressive hints so voice never spoils L4 prematurely."""
        self.hint_ladder = list(hints)
        self.hint_level = max(1, min(unlock_level, max(1, len(hints))))

    async def reveal_next_hint(self) -> str | None:
        if not self.hint_ladder:
            return None
        idx = min(self.hint_level - 1, len(self.hint_ladder) - 1)
        hint = self.hint_ladder[idx]
        if self.hint_level < len(self.hint_ladder):
            self.hint_level += 1
        await self._send_json(
            make_event(
                "hint.triggered",
                level=idx + 1,
                text=hint,
                pause_grace_ms=self.turn_policy.pause_grace_ms,
            )
        )
        return hint

    async def handle_text_input(self, text: str) -> None:
        cleaned = str(text or "").strip()
        if not cleaned or self._closed:
            return
        self._cancel_grace_timer()
        await self._interrupt_active_turn(notify_client=False, cancel_all_tools=True)
        self._turn_seq += 1
        seq = self._turn_seq
        await self.emit_transcript(cleaned, role="user", final=True, turn_id=seq)
        await self._persist_user_turn(cleaned)
        if self._adapter is not None:
            self._turn_task = asyncio.create_task(self._run_adapter_turn(seq, "text", cleaned))

    async def handle_video_status(self, *, source: str, active: bool) -> None:
        if self._closed:
            return
        self._last_video_digest_by_source.pop(source, None)
        self.stage.set_video_feed_status(source=source, active=active)
        if self._adapter is not None and hasattr(self._adapter, "handle_video_status"):
            await self._adapter.handle_video_status(source=source, active=active, session=self)

    async def handle_video_frame(
        self, mime_type: str, b64_data: str, *, source: str = "camera"
    ) -> None:
        if self._closed or not b64_data:
            return
        clean_mime = str(mime_type or "image/jpeg").strip() or "image/jpeg"
        self.latest_video_frame = {
            "mime_type": clean_mime,
            "data": b64_data,
            "source": source,
        }
        now = time.monotonic()
        if source == "stage":
            self.stage.mark_visual_frame()
            # While user is actively screen-sharing or showing camera, avoid flooding the
            # single upstream video stream with whiteboard snapshots that overwrite their slides.
            if self.stage.snapshot.screen_share_active or self.stage.snapshot.camera_active:
                return
            if self._last_stage_frame_ts > 0.0 and (now - self._last_stage_frame_ts) < 2.4:
                return
        elif source in {"screen", "camera"}:
            self.stage.set_video_feed_status(source=source, active=True)

        digest = hashlib.blake2s(
            b64_data.encode("ascii", errors="ignore"), digest_size=12
        ).hexdigest()
        prev = self._last_video_digest_by_source.get(source)
        if prev is not None and prev[0] == digest and (now - prev[1]) < 24.0:
            return
        self._last_video_digest_by_source[source] = (digest, now)
        if source == "stage":
            self._last_stage_frame_ts = now

        if self._adapter is not None and hasattr(self._adapter, "handle_video_frame"):
            await self._adapter.handle_video_frame(clean_mime, b64_data, self)

    async def update_live_preferences(
        self,
        *,
        thinking_mode: str | None = None,
        proactive_video: bool | None = None,
        show_captions: bool | None = None,
        teaching_style: str | None = None,
        pause_tolerance: str | None = None,
    ) -> dict[str, Any]:
        """Apply live teaching preferences (CoT / video / captions / style / pause tolerance)."""
        proactive_changed = False
        style_changed = False
        pause_changed = False
        if thinking_mode is not None:
            norm = str(thinking_mode).strip().lower()
            if norm in {"auto", "on", "off"}:
                self.thinking_mode = norm
        if proactive_video is not None:
            next_pv = bool(proactive_video)
            if next_pv != self.proactive_video:
                self.proactive_video = next_pv
                proactive_changed = True
        if teaching_style is not None:
            norm_style = str(teaching_style).strip().lower()
            if norm_style in {"adaptive", "lecture_first", "socratic"} and (
                norm_style != self.teaching_style
            ):
                self.teaching_style = norm_style
                style_changed = True
        if pause_tolerance is not None:
            norm_pause = str(pause_tolerance).strip().lower()
            if norm_pause in {"fast", "balanced", "patient"} and (
                norm_pause != self.pause_tolerance
            ):
                self.pause_tolerance = norm_pause
                pause_changed = True
        if (
            (proactive_changed or style_changed or pause_changed)
            and self._adapter is not None
            and hasattr(self._adapter, "on_preferences_updated")
        ):
            await self._adapter.on_preferences_updated(
                self,
                proactive_video_changed=proactive_changed,
                teaching_style_changed=style_changed,
                pause_tolerance_changed=pause_changed,
            )
        payload: dict[str, Any] = {
            "thinking_mode": self.thinking_mode,
            "proactive_video": self.proactive_video,
            "teaching_style": self.teaching_style,
            "pause_tolerance": self.pause_tolerance,
        }
        if show_captions is not None:
            payload["show_captions"] = bool(show_captions)
        await self._send_json(make_event("session.prefs", **payload))
        return payload

    async def handle_media_upload(
        self,
        *,
        filename: str,
        mime_type: str,
        raw_bytes: bytes,
        pin_to_stage: bool = True,
        source: str = "upload",
    ) -> dict[str, Any]:
        if self._closed or not raw_bytes:
            return {"ok": False}
        self._cancel_grace_timer()
        ingested = await self.orchestrator.ingest_uploaded_media(
            self,
            filename=filename,
            mime_type=mime_type,
            raw_bytes=raw_bytes,
            pin_to_stage=pin_to_stage,
            source=source,
        )
        label = (
            f"在中央白板展示了图片：{ingested['filename']}"
            if ingested["kind"] == "image"
            else f"上传了学习资料：{ingested['filename']}"
        )
        await self._persist_user_turn(
            label,
            attachments=[ingested["attachment_record"]],
        )
        if self._adapter is not None and hasattr(self._adapter, "handle_media_input"):
            await self._adapter.handle_media_input(
                kind=ingested["kind"],
                filename=ingested["filename"],
                mime_type=ingested["mime_type"],
                b64_data=ingested["b64_data"],
                extracted_text=ingested["extracted_text"],
                session=self,
            )
        return {"ok": True, "kind": ingested["kind"], "filename": ingested["filename"]}

    async def handle_audio_input(self, pcm_bytes: bytes) -> None:
        if self._closed or not pcm_bytes:
            return
        if self._adapter is not None and hasattr(self._adapter, "handle_audio"):
            await self._adapter.handle_audio(pcm_bytes, self)

    async def handle_ui_event(self, event_name: str, payload: dict[str, Any]) -> None:
        if self._closed:
            return
        self._cancel_grace_timer()
        record = self.stage.ingest_ui_event(event_name, payload)
        if not getattr(self._adapter, "handles_ui_events_natively", False):
            await self._interrupt_active_turn(notify_client=False, cancel_all_tools=True)
        self._turn_seq += 1
        seq = self._turn_seq
        if self._adapter is not None:
            self._turn_task = asyncio.create_task(self._run_adapter_turn(seq, "ui_event", record))

    async def handle_barge_in(self, *, reason: str = "user_barge_in") -> dict[str, Any]:
        """Interrupt speech & background tools immediately and return to LISTENING."""
        self._cancel_grace_timer()
        self._turn_seq += 1
        cleared_audio, cancelled_tools = await self._interrupt_active_turn(
            notify_client=True, reason=reason
        )
        if self._adapter is not None and hasattr(self._adapter, "handle_barge_in"):
            await self._adapter.handle_barge_in(self)
        await self.set_state(SessionState.LISTENING, reason=reason)
        return {
            "cleared_audio_chunks": cleared_audio,
            "cancelled_tools": cancelled_tools,
            "state": self.state.value,
        }

    async def _run_adapter_turn(self, seq: int, kind: str, payload: Any) -> None:
        try:
            await self.set_state(SessionState.THINKING, reason=f"{kind}_received")
            if kind == "text":
                await self._adapter.handle_text(payload, self, seq)
            elif kind == "ui_event":
                await self._adapter.handle_ui_event(payload["event"], payload["payload"], self, seq)
            if seq == self._turn_seq and self.state == SessionState.SPEAKING:
                next_state = (
                    SessionState.WAITING_HANDOFF
                    if self.stage.snapshot.owner == "user"
                    else SessionState.LISTENING
                )
                await self.set_state(next_state, reason="turn_completed")
                if next_state == SessionState.WAITING_HANDOFF:
                    if not self._schedule_spoken_handoff_hint():
                        self._schedule_grace_hint()
        except asyncio.CancelledError:
            logger.debug("Turn %s cancelled by barge-in or newer input", seq)
            raise
        except Exception as exc:
            logger.exception("Realtime adapter turn error")
            await self._send_json(make_event("error", detail=str(exc)))
            await self.set_state(SessionState.LISTENING, reason="error_recovered")

    async def _interrupt_active_turn(
        self,
        *,
        notify_client: bool,
        reason: str = "interrupted",
        cancel_all_tools: bool = False,
    ) -> tuple[int, int]:
        if notify_client and self.state in {
            SessionState.SPEAKING,
            SessionState.THINKING,
            SessionState.WAITING_HANDOFF,
        }:
            await self.set_state(SessionState.INTERRUPTED, reason=reason)
        cleared_audio = self.clear_audio_queue()
        if cancel_all_tools:
            cancelled_tools = await self.tool_bridge.cancel_active()
        else:
            cancelled_tools = await self.tool_bridge.cancel_on_barge_in()
        if self._turn_task is not None and not self._turn_task.done():
            self._turn_task.cancel()
            with suppress(asyncio.CancelledError):
                await self._turn_task
        self._turn_task = None
        return cleared_audio, cancelled_tools

    def _schedule_spoken_handoff_hint(self) -> bool:
        if not self.turn_policy.allow_proactive_hint or self._adapter is None:
            return False
        get_arbiter = getattr(self._adapter, "_get_commentary", None)
        if not callable(get_arbiter):
            return False
        arbiter = get_arbiter(self)
        if not hasattr(arbiter, "enter_handoff"):
            return False

        async def _supply_hint() -> str | None:
            hint = await self.reveal_next_hint()
            if hint is None:
                fallback = "不着急，可以按你的直觉先拖一下滑块或说说你的想法。"
                await self._send_json(
                    make_event(
                        "hint.triggered",
                        level=1,
                        text=fallback,
                        pause_grace_ms=self.turn_policy.pause_grace_ms,
                    )
                )
                return fallback
            return hint

        arbiter.enter_handoff(
            hint_supplier=_supply_hint,
            delay_s=self.handoff_spoken_delay_s,
            max_spoken_hints=2,
        )
        return True

    def _cancel_grace_timer(self) -> None:
        if self._grace_task is not None and not self._grace_task.done():
            self._grace_task.cancel()
        self._grace_task = None

    def _schedule_grace_hint(self) -> None:
        self._cancel_grace_timer()
        if not self.turn_policy.allow_proactive_hint:
            return
        delay_s = max(0.1, self.turn_policy.pause_grace_ms / 1000.0)

        async def _wait_and_hint() -> None:
            try:
                await asyncio.sleep(delay_s)
                if self._closed or self.state not in {
                    SessionState.WAITING_HANDOFF,
                    SessionState.LISTENING,
                }:
                    return
                hint = await self.reveal_next_hint()
                if hint is None:
                    await self._send_json(
                        make_event(
                            "hint.triggered",
                            level=1,
                            text="不着急，可以按你的直觉先试着操作或说一句思路。",
                            pause_grace_ms=self.turn_policy.pause_grace_ms,
                        )
                    )
            except asyncio.CancelledError:
                return

        self._grace_task = asyncio.create_task(_wait_and_hint())

    async def _pump_audio(self) -> None:
        while not self._closed:
            chunk = await self._audio_queue.get()
            try:
                if self._send_audio is not None:
                    await self._send_audio(chunk)
            finally:
                self._audio_queue.task_done()

    async def close(self) -> None:
        self._closed = True
        self._cancel_grace_timer()
        if self._end_task is not None and not self._end_task.done():
            self._end_task.cancel()
            with suppress(asyncio.CancelledError):
                await self._end_task
        for task in list(self._bg_stage_tasks):
            if not task.done():
                task.cancel()
        if self._bg_stage_tasks:
            await asyncio.gather(*list(self._bg_stage_tasks), return_exceptions=True)
            self._bg_stage_tasks.clear()
        await self._interrupt_active_turn(notify_client=False, cancel_all_tools=True)
        if self._audio_pump_task is not None and not self._audio_pump_task.done():
            self._audio_pump_task.cancel()
            with suppress(asyncio.CancelledError):
                await self._audio_pump_task
        if self.history is not None and hasattr(self.history, "close"):
            await self.history.close()
        if self._adapter is not None and hasattr(self._adapter, "close"):
            await self._adapter.close()
