"""Provider-agnostic remote full-duplex WebSocket adapter (e.g. remote GPU MiniCPM-o / OpenAI Realtime)."""

from __future__ import annotations

import asyncio
import base64
from contextlib import suppress
import json
import logging
from typing import TYPE_CHECKING, Any

from ..capabilities import build_voice_capabilities, render_openai_tools
from ..protocol import SessionState, make_event
from .base import BaseRealtimeVoiceAdapter

if TYPE_CHECKING:
    from ..session import RealtimeVoiceSession

logger = logging.getLogger(__name__)


class RemoteOmniRealtimeAdapter(BaseRealtimeVoiceAdapter):
    """Connects to an OpenAI-Realtime-compatible or remote GPU open-source duplex endpoint."""

    name = "remote_omni"

    @staticmethod
    def _render_realtime_tools(capabilities: dict[str, Any]) -> list[dict[str, Any]]:
        """Flatten standard OpenAI tool schemas into OpenAI Realtime session.update shape."""
        flattened: list[dict[str, Any]] = []
        for schema in render_openai_tools(capabilities):
            fn = schema.get("function") if isinstance(schema.get("function"), dict) else schema
            name = str(fn.get("name") or "").strip()
            if not name:
                continue
            flattened.append(
                {
                    "type": "function",
                    "name": name,
                    "description": str(fn.get("description") or ""),
                    "parameters": fn.get("parameters") or {"type": "object", "properties": {}},
                }
            )
        return flattened

    def __init__(
        self,
        *,
        endpoint_url: str,
        api_key: str = "",
        model: str = "",
        voice: str = "",
    ) -> None:
        self.endpoint_url = endpoint_url.strip()
        self.api_key = api_key
        self.model = model
        self.voice = voice
        self._ws: Any = None
        self._recv_task: asyncio.Task[None] | None = None
        self._capabilities = build_voice_capabilities()

    async def connect(self, session: RealtimeVoiceSession) -> None:
        if not self.endpoint_url:
            raise ValueError("remote_omni adapter requires endpoint_url")
        import websockets

        headers: dict[str, str] = {}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        self._ws = await websockets.connect(
            self.endpoint_url,
            additional_headers=headers or None,
            max_size=16 * 1024 * 1024,
        )
        await self._send_upstream(
            {
                "type": "session.update",
                "session": {
                    "model": self.model or "default",
                    "voice": self.voice or "alloy",
                    "input_audio_format": "pcm16",
                    "output_audio_format": "pcm16",
                    "turn_detection": {"type": "server_vad"},
                    "tools": self._render_realtime_tools(self._capabilities),
                },
            }
        )
        self._recv_task = asyncio.create_task(self._receive_loop(session))

    async def handle_text(self, text: str, session: RealtimeVoiceSession, turn_id: int) -> None:
        await self._send_upstream(
            {
                "type": "conversation.item.create",
                "item": {
                    "type": "message",
                    "role": "user",
                    "content": [{"type": "input_text", "text": text}],
                },
            }
        )
        await self._send_upstream({"type": "response.create"})

    async def handle_audio(self, pcm_bytes: bytes, session: RealtimeVoiceSession) -> None:
        await self._send_upstream(
            {
                "type": "input_audio_buffer.append",
                "audio": base64.b64encode(pcm_bytes).decode("ascii"),
            }
        )

    async def handle_ui_event(
        self,
        event_name: str,
        payload: dict[str, Any],
        session: RealtimeVoiceSession,
        turn_id: int,
    ) -> None:
        summary = (
            f"[Stage UI Event] event={event_name} payload={json.dumps(payload, ensure_ascii=False)}"
        )
        await self.handle_text(summary, session, turn_id)

    async def handle_barge_in(self, session: RealtimeVoiceSession) -> None:
        await self._send_upstream({"type": "response.cancel"})
        await self._send_upstream({"type": "input_audio_buffer.clear"})

    async def _send_upstream(self, payload: dict[str, Any]) -> None:
        if self._ws is None:
            return
        await self._ws.send(json.dumps(payload, ensure_ascii=False))

    async def _receive_loop(self, session: RealtimeVoiceSession) -> None:
        try:
            async for raw in self._ws:
                if isinstance(raw, bytes):
                    await session.enqueue_audio(raw)
                    continue
                msg = json.loads(raw)
                msg_type = str(msg.get("type") or "")
                if msg_type == "response.audio.delta" and msg.get("delta"):
                    await session.set_state(SessionState.SPEAKING, reason="remote_audio_delta")
                    await session.enqueue_audio(base64.b64decode(msg["delta"]))
                elif msg_type == "response.audio_transcript.delta" and msg.get("delta"):
                    await session.emit_transcript(str(msg["delta"]), role="assistant", final=False)
                elif msg_type == "response.audio_transcript.done":
                    await session.emit_transcript(
                        str(msg.get("transcript") or ""), role="assistant", final=True
                    )
                elif msg_type == "input_audio_buffer.speech_started":
                    await session.handle_barge_in(reason="remote_vad_barge_in")
                elif msg_type == "response.function_call_arguments.done":
                    await self._dispatch_tool_call(msg, session)
                elif msg_type == "error":
                    await session._send_json(make_event("error", detail=msg.get("error")))
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Remote omni receive loop ended: %s", exc)

    async def _dispatch_tool_call(self, msg: dict[str, Any], session: RealtimeVoiceSession) -> None:
        name = str(msg.get("name") or "")
        try:
            args = json.loads(msg.get("arguments") or "{}")
        except json.JSONDecodeError:
            args = {}
        if not isinstance(args, dict):
            args = {}
        cap = self._capabilities.get(name)
        if cap is not None:
            result = await session.tool_bridge.run(
                name,
                lambda: cap.execute_voice(args, session),
                on_barge_in=cap.voice_meta.on_barge_in,
            )
            call_id = str(msg.get("call_id") or "")
            if call_id and self._ws is not None:
                await self._send_upstream(
                    {
                        "type": "conversation.item.create",
                        "item": {
                            "type": "function_call_output",
                            "call_id": call_id,
                            "output": json.dumps(result, ensure_ascii=False, default=str),
                        },
                    }
                )
        else:
            await session.tool_bridge.invoke_registry_tool(name, args)

    async def close(self) -> None:
        if self._recv_task is not None and not self._recv_task.done():
            self._recv_task.cancel()
            with suppress(asyncio.CancelledError):
                await self._recv_task
        if self._ws is not None:
            with suppress(Exception):
                await self._ws.close()
        self._ws = None
