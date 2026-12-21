"""Unit & WebSocket integration tests for realtime voice & co-control stage."""

from __future__ import annotations

import asyncio
import base64
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from deeptutor.api.router_index import INDEX_PATH, source_fingerprint
from deeptutor.services.config.model_catalog import (
    ModelCatalogService,
    get_realtime_voice_config,
    redact_catalog_secrets,
    restore_catalog_secrets,
)
from deeptutor.services.voice.realtime import (
    RealtimeToolBridge,
    RealtimeVoiceSession,
    SessionState,
    TurnPolicy,
)
from deeptutor.services.voice.realtime.protocol import StageSandboxAction


class RealtimeSessionBehaviorTests(unittest.IsolatedAsyncioTestCase):
    async def test_turn_policy_grace_triggers_hint_without_interrupting(self) -> None:
        events: list[dict] = []

        async def capture(ev: dict) -> None:
            events.append(ev)

        session = RealtimeVoiceSession(send_json=capture)
        await session.start()
        await session.apply_turn_policy(
            TurnPolicy(pause_grace_ms=140, allow_proactive_hint=True, reason="recitation_grace")
        )
        session.set_hint_ladder(["L1: 先看开头字母 m", "L2: mitigate"])
        await session.emit_sandbox(
            StageSandboxAction(action="handoff", scene_id="cloze", prompt="请继续背诵")
        )
        self.assertEqual(session.state, SessionState.WAITING_HANDOFF)
        await asyncio.sleep(0.28)

        hint_events = [e for e in events if e.get("type") == "hint.triggered"]
        self.assertGreaterEqual(len(hint_events), 1)
        self.assertIn("mitigate" if hint_events[0]["level"] == 2 else "L1", hint_events[0]["text"])
        await session.close()

    async def test_barge_in_clears_audio_queue_and_cancels_inflight_tool(self) -> None:
        events: list[dict] = []
        cancelled = False

        async def capture(ev: dict) -> None:
            events.append(ev)

        sent_audio: list[bytes] = []

        async def slow_audio_sender(chunk: bytes) -> None:
            sent_audio.append(chunk)
            await asyncio.sleep(0.5)

        bridge = RealtimeToolBridge(filler_delay_ms=50)
        session = RealtimeVoiceSession(
            send_json=capture, send_audio=slow_audio_sender, tool_bridge=bridge
        )
        await session.start()
        await session.enqueue_audio(b"\x01\x02" * 100)
        await asyncio.sleep(0.02)
        await session.enqueue_audio(b"\x03\x04" * 100)
        await session.enqueue_audio(b"\x05\x06" * 100)

        async def slow_tool() -> dict:
            nonlocal cancelled
            try:
                await asyncio.sleep(5.0)
                return {"ok": True}
            except asyncio.CancelledError:
                cancelled = True
                raise

        tool_task = asyncio.create_task(bridge.run("slow_lookup", slow_tool))
        await asyncio.sleep(0.08)
        self.assertEqual(bridge.active_count, 1)

        ack = await session.handle_barge_in(reason="test_barge_in")
        with self.assertRaises(asyncio.CancelledError):
            await tool_task

        self.assertTrue(cancelled)
        self.assertEqual(ack["cleared_audio_chunks"], 2)
        self.assertEqual(ack["cancelled_tools"], 1)
        self.assertEqual(session.state, SessionState.LISTENING)
        await session.close()


class RealtimeWebSocketAndCatalogTests(unittest.TestCase):
    def test_model_catalog_realtime_voice_secret_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            svc = ModelCatalogService(Path(tmpdir) / "model_catalog.json")
            catalog = svc.load()
            self.assertNotIn("realtime_voice", catalog["services"])
            catalog["services"]["realtime_voice"] = {
                "profiles": [
                    {
                        "name": "Remote GPU MiniCPM-o",
                        "provider": "remote_omni",
                        "endpoint_url": "ws://192.168.1.50:8765/realtime",
                        "api_key": "rt-secret-token",
                        "models": [{"model": "minicpm-o-4.5", "voice": "default"}],
                    }
                ]
            }
            saved = svc.save(catalog)
            redacted = redact_catalog_secrets(saved)
            self.assertEqual(
                redacted["services"]["realtime_voice"]["profiles"][0]["api_key"], "***"
            )
            restored = restore_catalog_secrets(redacted, saved)
            self.assertEqual(
                restored["services"]["realtime_voice"]["profiles"][0]["api_key"],
                "rt-secret-token",
            )
            resolved = get_realtime_voice_config(saved)
            self.assertTrue(resolved["configured"])
            self.assertEqual(resolved["provider"], "remote_omni")
            self.assertEqual(resolved["endpoint_url"], "ws://192.168.1.50:8765/realtime")

    def test_router_index_fingerprint_matches(self) -> None:
        recorded = json.loads(INDEX_PATH.read_text(encoding="utf-8"))["fingerprint"]
        self.assertEqual(recorded, source_fingerprint())

    def test_websocket_bidirectional_cocontrol_and_barge_in(self) -> None:
        from deeptutor.api.main import app
        from deeptutor.services.session.sqlite_store import SQLiteSessionStore

        async def _fake_complete(*_args, **_kwargs) -> str:
            return ""

        with (
            tempfile.TemporaryDirectory() as tmpdir,
            patch(
                "deeptutor.services.voice.realtime.history_recorder.get_session_store",
                return_value=SQLiteSessionStore(db_path=Path(tmpdir) / "chat_history.db"),
            ),
            patch(
                "deeptutor.services.voice.realtime.history_recorder.LLMClient.complete",
                side_effect=_fake_complete,
            ),
            TestClient(app) as client,
        ):
            status_resp = client.get("/api/voice/realtime/status")
            self.assertEqual(status_resp.status_code, 200)
            self.assertEqual(
                status_resp.json()["available_adapters"],
                ["gemini_live", "remote_omni"],
            )

            with client.websocket_connect("/ws/voice/realtime") as ws:
                # Drain initial session.ready
                initial = []
                for _ in range(5):
                    msg = ws.receive()
                    if "text" in msg:
                        ev = json.loads(msg["text"])
                        initial.append(ev)
                        if ev.get("type") == "session.ready":
                            break
                self.assertTrue(any(e.get("type") == "session.ready" for e in initial))

                # 1. Trigger progressive co-control flow
                ws.send_text(
                    json.dumps({"type": "text.input", "text": "讲讲一次函数斜率 k 的变化"})
                )
                frames: list[dict] = []
                for _ in range(60):
                    msg = ws.receive()
                    if "text" not in msg:
                        continue
                    ev = json.loads(msg["text"])
                    frames.append(ev)
                    if ev.get("type") == "state.change" and ev.get("state") == "WAITING_HANDOFF":
                        break

                sandbox_actions = [f for f in frames if f.get("type") == "stage.sandbox"]
                overlay_actions = [f for f in frames if f.get("type") == "stage.overlay"]
                policies = [f for f in frames if f.get("type") == "turn.policy"]
                self.assertTrue(any(a.get("action") == "mount" for a in sandbox_actions))
                self.assertTrue(any(a.get("action") == "patch" for a in sandbox_actions))
                self.assertTrue(
                    any(
                        a.get("action") == "call" and a.get("method") == "setSlope"
                        for a in sandbox_actions
                    )
                )
                self.assertTrue(any(a.get("action") == "handoff" for a in sandbox_actions))
                self.assertTrue(
                    any(o.get("action") in {"spotlight", "laser"} for o in overlay_actions)
                )
                self.assertTrue(any(p.get("pause_grace_ms", 0) >= 3500 for p in policies))

                # 2. Send learner UI interaction -> AI must react with k=-1.5 context
                ws.send_text(
                    json.dumps(
                        {"type": "ui.event", "event": "slider_changed", "payload": {"k": -1.5}}
                    )
                )
                ui_reply_frames: list[dict] = []
                for _ in range(50):
                    msg = ws.receive()
                    if "text" not in msg:
                        continue
                    ev = json.loads(msg["text"])
                    ui_reply_frames.append(ev)
                    if ev.get("type") == "state.change" and ev.get("state") == "WAITING_HANDOFF":
                        break
                combined_text = "".join(
                    f.get("text", "")
                    for f in ui_reply_frames
                    if f.get("type") == "transcript.delta" and f.get("role") == "assistant"
                )
                self.assertIn("-1.5", combined_text)

                # 3. Trigger barge_in -> immediate LISTENING state ack
                ws.send_text(json.dumps({"type": "barge_in", "reason": "test_interrupt"}))
                ack_frames: list[dict] = []
                for _ in range(20):
                    msg = ws.receive()
                    if "text" not in msg:
                        continue
                    ev = json.loads(msg["text"])
                    ack_frames.append(ev)
                    if ev.get("type") == "barge_in.ack":
                        break
                self.assertTrue(any(f.get("type") == "barge_in.ack" for f in ack_frames))

    def test_starts_without_blank_board_and_mounts_free_board_on_demand(self) -> None:
        from fastapi import FastAPI

        from deeptutor.api.routers.voice_realtime import router as voice_realtime_router

        mini_app = FastAPI()
        mini_app.include_router(voice_realtime_router)
        with TestClient(mini_app) as client:
            with client.websocket_connect("/ws/voice/realtime") as ws:
                got_ready = False
                mount_ev: dict | None = None
                for _ in range(3):
                    msg = ws.receive()
                    if "text" not in msg:
                        continue
                    ev = json.loads(msg["text"])
                    if ev.get("type") == "session.ready":
                        got_ready = True
                    elif ev.get("type") == "stage.sandbox" and ev.get("action") == "mount":
                        mount_ev = ev
                self.assertTrue(got_ready)
                self.assertIsNone(mount_ev)
                ws.send_text(json.dumps({"type": "stage.free_board"}))
                for _ in range(6):
                    msg = ws.receive()
                    if "text" not in msg:
                        continue
                    ev = json.loads(msg["text"])
                    if ev.get("type") == "stage.sandbox" and ev.get("action") == "mount":
                        mount_ev = ev
                        break
                self.assertIsNotNone(mount_ev)
                assert mount_ev is not None
                self.assertEqual(mount_ev.get("scene_id"), "free_board")
                self.assertIn("free-canvas", mount_ev.get("html", ""))


class _FakeGeminiWebSocket:
    def __init__(self, incoming_frames: list[str]) -> None:
        self.sent: list[dict] = []
        self._incoming = list(incoming_frames)
        self.closed = False

    async def send(self, payload: str) -> None:
        self.sent.append(json.loads(payload))

    async def recv(self) -> str:
        return json.dumps({"setupComplete": {}})

    async def close(self) -> None:
        self.closed = True

    def __aiter__(self):
        return self

    async def __anext__(self) -> str:
        if not self._incoming:
            await asyncio.sleep(0.05)
            raise StopAsyncIteration
        return self._incoming.pop(0)


class GeminiLiveAdapterTests(unittest.IsolatedAsyncioTestCase):
    def test_select_adapter_prefers_gemini_live_when_configured(self) -> None:
        from deeptutor.api.routers.voice_realtime import _select_adapter
        from deeptutor.services.voice.realtime.adapters import GeminiLiveRealtimeAdapter

        adapter = _select_adapter(
            {
                "provider": "gemini_live",
                "api_key": "fake-test-key",
                "model": "models/gemini-4-live",
                "voice": "Aoede",
            }
        )
        self.assertIsInstance(adapter, GeminiLiveRealtimeAdapter)
        self.assertEqual(adapter.model, "models/gemini-4-live")
        self.assertEqual(adapter.voice, "Aoede")

    async def test_gemini_live_protocol_roundtrip_tools_and_redaction(self) -> None:
        from deeptutor.services.voice.realtime.adapters import GeminiLiveRealtimeAdapter

        events: list[dict] = []
        audio_out: list[bytes] = []

        async def capture_json(ev: dict) -> None:
            events.append(ev)

        async def capture_audio(chunk: bytes) -> None:
            audio_out.append(chunk)

        pcm_reply = b"\x11\x22\x33\x44" * 20
        incoming = [
            json.dumps(
                {
                    "toolCall": {
                        "functionCalls": [
                            {
                                "id": "call-1",
                                "name": "stage_sandbox",
                                "args": {"action": "mount", "scene_id": "slope_lab"},
                            },
                            {
                                "id": "call-2",
                                "name": "stage_overlay",
                                "args": {
                                    "action": "spotlight",
                                    "label": "斜率 k",
                                    "x": 50,
                                    "y": 40,
                                },
                            },
                        ]
                    }
                }
            ),
            json.dumps(
                {
                    "serverContent": {
                        "modelTurn": {
                            "parts": [
                                {"thought": True, "text": "internal thought should be hidden"},
                                {
                                    "inlineData": {
                                        "mimeType": "audio/pcm;rate=24000",
                                        "data": base64.b64encode(pcm_reply).decode("ascii"),
                                    }
                                },
                            ]
                        },
                        "outputTranscription": {"text": "斜率 k 决定直线的倾斜程度。"},
                        "turnComplete": True,
                    }
                }
            ),
        ]
        fake_ws = _FakeGeminiWebSocket(incoming)

        async def fake_connect(url: str, **kwargs):
            self.assertIn("key=fake-test-key", url)
            return fake_ws

        session = RealtimeVoiceSession(send_json=capture_json, send_audio=capture_audio)
        adapter = GeminiLiveRealtimeAdapter(
            api_key="fake-test-key",
            model="gemini-4-live",
            voice="Aoede",
        )
        session.attach_adapter(adapter)

        with patch("websockets.connect", side_effect=fake_connect):
            await adapter.connect(session)
            await session.start()
            await adapter.handle_audio(b"\x01\x00" * 160, session)
            await asyncio.sleep(0.12)
            await session.close()

        # Setup frame & 16kHz PCM audio uplink
        self.assertEqual(fake_ws.sent[0]["setup"]["model"], "models/gemini-4-live")
        self.assertTrue(
            any(
                "realtimeInput" in pkt
                and pkt["realtimeInput"]["audio"]["mimeType"] == "audio/pcm;rate=16000"
                for pkt in fake_ws.sent
            )
        )
        # Tool response sent back upstream
        tool_resps = [pkt for pkt in fake_ws.sent if "toolResponse" in pkt]
        self.assertEqual(len(tool_resps), 1)
        self.assertEqual(len(tool_resps[0]["toolResponse"]["functionResponses"]), 2)

        # Sandbox mount auto-injected preset slope_lab HTML + overlay emitted
        sandbox_mounts = [
            ev for ev in events if ev.get("type") == "stage.sandbox" and ev.get("action") == "mount"
        ]
        self.assertEqual(len(sandbox_mounts), 1)
        self.assertEqual(sandbox_mounts[0]["scene_id"], "slope_lab")
        self.assertIn("slope-slider", sandbox_mounts[0]["html"])
        self.assertTrue(any(ev.get("type") == "stage.overlay" for ev in events))

        # 24kHz PCM audio forwarded & thought text filtered
        self.assertEqual(b"".join(audio_out), pcm_reply)
        transcripts = [ev.get("text", "") for ev in events if ev.get("type") == "transcript.delta"]
        combined = "".join(transcripts)
        self.assertIn("斜率 k 决定直线的倾斜程度", combined)
        self.assertNotIn("internal thought", combined)

    async def test_gemini_live_error_scrubs_api_key(self) -> None:
        from deeptutor.services.voice.realtime.adapters import GeminiLiveRealtimeAdapter

        events: list[dict] = []

        async def capture_json(ev: dict) -> None:
            events.append(ev)

        session = RealtimeVoiceSession(send_json=capture_json)
        adapter = GeminiLiveRealtimeAdapter(api_key="super-secret-xyz")

        async def failing_connect(url: str, **kwargs):
            raise RuntimeError(f"handshake failed for {url}")

        with patch("websockets.connect", side_effect=failing_connect):
            with self.assertRaises(RuntimeError) as ctx:
                await adapter.connect(session)
        self.assertNotIn("super-secret-xyz", str(ctx.exception))
        self.assertIn("***", str(ctx.exception))

    def test_gemini_instruction_uses_central_board_and_three_layers(self) -> None:
        from deeptutor.services.voice.realtime.adapters import GeminiLiveRealtimeAdapter

        events: list[dict] = []

        async def capture(ev: dict) -> None:
            events.append(ev)

        session = RealtimeVoiceSession(send_json=capture)
        session.layer_summary = {
            "talker": {"model": "models/gemini-4-live"},
            "dispatcher": {"model": "hy4flash"},
            "thinker": {"model": "deepseek-v4-pro"},
        }
        adapter = GeminiLiveRealtimeAdapter(api_key="fake-key", model="gemini-4-live")
        instruction = adapter._build_system_instruction(session)
        self.assertIn("正中央", instruction)
        self.assertIn("绝对不要说白板在“右边”", instruction)
        self.assertIn("实时语音主导师", instruction)
        self.assertIn("后台工作模型", instruction)
        self.assertNotIn("Layer 1", instruction)
        self.assertNotIn("Layer 3", instruction)
        self.assertIn("hy4flash", instruction)
        self.assertIn("dispatch_teaching_stage", instruction)
        self.assertIn("consult_problem_solver", instruction)

    async def test_multilayer_orchestrator_media_upload_and_history_persistence(self) -> None:
        from deeptutor.services.session.sqlite_store import SQLiteSessionStore

        events: list[dict] = []

        async def capture(ev: dict) -> None:
            events.append(ev)

        async def _fake_complete(*_args, **_kwargs) -> str:
            return ""

        with tempfile.TemporaryDirectory() as tmpdir:
            store = SQLiteSessionStore(db_path=Path(tmpdir) / "chat_history.db")
            session = RealtimeVoiceSession(send_json=capture)
            try:
                with (
                    patch(
                        "deeptutor.services.voice.realtime.history_recorder.get_session_store",
                        return_value=store,
                    ),
                    patch(
                        "deeptutor.services.voice.realtime.history_recorder.LLMClient.complete",
                        side_effect=_fake_complete,
                    ),
                ):
                    await session.bind_context(session_id=None, workspace_id="")

                    # 1. Image upload mounts centered image sandbox and records user message
                    tiny_png = (
                        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
                        b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xff\xff?"
                        b"\x00\x05\xfe\x02\xfeA\x95\x00\x00\x00\x00IEND\xaeB`\x82"
                    )
                    res = await session.handle_media_upload(
                        filename="geometry.png",
                        mime_type="image/png",
                        raw_bytes=tiny_png,
                        pin_to_stage=True,
                    )
                    self.assertTrue(res["ok"])
                    self.assertEqual(res["kind"], "image")
                    self.assertTrue(
                        any(
                            ev.get("type") == "stage.sandbox"
                            and ev.get("action") == "mount"
                            and "image_point_clicked" in ev.get("html", "")
                            for ev in events
                        )
                    )
                    bound_events = [ev for ev in events if ev.get("type") == "session.bound"]
                    self.assertTrue(bound_events)
                    sid = bound_events[0]["session_id"]

                    # 2. Orchestrator runs Layer 2 + Layer 3 and populates L1-L4 hint_ladder
                    orch_res = await session.orchestrator.orchestrate_teaching_step(
                        session,
                        topic="一次函数斜率",
                        learner_question="斜率 k 为负数时怎么画？",
                        preferred_scene="slope_lab",
                    )
                    self.assertTrue(orch_res["ok"])
                    self.assertEqual(orch_res["stage"]["scene_id"], "slope_lab")
                    self.assertGreaterEqual(len(session.hint_ladder), 2)

                    # 3. Assistant turn persists into standard SQLiteSessionStore
                    await session.finalize_assistant_turn(
                        "你看正中央的斜率白板，当 k 为负数时直线向右下倾斜。"
                    )
                    saved_messages = await store.get_messages(sid)
                    self.assertGreaterEqual(len(saved_messages), 2)
                    self.assertEqual(saved_messages[0]["role"], "user")
                    self.assertEqual(saved_messages[-1]["role"], "assistant")
                    self.assertIn("正中央", saved_messages[-1]["content"])
            finally:
                await session.close()

    def test_realtime_config_get_and_put_preserves_secret_and_layers(self) -> None:
        from fastapi import FastAPI

        from deeptutor.api.routers.voice_realtime import router as voice_realtime_router

        mini_app = FastAPI()
        mini_app.include_router(voice_realtime_router)

        with tempfile.TemporaryDirectory() as tmpdir:
            isolated_svc = ModelCatalogService(Path(tmpdir) / "model_catalog.json")
            with (
                patch(
                    "deeptutor.api.routers.voice_realtime.get_model_catalog_service",
                    return_value=isolated_svc,
                ),
                patch(
                    "deeptutor.services.voice.realtime.orchestrator.get_model_catalog_service",
                    return_value=isolated_svc,
                ),
                TestClient(mini_app) as client,
            ):
                put_resp = client.put(
                    "/api/voice/realtime/config",
                    json={
                        "provider": "gemini_live",
                        "api_key": "test-live-secret-key",
                        "model": "models/gemini-4-live",
                        "voice": "Aoede",
                        "show_captions": False,
                        "default_pause_grace_ms": 1800,
                        "dispatcher_choice": "global",
                        "thinker_choice": "inherit",
                    },
                )
                self.assertEqual(put_resp.status_code, 200)
                body = put_resp.json()
                self.assertEqual(body["realtime_voice"]["api_key_masked"], "***")
                self.assertFalse(body["realtime_voice"]["show_captions"])
                self.assertEqual(body["realtime_voice"]["default_pause_grace_ms"], 1800)

                put_again = client.put(
                    "/api/voice/realtime/config",
                    json={
                        "provider": "gemini_live",
                        "api_key": "***",
                        "model": "models/gemini-3.8-live",
                        "voice": "Puck",
                        "show_captions": True,
                        "default_pause_grace_ms": 750,
                        "dispatcher_choice": "inherit",
                        "thinker_choice": "inherit",
                    },
                )
                self.assertEqual(put_again.status_code, 200)
                self.assertTrue(put_again.json()["realtime_voice"]["has_api_key"])
                self.assertEqual(
                    put_again.json()["realtime_voice"]["model"], "models/gemini-3.8-live"
                )
                self.assertTrue(put_again.json()["realtime_voice"]["show_captions"])

    async def test_frontline_stage_authority_operate_inspect_and_empty_mount_guard(self) -> None:
        from deeptutor.services.voice.realtime.adapters import GeminiLiveRealtimeAdapter

        events: list[dict] = []

        async def capture(ev: dict) -> None:
            events.append(ev)

        session = RealtimeVoiceSession(send_json=capture)
        adapter = GeminiLiveRealtimeAdapter(api_key="fake-key", model="gemini-4-live")
        session.attach_adapter(adapter)

        # 1. Empty stage inspect & operate return truthful mounted=False
        session.stage.ingest_stage_state({"mounted": False, "empty": True})
        inspected_empty = await adapter._execute_single_tool("inspect_stage_state", {}, session)
        self.assertTrue(inspected_empty["ok"])
        self.assertFalse(inspected_empty["mounted"])
        op_empty = await adapter._execute_single_tool(
            "operate_stage_control", {"operation": "click", "target": "播放"}, session
        )
        self.assertFalse(op_empty["ok"])

        # 2. Direct stage_sandbox mount mounts whiteboard immediately and clears stale empty live_dom
        rendered = await adapter._execute_single_tool(
            "stage_sandbox",
            {
                "action": "mount",
                "scene_id": "custom_slope_1",
                "html": "<html><body><svg></svg><button id='play'>▶ 播放</button></body></html>",
            },
            session,
        )
        self.assertTrue(rendered["ok"])
        self.assertEqual(rendered["scene_id"], "custom_slope_1")
        self.assertTrue(session.stage.snapshot.sandbox_mounted)
        self.assertTrue(session.stage.describe_live_stage()["mounted"])

        # 3. Empty stage_sandbox mount is rejected and never wipes existing whiteboard
        wiped = await adapter._execute_single_tool(
            "stage_sandbox",
            {"action": "mount", "scene_id": rendered["scene_id"], "html": ""},
            session,
        )
        self.assertFalse(wiped["ok"])
        self.assertTrue(session.stage.snapshot.sandbox_mounted)

        # 4. operate_stage_control emits universal action="operate" and reads live DOM + visual telemetry
        session.stage.ingest_stage_state(
            {
                "mounted": True,
                "title": "斜面重力分解",
                "buttons": [{"id": "play", "text": "▶ 播放"}],
                "controls": [{"id": "theta", "value": "30"}],
            }
        )
        await session.handle_video_frame("image/jpeg", "ZmFrZWpwZWc=", source="stage")
        op_ok = await adapter._execute_single_tool(
            "operate_stage_control",
            {"operation": "click", "target": "播放"},
            session,
        )
        self.assertTrue(op_ok["ok"])
        self.assertTrue(op_ok["live_stage"]["mounted"])
        self.assertTrue(op_ok["live_stage"]["has_recent_visual_frame"])
        self.assertTrue(
            any(
                ev.get("type") == "stage.sandbox"
                and ev.get("action") == "operate"
                and ev.get("operation") == "click"
                and ev.get("target") == "播放"
                for ev in events
            )
        )

    async def test_proactive_async_dispatch_highlight_handoff_and_watchdog(self) -> None:
        from deeptutor.services.voice.realtime.adapters import GeminiLiveRealtimeAdapter

        events: list[dict] = []
        upstream_msgs: list[dict] = []

        async def capture(ev: dict) -> None:
            events.append(ev)

        async def capture_upstream(payload: dict) -> None:
            upstream_msgs.append(payload)

        session = RealtimeVoiceSession(send_json=capture)
        adapter = GeminiLiveRealtimeAdapter(api_key="fake-key", model="gemini-4-live")
        adapter._send_upstream = capture_upstream  # type: ignore[method-assign]
        session.attach_adapter(adapter)

        async def fake_orchestrate(
            sess,
            *,
            topic,
            learner_question,
            goal="",
            preferred_scene="",
            enable_thinking=None,
            stale_check=None,
        ):
            del goal, preferred_scene, enable_thinking
            await asyncio.sleep(0.05)
            if stale_check is not None and stale_check():
                return {"ok": False, "mounted": False, "superseded": True}
            await sess.emit_sandbox(
                StageSandboxAction(
                    action="mount",
                    scene_id="stage_tie_1",
                    html="<html><body><svg></svg><input id='theta' type='range' min='10' max='80' value='30'/></body></html>",
                )
            )
            return {
                "ok": True,
                "mounted": True,
                "stage": {
                    "mounted": True,
                    "scene_id": "stage_tie_1",
                    "visual_summary": {
                        "summary": "领带悬挂模型",
                        "sliders": [{"id": "theta", "min": "10", "max": "80", "value": "30"}],
                        "buttons": [],
                    },
                },
                "thinker": {
                    "verified_points": "夹角越大，绳子拉力越大",
                    "unlocked_hint_l1": "先观察夹角变大时竖直分力怎么保持平衡。",
                },
            }

        session.orchestrator.orchestrate_teaching_step = fake_orchestrate  # type: ignore[method-assign]

        try:
            # 1. Unified dispatch_teaching_stage capability mounts and returns structured result
            res = await adapter._execute_single_tool(
                "dispatch_teaching_stage",
                {
                    "topic": "领带悬挂模型",
                    "learner_question": "帮我构建一个领带模型的真实场景",
                    "preferred_scene": "custom",
                },
                session,
            )
            self.assertTrue(res["ok"])
            self.assertTrue(res["mounted"])
            self.assertTrue(session.stage.snapshot.sandbox_mounted)
            self.assertIn("next_step_guidance", res)

            # 2. operate_stage_control supports highlight_element + callout_label + handoff_prompt
            #    and marks must_speak_handoff so handoffs are never silent UI banners
            op_hl = await adapter._execute_single_tool(
                "operate_stage_control",
                {
                    "operation": "highlight_element",
                    "target": "theta",
                    "callout_label": "看这里：θ增大→拉力变大",
                    "callout_x": 42,
                    "callout_y": 36,
                    "handoff_prompt": "试着把夹角拖到 60° 看看拉力怎么变",
                },
                session,
            )
            self.assertTrue(op_hl["ok"])
            self.assertEqual(op_hl["operation"], "highlight_element")
            self.assertTrue(op_hl["must_speak_handoff"])
            self.assertIn("亲口", op_hl["spoken_handoff_instruction"])
            self.assertTrue(
                any(
                    ev.get("type") == "stage.sandbox"
                    and ev.get("action") == "operate"
                    and ev.get("operation") == "highlight_element"
                    and ev.get("prompt") == "看这里：θ增大→拉力变大"
                    for ev in events
                )
            )
            self.assertTrue(
                any(
                    ev.get("type") == "stage.overlay"
                    and ev.get("action") == "annotate"
                    and ev.get("label") == "看这里：θ增大→拉力变大"
                    for ev in events
                )
            )
            self.assertTrue(
                any(
                    ev.get("type") == "stage.sandbox"
                    and ev.get("action") == "handoff"
                    and ev.get("prompt") == "试着把夹角拖到 60° 看看拉力怎么变"
                    for ev in events
                )
            )

            # 3. Short cues like "演示一下。" on a mounted stage NEVER trigger rogue regex rebuilds
            gen_before = session._stage_build_gen
            await adapter.handle_text("演示一下。", session, turn_id=9)
            await adapter._handle_server_content({"turnComplete": True}, session)
            self.assertEqual(session._stage_build_gen, gen_before)
            self.assertEqual(session.stage.snapshot.scene_id, "stage_tie_1")

            # 4. Voice-activated end_realtime_session emits session.ended
            ended = await adapter._execute_single_tool(
                "end_realtime_session", {"reason": "user_requested_exit"}, session
            )
            self.assertTrue(ended["ok"])
            self.assertTrue(ended["ended"])
            self.assertTrue(
                any(
                    ev.get("type") == "session.ended" and ev.get("reason") == "user_requested_exit"
                    for ev in events
                )
            )
        finally:
            await session.close()

    async def test_physics_slope_disambiguation_and_native_nonblocking_scheduling(self) -> None:
        from deeptutor.services.voice.realtime.adapters import GeminiLiveRealtimeAdapter

        events: list[dict] = []
        upstream_msgs: list[dict] = []

        async def capture(ev: dict) -> None:
            events.append(ev)

        async def capture_upstream(payload: dict) -> None:
            upstream_msgs.append(payload)

        session = RealtimeVoiceSession(send_json=capture)
        adapter = GeminiLiveRealtimeAdapter(api_key="fake-key", model="gemini-4-live")
        adapter._send_upstream = capture_upstream  # type: ignore[method-assign]
        session.attach_adapter(adapter)

        try:
            # 1. Even if model mistakenly passes preferred_scene="slope_lab" on physics topic,
            # semantic guard mounts physics_inclined_plane with angle-slider instead of y=kx!
            await adapter._handle_tool_batch(
                [
                    {
                        "id": "call-phys-1",
                        "name": "dispatch_teaching_stage",
                        "args": {
                            "topic": "物理必修一受力分析",
                            "learner_question": "把斜面倾角 θ 做成可动滑块演示重力分解",
                            "preferred_scene": "slope_lab",
                        },
                    }
                ],
                session,
            )
            mounts = [
                ev
                for ev in events
                if ev.get("type") == "stage.sandbox" and ev.get("action") == "mount"
            ]
            self.assertEqual(len(mounts), 1)
            self.assertEqual(mounts[0]["scene_id"], "physics_inclined_plane")
            self.assertIn("angle-slider", mounts[0]["html"])
            self.assertIn("斜面受力分析", mounts[0]["html"])

            tool_resps = [m for m in upstream_msgs if "toolResponse" in m]
            self.assertEqual(len(tool_resps), 1)
            fn_resp = tool_resps[0]["toolResponse"]["functionResponses"][0]
            self.assertEqual(fn_resp["scheduling"], "WHEN_IDLE")
            self.assertTrue(fn_resp["response"]["mounted"])

            # 2a. Silent tool call BEFORE speaking returns WHEN_IDLE (prevents 1008 gagging!)
            #     and upgrades missing set_value into sweep_slider
            upstream_msgs.clear()
            adapter._spoke_in_current_turn = False
            await adapter._handle_tool_batch(
                [
                    {
                        "id": "call-op-silent-before-speech",
                        "name": "operate_stage_control",
                        "args": {"operation": "set_value", "target": "angle-slider"},
                    }
                ],
                session,
            )
            op_resp = upstream_msgs[0]["toolResponse"]["functionResponses"][0]
            self.assertEqual(op_resp["scheduling"], "WHEN_IDLE")
            self.assertEqual(op_resp["response"]["operation"], "sweep_slider")

            # 2b. Co-speech operate_stage_control (model already spoke, no handoff) schedules SILENT
            upstream_msgs.clear()
            adapter._spoke_in_current_turn = True
            await adapter._handle_tool_batch(
                [
                    {
                        "id": "call-op-cospeech",
                        "name": "operate_stage_control",
                        "args": {"operation": "set_value", "target": "angle-slider", "value": 45},
                    }
                ],
                session,
            )
            op_cospeech = upstream_msgs[0]["toolResponse"]["functionResponses"][0]
            self.assertEqual(op_cospeech["scheduling"], "SILENT")

            # 2c. operate_stage_control WITH handoff_prompt schedules SILENT and arms omission guard
            upstream_msgs.clear()
            adapter._spoke_in_current_turn = True
            await adapter._handle_tool_batch(
                [
                    {
                        "id": "call-op-handoff",
                        "name": "operate_stage_control",
                        "args": {
                            "operation": "sweep_slider",
                            "target": "angle-slider",
                            "to_value": 50,
                            "handoff_prompt": "试着把倾角拖到 45° 观察 G1 与 G2",
                        },
                    }
                ],
                session,
            )
            op_handoff = upstream_msgs[0]["toolResponse"]["functionResponses"][0]
            self.assertEqual(op_handoff["scheduling"], "SILENT")
            self.assertEqual(adapter._pending_handoff_prompt, "试着把倾角拖到 45° 观察 G1 与 G2")
        finally:
            await session.close()

    async def test_history_title_skips_short_greeting_and_cleans_latex(self) -> None:
        from deeptutor.services.session.sqlite_store import SQLiteSessionStore
        from deeptutor.services.voice.realtime.history_recorder import (
            RealtimeHistoryRecorder,
            clean_voice_transcript_text,
            is_substantive_learner_turn,
        )

        self.assertFalse(is_substantive_learner_turn("你好。"))
        self.assertFalse(is_substantive_learner_turn("好了吗？"))
        self.assertTrue(is_substantive_learner_turn("给我讲一下必修一受力分析"))
        self.assertEqual(
            clean_voice_transcript_text(r"把 \(\theta\) 做成可调节变量"),
            "把 θ 做成可调节变量",
        )

        async def _fake_complete(*_args, **_kwargs) -> str:
            return ""

        with tempfile.TemporaryDirectory() as tmpdir:
            store = SQLiteSessionStore(db_path=Path(tmpdir) / "chat_history.db")
            recorder = RealtimeHistoryRecorder()
            try:
                with (
                    patch(
                        "deeptutor.services.voice.realtime.history_recorder.get_session_store",
                        return_value=store,
                    ),
                    patch(
                        "deeptutor.services.voice.realtime.history_recorder.LLMClient.complete",
                        side_effect=_fake_complete,
                    ),
                ):
                    sid, created = await recorder.record_user_turn("你好。")
                    self.assertTrue(created)
                    self.assertFalse(recorder._has_substantive_user_turn)
                    await recorder.record_assistant_turn(
                        "你好！我是你的专属辅导导师，今天想学什么内容呢？"
                    )
                    # Assistant greeting must NOT mark substantive user turn or lock greeting title
                    self.assertFalse(recorder._has_substantive_user_turn)
                    self.assertFalse(recorder._title_refined_for_topic)

                    await recorder.record_user_turn(r"把斜面倾角 \(\theta\) 的重力正交分解讲清楚")
                    self.assertTrue(recorder._has_substantive_user_turn)
                    sess = await store.get_session(sid)
                    self.assertIsNotNone(sess)
                    self.assertIn("斜面倾角 θ", sess["title"])
            finally:
                await recorder.close()

    async def test_history_recorder_close_cancels_pending_title_refinement(self) -> None:
        from deeptutor.services.session.sqlite_store import SQLiteSessionStore
        from deeptutor.services.voice.realtime.history_recorder import RealtimeHistoryRecorder

        cancelled = False
        started = asyncio.Event()

        async def _slow_complete(*_args, **kwargs) -> str:
            nonlocal cancelled
            self.assertEqual(kwargs.get("max_retries"), 0)
            started.set()
            try:
                await asyncio.sleep(30.0)
                return "不应完成"
            except asyncio.CancelledError:
                cancelled = True
                raise

        with tempfile.TemporaryDirectory() as tmpdir:
            store = SQLiteSessionStore(db_path=Path(tmpdir) / "chat_history.db")
            recorder = RealtimeHistoryRecorder()
            with (
                patch(
                    "deeptutor.services.voice.realtime.history_recorder.get_session_store",
                    return_value=store,
                ),
                patch(
                    "deeptutor.services.voice.realtime.history_recorder.LLMClient.complete",
                    side_effect=_slow_complete,
                ),
            ):
                await recorder.record_user_turn("讲讲牛顿第二定律受力分析")
                await recorder.record_assistant_turn("我们先画物体受力示意图。")
                await asyncio.wait_for(started.wait(), timeout=2.0)
                self.assertEqual(len(recorder._bg_tasks), 1)
                await recorder.close()
                self.assertTrue(cancelled)
                self.assertEqual(len(recorder._bg_tasks), 0)
                # Once closed, additional turns must not spawn new background title tasks
                recorder._title_refined_for_topic = False
                await recorder.record_assistant_turn("补充一条回复。")
                self.assertEqual(len(recorder._bg_tasks), 0)

    async def test_narration_watchdog_nudges_after_silent_operate(self) -> None:
        from deeptutor.services.voice.realtime.adapters import GeminiLiveRealtimeAdapter
        from deeptutor.services.voice.realtime.presets import PRESET_SCENES

        events: list[dict] = []
        upstream_msgs: list[dict] = []

        async def capture(ev: dict) -> None:
            events.append(ev)

        async def capture_upstream(payload: dict) -> None:
            upstream_msgs.append(payload)

        session = RealtimeVoiceSession(send_json=capture)
        adapter = GeminiLiveRealtimeAdapter(api_key="fake-key", model="gemini-4-live")
        adapter._send_upstream = capture_upstream  # type: ignore[method-assign]
        adapter._narration_grace_s = 0.05
        adapter._narration_max_wait_s = 2.0
        session.attach_adapter(adapter)

        try:
            scene_id, html, _ = PRESET_SCENES["physics_inclined_plane"]
            await session.emit_sandbox(
                StageSandboxAction(
                    action="mount",
                    scene_id=scene_id,
                    html=html,
                )
            )
            # Model spoke earlier in the turn, so operate returns SILENT; if it stops silent
            # after moving the slider (without asking a question), arbiter nudges once.
            adapter._spoke_in_current_turn = True
            await adapter._handle_tool_batch(
                [
                    {
                        "id": "call-op-silent-1",
                        "name": "operate_stage_control",
                        "args": {"operation": "set_value", "target": "angle-slider", "value": 45},
                    }
                ],
                session,
            )
            await asyncio.sleep(0.4)
            nudges = [
                m
                for m in upstream_msgs
                if "clientContent" in m
                and m["clientContent"].get("turnComplete") is True
                and "你刚刚在白板上执行了" in str(m)
            ]
            self.assertGreaterEqual(len(nudges), 1)
        finally:
            await session.close()

    async def test_narration_watchdog_skips_when_model_spoke(self) -> None:
        from deeptutor.services.voice.realtime.adapters import GeminiLiveRealtimeAdapter
        from deeptutor.services.voice.realtime.presets import PRESET_SCENES

        events: list[dict] = []
        upstream_msgs: list[dict] = []

        async def capture(ev: dict) -> None:
            events.append(ev)

        async def capture_upstream(payload: dict) -> None:
            upstream_msgs.append(payload)

        session = RealtimeVoiceSession(send_json=capture)
        adapter = GeminiLiveRealtimeAdapter(api_key="fake-key", model="gemini-4-live")
        adapter._send_upstream = capture_upstream  # type: ignore[method-assign]
        adapter._narration_grace_s = 0.08
        adapter._narration_max_wait_s = 2.0
        session.attach_adapter(adapter)

        try:
            scene_id, html, _ = PRESET_SCENES["physics_inclined_plane"]
            await session.emit_sandbox(
                StageSandboxAction(
                    action="mount",
                    scene_id=scene_id,
                    html=html,
                )
            )
            await adapter._handle_tool_batch(
                [
                    {
                        "id": "call-op-spoke-1",
                        "name": "operate_stage_control",
                        "args": {"operation": "set_value", "target": "angle-slider", "value": 45},
                    }
                ],
                session,
            )
            await adapter._handle_server_content(
                {"outputTranscription": {"text": "你看，θ 变大了，下滑分力明显增长"}},
                session,
            )
            await asyncio.sleep(0.3)
            nudges = [
                m
                for m in upstream_msgs
                if "clientContent" in m and "你刚刚在白板上执行了" in str(m)
            ]
            self.assertEqual(len(nudges), 0)
        finally:
            await session.close()

    async def test_ui_event_during_speech_is_answered_after_idle(self) -> None:
        import time

        from deeptutor.services.voice.realtime.adapters import GeminiLiveRealtimeAdapter

        events: list[dict] = []
        upstream_msgs: list[dict] = []

        async def capture(ev: dict) -> None:
            events.append(ev)

        async def capture_upstream(payload: dict) -> None:
            upstream_msgs.append(payload)

        session = RealtimeVoiceSession(send_json=capture)
        adapter = GeminiLiveRealtimeAdapter(api_key="fake-key", model="gemini-4-live")
        adapter._send_upstream = capture_upstream  # type: ignore[method-assign]
        session.attach_adapter(adapter)

        try:
            session.client_audio_playing = True
            session.client_audio_until_ts = time.time() + 0.3
            await adapter.handle_ui_event("angle_changed", {"theta": 45}, session, 1)
            self.assertGreaterEqual(len(upstream_msgs), 1)
            self.assertFalse(upstream_msgs[0]["clientContent"]["turnComplete"])

            await asyncio.sleep(0.9)
            followup = [
                m
                for m in upstream_msgs[1:]
                if "clientContent" in m
                and m["clientContent"].get("turnComplete") is True
                and "白板操作" in str(m)
            ]
            self.assertGreaterEqual(len(followup), 1)
        finally:
            await session.close()

    async def test_watchdog_auto_dispatch_on_free_board_subject_turn(self) -> None:
        """Verify rogue keyword auto-dispatch is removed and never clobbers mounted stages."""
        from deeptutor.services.voice.realtime.adapters import GeminiLiveRealtimeAdapter
        from deeptutor.services.voice.realtime.presets import PRESET_SCENES

        events: list[dict] = []
        upstream_msgs: list[dict] = []
        captured_kwargs: list[dict] = []

        async def capture(ev: dict) -> None:
            events.append(ev)

        async def capture_upstream(payload: dict) -> None:
            upstream_msgs.append(payload)

        session = RealtimeVoiceSession(send_json=capture)
        adapter = GeminiLiveRealtimeAdapter(api_key="fake-key", model="gemini-4-live")
        adapter._send_upstream = capture_upstream  # type: ignore[method-assign]
        session.attach_adapter(adapter)

        async def fake_orchestrate(sess, **kwargs):
            captured_kwargs.append(kwargs)
            return {"ok": True, "mounted": True, "stage": {"mounted": True, "scene_id": "custom"}}

        session.orchestrator.orchestrate_teaching_step = fake_orchestrate  # type: ignore[method-assign]

        try:
            scene_id, html, _ = PRESET_SCENES["physics_inclined_plane"]
            await session.emit_sandbox(
                StageSandboxAction(action="mount", scene_id=scene_id, html=html)
            )
            adapter._last_user_turn_text = "演示一下。"
            await adapter._handle_server_content({"turnComplete": True}, session)
            self.assertEqual(len(captured_kwargs), 0)
            self.assertEqual(session.stage.snapshot.scene_id, scene_id)
        finally:
            await session.close()

    async def test_solver_auto_cot_routing_and_consult_tool(self) -> None:
        from deeptutor.services.llm.config import LLMConfig
        from deeptutor.services.voice.realtime.adapters import GeminiLiveRealtimeAdapter
        from deeptutor.services.voice.realtime.orchestrator import resolve_effective_thinking

        self.assertFalse(
            resolve_effective_thinking(
                thinking_mode="auto", requested=None, text="讲讲什么是正交分解"
            )
        )
        self.assertTrue(
            resolve_effective_thinking(
                thinking_mode="auto",
                requested=None,
                text="求倾角 37° 摩擦因数 0.5 时物块下滑加速度",
            )
        )
        self.assertTrue(
            resolve_effective_thinking(thinking_mode="on", requested=False, text="讲讲正交分解")
        )
        self.assertFalse(
            resolve_effective_thinking(thinking_mode="off", requested=True, text="求加速度是多少")
        )

        events: list[dict] = []
        captured_efforts: list[str | None] = []

        async def capture(ev: dict) -> None:
            events.append(ev)

        async def fake_complete(cfg, **kwargs):
            captured_efforts.append(cfg.reasoning_effort)
            return json.dumps(
                {
                    "verified_points": "a = g(sin37° - μcos37°) = 2 m/s²",
                    "common_pitfall": "忘记正压力 N = mg cosθ",
                    "hint_ladder": [
                        "L1: 先写出沿斜面和垂直斜面两个方向的合力",
                        "L2: 用 f = μN 代入正压力",
                        "L3: 列出牛顿第二定律 a = F合/m",
                        "L4: 算得 a = 2 m/s²",
                    ],
                    "talker_guidance": "先引导学生列出正压力 N",
                    "recommended_pause_grace_ms": 2400,
                },
                ensure_ascii=False,
            )

        session = RealtimeVoiceSession(send_json=capture)
        adapter = GeminiLiveRealtimeAdapter(api_key="fake-key", model="gemini-4-live")
        session.attach_adapter(adapter)
        fake_cfg = LLMConfig(model="deepseek-v4.1-flash", api_key="k", binding="codebuddy")

        from contextlib import contextmanager

        @contextmanager
        def fake_scope(_kind):
            yield fake_cfg

        try:
            with (
                patch(
                    "deeptutor.services.voice.realtime.orchestrator.task_llm_scope",
                    side_effect=fake_scope,
                ),
                patch(
                    "deeptutor.services.voice.realtime.orchestrator.complete_with_config",
                    side_effect=fake_complete,
                ),
            ):
                # 1. Auto mode + enable_thinking=True -> reasoning_effort="medium"
                session.thinking_mode = "auto"
                res_cot = await adapter._execute_single_tool(
                    "consult_problem_solver",
                    {
                        "question": "倾角 37° 摩擦因数 0.5 时物块下滑加速度是多少",
                        "topic": "斜面牛顿第二定律",
                        "enable_thinking": True,
                    },
                    session,
                )
                self.assertTrue(res_cot["ok"])
                self.assertTrue(res_cot["thinking_used"])
                self.assertEqual(captured_efforts[-1], "medium")
                self.assertFalse(session.stage.snapshot.sandbox_mounted)
                self.assertGreaterEqual(len(session.hint_ladder), 4)

                # 2. Off mode overrides enable_thinking=True -> reasoning_effort=None
                session.thinking_mode = "off"
                res_fast = await adapter._execute_single_tool(
                    "consult_problem_solver",
                    {
                        "question": "倾角 37° 摩擦因数 0.5 时物块下滑加速度是多少",
                        "enable_thinking": True,
                    },
                    session,
                )
                self.assertFalse(res_fast["thinking_used"])
                self.assertIsNone(captured_efforts[-1])
        finally:
            await session.close()

    async def test_gemini_setup_includes_compression_resumption_and_proactive_video(self) -> None:
        from deeptutor.services.voice.realtime.adapters import GeminiLiveRealtimeAdapter

        events: list[dict] = []

        async def capture(ev: dict) -> None:
            events.append(ev)

        class FakeUpstreamWS:
            def __init__(self, incoming: list[str]) -> None:
                self.sent: list[dict] = []
                self._incoming = list(incoming)
                self._closed = False

            async def send(self, raw: str) -> None:
                self.sent.append(json.loads(raw))

            async def recv(self) -> str:
                return json.dumps({"setupComplete": {}})

            def __aiter__(self):
                return self

            async def __anext__(self) -> str:
                if not self._incoming:
                    await asyncio.sleep(5)
                    raise StopAsyncIteration
                return self._incoming.pop(0)

            async def close(self) -> None:
                self._closed = True

        ws_list: list[FakeUpstreamWS] = []

        async def fake_connect(_url: str, **kwargs):
            if not ws_list:
                ws = FakeUpstreamWS(
                    [
                        json.dumps(
                            {
                                "sessionResumptionUpdate": {
                                    "resumable": True,
                                    "newHandle": "handle_abc_123",
                                }
                            }
                        )
                    ]
                )
            else:
                ws = FakeUpstreamWS([])
            ws_list.append(ws)
            return ws

        session = RealtimeVoiceSession(send_json=capture)
        adapter = GeminiLiveRealtimeAdapter(
            api_key="fake-key", model="gemini-4-live", proactive_video=True
        )
        session.attach_adapter(adapter)
        try:
            with patch("websockets.connect", side_effect=fake_connect):
                await adapter.connect(session)
                await asyncio.sleep(0.08)
                setup_pkt = ws_list[0].sent[0]["setup"]
                self.assertIn("contextWindowCompression", setup_pkt)
                self.assertIn("slidingWindow", setup_pkt["contextWindowCompression"])
                self.assertEqual(setup_pkt["sessionResumption"], {})
                self.assertEqual(setup_pkt["proactivity"], {"proactiveVideo": True})
                self.assertEqual(adapter._resumption_handle, "handle_abc_123")

                # Reconnect via preference toggle uses saved handle and updates proactivity
                await session.update_live_preferences(proactive_video=False)
                self.assertEqual(len(ws_list), 2)
                setup2 = ws_list[1].sent[0]["setup"]
                self.assertEqual(setup2["sessionResumption"], {"handle": "handle_abc_123"})
                self.assertNotIn("proactivity", setup2)
        finally:
            await session.close()

    async def test_standby_on_inactivity_and_transparent_wake(self) -> None:
        from deeptutor.services.voice.realtime.adapters import GeminiLiveRealtimeAdapter

        events: list[dict] = []

        async def capture(ev: dict) -> None:
            events.append(ev)

        class IdleWS:
            def __init__(self) -> None:
                self.sent: list[dict] = []
                self.closed = False

            async def send(self, raw: str) -> None:
                self.sent.append(json.loads(raw))

            async def recv(self) -> str:
                return json.dumps({"setupComplete": {}})

            def __aiter__(self):
                return self

            async def __anext__(self) -> str:
                await asyncio.sleep(5)
                raise StopAsyncIteration

            async def close(self) -> None:
                self.closed = True

        created_ws: list[IdleWS] = []

        async def fake_connect(_url: str, **kwargs):
            ws = IdleWS()
            created_ws.append(ws)
            return ws

        session = RealtimeVoiceSession(send_json=capture)
        adapter = GeminiLiveRealtimeAdapter(api_key="fake-key", model="gemini-4-live")
        adapter.standby_idle_s = 0.12
        adapter._resumption_handle = "resume_tok_99"
        session.attach_adapter(adapter)
        try:
            with patch("websockets.connect", side_effect=fake_connect):
                await adapter.connect(session)
                await asyncio.sleep(0.32)
                self.assertTrue(adapter._standby)
                self.assertTrue(session.standby_active)
                self.assertTrue(created_ws[0].closed)
                self.assertTrue(
                    any(
                        pkt.get("realtimeInput", {}).get("audioStreamEnd") is True
                        for pkt in created_ws[0].sent
                    )
                )
                self.assertTrue(
                    any(
                        ev.get("type") == "session.standby" and ev.get("active") is True
                        for ev in events
                    )
                )
                self.assertFalse(any(ev.get("type") == "error" for ev in events))

                # Transparent wake on user text resumes with saved handle
                await adapter.handle_text("我算好了，加速度是 2", session, turn_id=2)
                self.assertFalse(adapter._standby)
                self.assertFalse(session.standby_active)
                self.assertEqual(len(created_ws), 2)
                self.assertEqual(
                    created_ws[1].sent[0]["setup"]["sessionResumption"],
                    {"handle": "resume_tok_99"},
                )
                self.assertTrue(
                    any(
                        ev.get("type") == "session.standby" and ev.get("active") is False
                        for ev in events
                    )
                )
        finally:
            await session.close()

    async def test_commentary_queue_coalesces_and_yields_to_user_speech(self) -> None:
        import time

        from deeptutor.services.voice.realtime.adapters import GeminiLiveRealtimeAdapter

        events: list[dict] = []
        upstream_msgs: list[dict] = []

        async def capture(ev: dict) -> None:
            events.append(ev)

        async def capture_upstream(payload: dict) -> None:
            upstream_msgs.append(payload)

        session = RealtimeVoiceSession(send_json=capture)
        adapter = GeminiLiveRealtimeAdapter(api_key="fake-key", model="gemini-4-live")
        adapter._send_upstream = capture_upstream  # type: ignore[method-assign]
        session.attach_adapter(adapter)

        try:
            # 1. Rapid slider events during speech coalesce into 1 single spoken follow-up with latest value
            session.client_audio_playing = True
            session.client_audio_until_ts = time.time() + 0.25
            await adapter.handle_ui_event("angle_changed", {"theta": 35}, session, 1)
            await adapter.handle_ui_event("angle_changed", {"theta": 52}, session, 2)
            await asyncio.sleep(0.75)
            spoken = [
                m
                for m in upstream_msgs
                if "clientContent" in m and m["clientContent"].get("turnComplete") is True
            ]
            self.assertEqual(len(spoken), 1)
            self.assertIn("52", str(spoken[0]))

            # 2. If learner starts speaking while commentary is queued, no spoken nudge fires
            upstream_msgs.clear()
            session.client_audio_playing = True
            session.client_audio_until_ts = time.time() + 0.3
            await adapter.handle_ui_event("angle_changed", {"theta": 60}, session, 3)
            await adapter._handle_server_content(
                {"inputTranscription": {"text": "老师我发现角度变大后下滑力变大了"}}, session
            )
            await asyncio.sleep(0.6)
            spoken_after_user = [
                m
                for m in upstream_msgs
                if "clientContent" in m and m["clientContent"].get("turnComplete") is True
            ]
            self.assertEqual(len(spoken_after_user), 0)
        finally:
            await session.close()

    async def test_personalization_neutral_default_and_per_user_preferences(self) -> None:
        """Public prompt stays neutral; per-user style, pause tolerance & journal adapt cleanly."""
        from deeptutor.services.learning_journal.store import LearningJournalStore
        from deeptutor.services.voice.realtime.adapters import GeminiLiveRealtimeAdapter

        events: list[dict] = []

        async def capture(ev: dict) -> None:
            events.append(ev)

        with tempfile.TemporaryDirectory() as tmpdir:
            journal_file = Path(tmpdir) / "journal.json"

            class _IsolatedJournalStore(LearningJournalStore):
                def journal_path(self) -> Path:
                    return journal_file

            store = _IsolatedJournalStore()
            session = RealtimeVoiceSession(send_json=capture)
            session.isolated_profile = True
            session.learning_journal_store = store
            adapter = GeminiLiveRealtimeAdapter(api_key="fake-key", model="gemini-4-live")
            session.attach_adapter(adapter)

            try:
                # 1. Default prompt is domain/grade neutral (zero hardcoded personal opinions)
                default_prompt = adapter._build_system_instruction(session)
                self.assertNotIn("高中 1 对 1", default_prompt)
                self.assertNotIn("中国高中课标", default_prompt)
                self.assertIn("自适应", default_prompt)
                self.assertEqual(adapter._resolve_vad_silence_ms(session), 1500)

                # 2. Switching per-user preferences adapts prompt & VAD cleanly
                session.teaching_style = "socratic"
                session.pause_tolerance = "patient"
                session.custom_instruction = "优先用生活直觉切入，公式按自然口语念。"
                socratic_prompt = adapter._build_system_instruction(session)
                self.assertIn("苏格拉底启发追问", socratic_prompt)
                self.assertIn("优先用生活直觉切入", socratic_prompt)
                self.assertEqual(adapter._resolve_vad_silence_ms(session), 2300)

                session.pause_tolerance = "fast"
                self.assertEqual(adapter._resolve_vad_silence_ms(session), 1000)

                # 3. record_learning_note writes only to the injected sandbox store
                rec = await adapter._execute_single_tool(
                    "record_learning_note",
                    {
                        "title": "复合函数定义域",
                        "insight": "先求真数大于零再求单调区间交集",
                        "next_focus": "对数型复合函数变式巩固",
                    },
                    session,
                )
                self.assertTrue(rec["ok"])
                loaded = store.load()
                self.assertEqual(len(loaded.records), 1)
                self.assertEqual(loaded.records[0].title, "复合函数定义域")
                self.assertIn("复合函数定义域", adapter._build_system_instruction(session))
            finally:
                await session.close()

    async def test_harness_conformance_keep_on_barge_in_question_guard_handoff_and_low_traits(
        self,
    ) -> None:
        """Verify core Harness invariants: barge-in keep, AWAITING_ANSWER guard, spoken handoff, LOW traits."""
        from deeptutor.services.voice.realtime.adapters import GeminiLiveRealtimeAdapter
        from deeptutor.services.voice.realtime.presets import PRESET_SCENES

        events: list[dict] = []
        upstream_msgs: list[dict] = []

        async def capture(ev: dict) -> None:
            events.append(ev)

        async def capture_upstream(payload: dict) -> None:
            upstream_msgs.append(payload)

        session = RealtimeVoiceSession(send_json=capture)
        session.handoff_spoken_delay_s = 0.08
        adapter = GeminiLiveRealtimeAdapter(api_key="fake-key", model="gemini-4-live")
        adapter._send_upstream = capture_upstream  # type: ignore[method-assign]
        adapter._narration_grace_s = 0.05
        session.attach_adapter(adapter)

        try:
            # 1. Preset board mounts immediately without calling slow Layer 3 thinker
            thinker_called = False

            async def _boom_thinker(*_args, **_kwargs):
                nonlocal thinker_called
                thinker_called = True
                await asyncio.sleep(5.0)
                return {}

            session.orchestrator._run_deep_thinker = _boom_thinker  # type: ignore[method-assign]
            res = await session.orchestrator.orchestrate_teaching_step(
                session,
                topic="斜面受力分析",
                learner_question="讲一下斜面上力的分解",
                preferred_scene="physics_inclined_plane",
            )
            self.assertTrue(res["mounted"])
            self.assertFalse(thinker_called)

            # 2. AWAITING_ANSWER protects learner after a question (zero self-answering nudge)
            upstream_msgs.clear()
            await adapter._handle_server_content(
                {"outputTranscription": {"text": "你猜猜看，倾角超过 45° 时谁会更大呢？"}},
                session,
            )
            await adapter._handle_server_content({"turnComplete": True}, session)
            self.assertTrue(adapter._get_commentary(session).in_question_wait_window())
            adapter._spoke_in_current_turn = True
            await adapter._handle_tool_batch(
                [
                    {
                        "id": "call-after-q",
                        "name": "operate_stage_control",
                        "args": {"operation": "set_value", "target": "angle-slider", "value": 50},
                    }
                ],
                session,
            )
            await asyncio.sleep(0.2)
            nudges = [
                m
                for m in upstream_msgs
                if "clientContent" in m and m["clientContent"].get("turnComplete") is True
            ]
            self.assertEqual(len(nudges), 0)

            # 3. WAITING_HANDOFF timeout emits visual hint AND triggers spoken L1 nudge
            upstream_msgs.clear()
            events.clear()
            scene_id, html, _ = PRESET_SCENES["physics_inclined_plane"]
            await session.emit_sandbox(
                StageSandboxAction(action="mount", scene_id=scene_id, html=html)
            )
            await session.emit_sandbox(
                StageSandboxAction(
                    action="handoff",
                    scene_id=scene_id,
                    prompt="试着把倾角拖到 45°",
                    focus_control="angle-slider",
                )
            )
            # Silent audio packets must NOT cancel the handoff grace timer!
            await session.handle_audio_input(b"\x00" * 3200)
            await asyncio.sleep(0.25)
            spoken_hints = [
                m
                for m in upstream_msgs
                if "clientContent" in m
                and m["clientContent"].get("turnComplete") is True
                and "L1 小启发" in str(m)
            ]
            self.assertEqual(len(spoken_hints), 1)
            self.assertTrue(any(ev.get("type") == "hint.triggered" for ev in events))

            # 4. Barge-in preserves on_barge_in="keep" tasks while cancelling "cancel" tasks
            keep_finished = asyncio.Event()

            async def _slow_keep() -> dict:
                await asyncio.sleep(0.12)
                keep_finished.set()
                return {"ok": True}

            async def _slow_cancel() -> dict:
                await asyncio.sleep(5.0)
                return {"ok": True}

            t_keep = asyncio.create_task(
                session.tool_bridge.run("dispatch_teaching_stage", _slow_keep, on_barge_in="keep")
            )
            t_cancel = asyncio.create_task(
                session.tool_bridge.run("operate_stage_control", _slow_cancel, on_barge_in="cancel")
            )
            await asyncio.sleep(0.02)
            cancelled = await session.tool_bridge.cancel_on_barge_in()
            self.assertEqual(cancelled, 1)
            await asyncio.wait_for(t_keep, timeout=1.0)
            self.assertTrue(keep_finished.is_set())
            with self.assertRaises(asyncio.CancelledError):
                await t_cancel

            # 5. RemoteOmniRealtimeAdapter flattens OpenAI Realtime session.update tool schemas
            from deeptutor.services.voice.realtime.adapters.remote_omni import (
                RemoteOmniRealtimeAdapter,
            )

            omni = RemoteOmniRealtimeAdapter(endpoint_url="wss://example.invalid/realtime")
            rendered_tools = omni._render_realtime_tools(omni._capabilities)
            tool_names = {t.get("name") for t in rendered_tools}
            self.assertIn("dispatch_teaching_stage", tool_names)
            self.assertIn("consult_problem_solver", tool_names)
        finally:
            await session.close()

    async def test_tool_bridge_registry_lookup_uses_get_method(self) -> None:
        """Regression test for RealtimeToolBridge.invoke_registry_tool calling registry.get()."""
        from deeptutor.services.voice.realtime.tool_bridge import RealtimeToolBridge

        class _FakeTool:
            async def execute(self, **kwargs):
                return {"echo": kwargs}

        class _FakeRegistry:
            def get(self, name: str):
                return _FakeTool() if name == "demo_tool" else None

        bridge = RealtimeToolBridge()
        with patch(
            "deeptutor.runtime.registry.tool_registry.get_tool_registry",
            return_value=_FakeRegistry(),
        ):
            res = await bridge.invoke_registry_tool("demo_tool", {"x": 42})
        self.assertTrue(res["ok"])
        self.assertEqual(res["result"], {"echo": {"x": 42}})

    async def test_handoff_silent_scheduling_prevents_double_repeat_and_guards_omission(
        self,
    ) -> None:
        """operate_stage_control with handoff_prompt uses SILENT scheduling, avoids duplicate speech,
        and nudges once only if the tutor forgot to speak the handoff aloud."""
        from deeptutor.services.voice.realtime.adapters import GeminiLiveRealtimeAdapter
        from deeptutor.services.voice.realtime.presets import FREE_WHITEBOARD_HTML, PRESET_SCENES

        events: list[dict] = []
        upstream_msgs: list[dict] = []

        async def capture(ev: dict) -> None:
            events.append(ev)

        async def capture_upstream(payload: dict) -> None:
            upstream_msgs.append(payload)

        session = RealtimeVoiceSession(send_json=capture)
        session.handoff_spoken_delay_s = 10.0
        adapter = GeminiLiveRealtimeAdapter(api_key="fake-key", model="gemini-4-live")
        adapter._send_upstream = capture_upstream  # type: ignore[method-assign]
        session.attach_adapter(adapter)

        try:
            scene_id, html, _ = PRESET_SCENES["physics_inclined_plane"]
            await session.emit_sandbox(
                StageSandboxAction(action="mount", scene_id=scene_id, html=html)
            )

            # Case 1: Tutor speaks handoff aloud in the same turn -> SILENT + zero extra nudge
            upstream_msgs.clear()
            await adapter._handle_tool_batch(
                [
                    {
                        "id": "call-ho-1",
                        "name": "operate_stage_control",
                        "args": {
                            "operation": "sweep_slider",
                            "target": "angle-slider",
                            "to_value": 45,
                            "handoff_prompt": "试着把倾角调回三十度看看下滑分力怎么变",
                        },
                    }
                ],
                session,
            )
            fn_resp = upstream_msgs[0]["toolResponse"]["functionResponses"][0]
            self.assertEqual(fn_resp["scheduling"], "SILENT")

            upstream_msgs.clear()
            await adapter._handle_server_content(
                {
                    "outputTranscription": {
                        "text": "接下来轮到你试试看，把倾角调回三十度，告诉我下滑分力怎么变？"
                    }
                },
                session,
            )
            await adapter._handle_server_content({"turnComplete": True}, session)
            await asyncio.sleep(0.35)
            dup_nudges = [
                m
                for m in upstream_msgs
                if "clientContent" in m and m["clientContent"].get("turnComplete") is True
            ]
            self.assertEqual(len(dup_nudges), 0)

            # Case 2: Tutor forgets to mention handoff aloud -> single spoken nudge fires
            upstream_msgs.clear()
            await adapter._handle_tool_batch(
                [
                    {
                        "id": "call-ho-2",
                        "name": "operate_stage_control",
                        "args": {
                            "operation": "set_value",
                            "target": "angle-slider",
                            "value": 30,
                            "handoff_prompt": "把倾角拉到五十度观察支持力",
                        },
                    }
                ],
                session,
            )
            upstream_msgs.clear()
            await adapter._handle_server_content(
                {"outputTranscription": {"text": "好的，画面已经更新好了。"}},
                session,
            )
            await adapter._handle_server_content({"turnComplete": True}, session)
            await asyncio.sleep(0.35)
            missing_nudges = [
                m
                for m in upstream_msgs
                if "clientContent" in m
                and m["clientContent"].get("turnComplete") is True
                and "还没亲口邀请" in str(m)
            ]
            self.assertEqual(len(missing_nudges), 1)

            # Case 3: Uploaded image click (owner="user", handoff_prompt="") stays LISTENING, no hint
            events.clear()
            await session.emit_sandbox(
                StageSandboxAction(action="mount", scene_id="free_board", html=FREE_WHITEBOARD_HTML)
            )
            session.stage.ingest_ui_event("image_point_clicked", {"x_pct": 45, "y_pct": 56})
            self.assertEqual(session.stage.snapshot.owner, "user")
            self.assertEqual(session.stage.snapshot.handoff_prompt, "")
            await session.set_state(SessionState.SPEAKING, reason="test_speaking")
            await adapter._finish_model_turn(session)
            self.assertEqual(session.state, SessionState.LISTENING)
            await asyncio.sleep(0.15)
            self.assertFalse(any(ev.get("type") == "hint.triggered" for ev in events))
        finally:
            await session.close()

    async def test_video_frame_deduplication_and_gemini_high_media_resolution(self) -> None:
        import json
        from unittest.mock import patch

        from deeptutor.services.voice.realtime.adapters import GeminiLiveRealtimeAdapter

        events: list[dict] = []
        forwarded_frames: list[tuple[str, str]] = []

        async def capture(ev: dict) -> None:
            events.append(ev)

        class _RecordingAdapter:
            name = "dummy_video"

            async def handle_video_status(self, *, source: str, active: bool, session) -> None:
                return None

            async def handle_video_frame(self, mime_type: str, b64_data: str, session) -> None:
                forwarded_frames.append((mime_type, b64_data))

        session = RealtimeVoiceSession(send_json=capture)
        session.attach_adapter(_RecordingAdapter())
        try:
            # 1. Identical static screen frames within 24s are dropped before upstream send
            await session.handle_video_frame("image/jpeg", "AAAABBBBCCCC", source="screen")
            await session.handle_video_frame("image/jpeg", "AAAABBBBCCCC", source="screen")
            self.assertEqual(len(forwarded_frames), 1)

            # 2. Changed frame forwards immediately
            await session.handle_video_frame("image/jpeg", "DDDDDEEEEFFF", source="screen")
            self.assertEqual(len(forwarded_frames), 2)

            # 3. Toggling video status clears dedup state so restart sends first frame immediately
            await session.handle_video_status(source="screen", active=False)
            await session.handle_video_frame("image/jpeg", "DDDDDEEEEFFF", source="screen")
            self.assertEqual(len(forwarded_frames), 3)

            # 4. Gemini Live handshake sends MEDIA_RESOLUTION_HIGH and falls back if rejected
            sent_setups: list[dict] = []
            attempt = {"n": 0}

            class _FakeWS:
                def __init__(self, reject_media_res: bool = False) -> None:
                    self._reject = reject_media_res

                async def send(self, raw: str) -> None:
                    sent_setups.append(json.loads(raw))

                async def recv(self) -> str:
                    if self._reject:
                        raise RuntimeError("Invalid argument: unsupported mediaResolution")
                    return json.dumps({"setupComplete": {}})

                async def close(self) -> None:
                    return None

            async def fake_connect(*_args, **_kwargs):
                attempt["n"] += 1
                return _FakeWS(reject_media_res=(attempt["n"] == 2))

            adapter = GeminiLiveRealtimeAdapter(api_key="fake-key", model="gemini-4-live")
            with patch("websockets.connect", side_effect=fake_connect):
                await adapter._open_upstream_ws(session)
                self.assertEqual(
                    sent_setups[0]["setup"]["generationConfig"].get("mediaResolution"),
                    "MEDIA_RESOLUTION_HIGH",
                )
                # Second dial simulates server rejecting mediaResolution -> graceful retry without it
                await adapter._open_upstream_ws(session)
                self.assertEqual(len(sent_setups), 3)
                self.assertEqual(
                    sent_setups[1]["setup"]["generationConfig"].get("mediaResolution"),
                    "MEDIA_RESOLUTION_HIGH",
                )
                self.assertNotIn("mediaResolution", sent_setups[2]["setup"]["generationConfig"])
        finally:
            await session.close()

    async def test_duplicate_stage_mount_narration_is_suppressed(self) -> None:
        from deeptutor.services.voice.realtime.adapters import GeminiLiveRealtimeAdapter

        events: list[dict] = []
        upstream_msgs: list[dict] = []

        async def capture(ev: dict) -> None:
            events.append(ev)

        async def capture_upstream(payload: dict) -> None:
            upstream_msgs.append(payload)

        session = RealtimeVoiceSession(send_json=capture)
        adapter = GeminiLiveRealtimeAdapter(api_key="fake-key", model="gemini-4-live")
        adapter._send_upstream = capture_upstream  # type: ignore[method-assign]
        session.attach_adapter(adapter)

        try:
            adapter._get_commentary(session).enqueue(
                key="narration:stage",
                text="[系统通知：正中央白板已切换]",
                priority=1,
                grace_s=0.4,
                require_silence_since=None,
                consume_budget=True,
            )
            adapter._spoke_in_current_turn = True
            await adapter._finish_model_turn(session)
            self.assertNotIn("narration:stage", adapter._get_commentary(session)._items)
        finally:
            await session.close()

    async def test_optional_construct_profile_snippet_and_timeline_commit_hook(self) -> None:
        import sys
        import types

        from deeptutor.services.voice.realtime.capabilities import RecordLearningNoteTool
        from deeptutor.services.voice.realtime.orchestrator import build_learner_profile_snippet

        committed_calls: list[dict] = []

        class _FakeEngine:
            def commit(self, updates, **kwargs):
                committed_calls.append({"updates": updates, **kwargs})
                return types.SimpleNamespace(commit_id="commit_voice_123")

        class _FakeConstructService:
            def __init__(self) -> None:
                self.engine = _FakeEngine()

            def list_cards(self, kind: str) -> list[dict]:
                if kind == "models":
                    return [
                        {
                            "model_id": "m1",
                            "title": "Lenz Flux Opposition",
                            "status": "active",
                            "recognition_cues": ["changing magnetic flux"],
                            "common_traps": ["sign reversal"],
                        }
                    ]
                if kind == "gaps":
                    return [
                        {
                            "gap_id": "g1",
                            "knowledge_id": "physics/em/lenz-law",
                            "mastery": "resolved",
                            "observable_problem": "Confuses induced field with external field",
                        }
                    ]
                return []

        class _FakeTrailers:
            def __init__(self, **kwargs) -> None:
                self.kwargs = kwargs

        fake_construct_pkg = types.ModuleType("deeptutor.learning.construct")
        fake_construct_svc_mod = types.ModuleType("deeptutor.learning.construct.service")
        fake_construct_svc_mod.KnowledgeConstructService = _FakeConstructService  # type: ignore[attr-defined]
        fake_timeline_pkg = types.ModuleType("deeptutor.learning.timeline")
        fake_timeline_obj_mod = types.ModuleType("deeptutor.learning.timeline.objects")
        fake_timeline_obj_mod.CommitTrailers = _FakeTrailers  # type: ignore[attr-defined]

        class _FakeJournalStore:
            def add_record(self, *, title: str, insight: str):
                return types.SimpleNamespace(accepted=True, record_id="rec_1", message="ok")

            def note_session(self, *, summary: str, next_focus: str):
                return None

        session = RealtimeVoiceSession(send_json=lambda _ev: asyncio.sleep(0))
        session.learning_journal_store = _FakeJournalStore()
        try:
            with patch.dict(
                sys.modules,
                {
                    "deeptutor.learning.construct": fake_construct_pkg,
                    "deeptutor.learning.construct.service": fake_construct_svc_mod,
                    "deeptutor.learning.timeline": fake_timeline_pkg,
                    "deeptutor.learning.timeline.objects": fake_timeline_obj_mod,
                },
            ):
                snippet = build_learner_profile_snippet(session)
                self.assertIn("Lenz Flux Opposition", snippet)
                self.assertIn("physics/em/lenz-law", snippet)

                tool = RecordLearningNoteTool()
                res = await tool.execute_voice(
                    {
                        "title": "Lenz Law Check",
                        "insight": "Distinguished induced field from original flux",
                        "next_focus": "Try dual-loop transfer problem",
                    },
                    session,
                )
                self.assertTrue(res["ok"])
                self.assertEqual(res.get("timeline_commit_id"), "commit_voice_123")
                self.assertEqual(len(committed_calls), 1)
                self.assertEqual(committed_calls[0]["action"], "voice-review")
        finally:
            await session.close()


if __name__ == "__main__":
    unittest.main()
