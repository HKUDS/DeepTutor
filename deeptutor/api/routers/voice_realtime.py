"""Realtime full-duplex voice, multi-layer teaching, & co-control WebSocket router."""

from __future__ import annotations

import asyncio
import base64
from contextlib import suppress
import json
import logging
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field

from deeptutor.api.routers.auth import require_learning_surface
from deeptutor.services.config.model_catalog import (
    REALTIME_VOICE_SERVICE_NAME,
    get_model_catalog_service,
    get_realtime_voice_config,
)
from deeptutor.services.model_selection.tasks import (
    TASK_OVERRIDES_KEY,
    TASK_SERVICE,
    TaskKind,
    task_override,
)
from deeptutor.services.voice.realtime import (
    RealtimeVoiceSession,
    make_event,
    resolve_layer_summary,
)
from deeptutor.services.voice.realtime.adapters import (
    GeminiLiveRealtimeAdapter,
    LocalDuplexAdapter,
    RemoteOmniRealtimeAdapter,
    ReverseWorkerAdapter,
)
from deeptutor.services.voice.realtime.presets import FREE_WHITEBOARD_HTML
from deeptutor.services.voice.realtime.protocol import StageSandboxAction
from deeptutor.services.voice.realtime.worker_hub import (
    get_gpu_worker_hub,
    verify_worker_token,
)

logger = logging.getLogger(__name__)

router = APIRouter()

_MAX_MEDIA_UPLOAD_BYTES = 20 * 1024 * 1024
_DEFAULT_GEMINI_WS_URL = (
    "wss://generativelanguage.googleapis.com/ws/"
    "google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent"
)
_VOICE_PRESETS = ["Aoede", "Puck", "Kore", "Charon", "Fenrir", "Leda", "Orus", "Zephyr"]


class RealtimeVoiceConfigUpdate(BaseModel):
    provider: str = "gemini_live"
    endpoint_url: str = ""
    api_key: str | None = None
    model: str = "models/gemini-4-live"
    voice: str = "Aoede"
    show_captions: bool = False
    default_pause_grace_ms: int = Field(default=750, ge=300, le=5000)
    thinking_mode: str = "auto"
    proactive_video: bool = True
    dispatcher_choice: str = "inherit"
    thinker_choice: str = "inherit"
    models: list[dict[str, str]] | None = None


class RealtimeVoiceProbeRequest(BaseModel):
    provider: str = "gemini_live"
    endpoint_url: str = ""
    api_key: str | None = None


def _require_settings_admin() -> None:
    from deeptutor.multi_user.context import get_current_user

    if not get_current_user().is_admin:
        raise HTTPException(status_code=403, detail="Admin access required")


def _scrub_secret(text: Any, secret: str) -> str:
    raw = str(text or "")
    cleaned_secret = str(secret or "").strip()
    if cleaned_secret:
        raw = raw.replace(cleaned_secret, "***")
        raw = raw.replace(quote(cleaned_secret, safe=""), "***")
    return raw


def _select_adapter(config: dict[str, Any], override: dict[str, Any] | None = None):
    merged = {**config, **(override or {})}
    explicit = str((override or {}).get("adapter") or "").strip().lower()
    provider = str(merged.get("adapter") or merged.get("provider") or "").strip().lower()
    endpoint_url = str(merged.get("endpoint_url") or "").strip()
    api_key = str(merged.get("api_key") or "").strip()
    if explicit == "local_duplex":
        return LocalDuplexAdapter()
    if provider in {"gemini_live", "gemini"} and (api_key or "key=" in endpoint_url):
        return GeminiLiveRealtimeAdapter(
            api_key=api_key,
            endpoint_url=endpoint_url,
            model=str(merged.get("model") or ""),
            voice=str(merged.get("voice") or ""),
            proactive_video=bool(merged.get("proactive_video", True)),
        )
    if provider == "remote_omni" and endpoint_url:
        return RemoteOmniRealtimeAdapter(
            endpoint_url=endpoint_url,
            api_key=api_key,
            model=str(merged.get("model") or ""),
            voice=str(merged.get("voice") or ""),
        )
    if explicit == "reverse_gpu_worker" or (not explicit and get_gpu_worker_hub().is_connected):
        return ReverseWorkerAdapter()
    return LocalDuplexAdapter()


def _task_choice_to_value(override: dict[str, Any] | None) -> str:
    if not isinstance(override, dict):
        return "global"
    mode = override.get("mode")
    if mode == "inherit":
        return "inherit"
    if mode == "reference":
        sel = override.get("selection") or {}
        pid = str(sel.get("profile_id") or "")
        mid = str(sel.get("model_id") or "")
        return f"llm:{pid}:{mid}" if (pid and mid) else "global"
    if mode == "profiles":
        pid = str(override.get("active_profile_id") or "")
        mid = str(override.get("active_model_id") or "")
        return f"task:{pid}:{mid}" if (pid and mid) else "global"
    return "global"


def _value_to_task_override(value: str) -> dict[str, Any] | None:
    cleaned = str(value or "").strip()
    if not cleaned or cleaned == "global":
        return None
    if cleaned == "inherit":
        return {"mode": "inherit"}
    parts = cleaned.split(":", 2)
    if len(parts) == 3:
        service_kind, pid, mid = parts
        if service_kind == "llm" and pid and mid:
            return {"mode": "reference", "selection": {"profile_id": pid, "model_id": mid}}
        if service_kind == "task" and pid and mid:
            return {"mode": "profiles", "active_profile_id": pid, "active_model_id": mid}
    return None


def _enumerate_llm_choices(catalog: dict[str, Any]) -> list[dict[str, str]]:
    choices: list[dict[str, str]] = []
    services = catalog.get("services") if isinstance(catalog, dict) else {}
    for sname in ("llm", "task"):
        svc = (services or {}).get(sname)
        if not isinstance(svc, dict):
            continue
        for profile in svc.get("profiles") or []:
            if not isinstance(profile, dict) or profile.get("provider_only"):
                continue
            pid = str(profile.get("id") or "")
            pname = str(profile.get("name") or profile.get("binding") or sname)
            for model in profile.get("models") or []:
                if not isinstance(model, dict):
                    continue
                mid = str(model.get("id") or "")
                mname = str(model.get("model") or "").strip()
                dname = str(model.get("name") or mname).strip()
                if pid and mid and mname:
                    choices.append(
                        {
                            "value": f"{sname}:{pid}:{mid}",
                            "label": f"{dname} · {pname}",
                            "model": mname,
                            "service": sname,
                        }
                    )
    return choices


def _read_personal_voice_prefs() -> dict[str, str]:
    """Read per-user realtime voice tutor preferences from the caller's interface.json."""
    teaching_style = "adaptive"
    pause_tolerance = "balanced"
    persona = ""
    custom_instruction = ""
    with suppress(Exception):
        from deeptutor.services.settings.interface_settings import get_ui_settings

        ui = get_ui_settings()
        raw_style = str(ui.get("voice_teaching_style") or "adaptive").strip().lower()
        if raw_style in {"adaptive", "lecture_first", "socratic"}:
            teaching_style = raw_style
        raw_pause = str(ui.get("voice_pause_tolerance") or "balanced").strip().lower()
        if raw_pause in {"fast", "balanced", "patient"}:
            pause_tolerance = raw_pause
        persona = str(ui.get("voice_persona") or "").strip()
        custom_instruction = str(ui.get("voice_custom_instruction") or "").strip()
    return {
        "teaching_style": teaching_style,
        "pause_tolerance": pause_tolerance,
        "persona": persona,
        "custom_instruction": custom_instruction,
    }


def _build_realtime_config_payload(catalog: dict[str, Any]) -> dict[str, Any]:
    cfg = get_realtime_voice_config(catalog)
    personal = _read_personal_voice_prefs()
    services = catalog.get("services") if isinstance(catalog, dict) else {}
    raw_rt = (services or {}).get(REALTIME_VOICE_SERVICE_NAME) or {}
    profiles = [p for p in (raw_rt.get("profiles") or []) if isinstance(p, dict)]
    active_pid = raw_rt.get("active_profile_id")
    active_profile = next(
        (p for p in profiles if p.get("id") == active_pid),
        profiles[0] if profiles else {},
    )
    models = [
        {
            "id": str(m.get("id") or ""),
            "name": str(m.get("name") or m.get("model") or ""),
            "model": str(m.get("model") or ""),
            "voice": str(m.get("voice") or ""),
        }
        for m in (active_profile.get("models") or [])
        if isinstance(m, dict) and str(m.get("model") or "").strip()
    ]
    return {
        "schema_version": "deeptutor.voice-realtime-config/v1",
        "realtime_voice": {
            "configured": bool(cfg.get("configured")),
            "provider": str(cfg.get("provider") or "gemini_live"),
            "endpoint_url": str(cfg.get("endpoint_url") or _DEFAULT_GEMINI_WS_URL),
            "has_api_key": bool(cfg.get("api_key")),
            "api_key_masked": "***" if cfg.get("api_key") else "",
            "model": str(cfg.get("model") or ""),
            "voice": str(cfg.get("voice") or "Aoede"),
            "show_captions": bool(cfg.get("show_captions", False)),
            "default_pause_grace_ms": int(cfg.get("default_pause_grace_ms") or 750),
            "thinking_mode": str(cfg.get("thinking_mode") or "auto"),
            "proactive_video": bool(cfg.get("proactive_video", True)),
            "teaching_style": personal["teaching_style"],
            "pause_tolerance": personal["pause_tolerance"],
            "models": models,
        },
        "layer_assignments": {
            "dispatcher": _task_choice_to_value(
                task_override(catalog, TaskKind.REALTIME_DISPATCHER)
            ),
            "thinker": _task_choice_to_value(task_override(catalog, TaskKind.REALTIME_THINKER)),
        },
        "resolved_layers": resolve_layer_summary(catalog),
        "llm_choices": _enumerate_llm_choices(catalog),
        "voice_presets": list(_VOICE_PRESETS),
        "available_adapters": ["gemini_live", "remote_omni", "reverse_gpu_worker", "local_duplex"],
    }


@router.get("/api/voice/realtime/status", dependencies=[Depends(require_learning_surface)])
@router.get("/api/v1/voice/realtime/status", dependencies=[Depends(require_learning_surface)])
async def realtime_voice_status() -> dict[str, Any]:
    """Return redacted realtime voice configuration summary and multi-layer model status."""
    catalog = get_model_catalog_service().load()
    cfg = get_realtime_voice_config(catalog)
    hub = get_gpu_worker_hub()
    return {
        "schema_version": "deeptutor.voice-realtime/v1",
        "configured": bool(cfg.get("configured") or hub.is_connected),
        "active_provider": "reverse_gpu_worker"
        if hub.is_connected
        else (cfg.get("provider") or "local_duplex"),
        "has_endpoint_url": bool(cfg.get("endpoint_url")),
        "has_api_key": bool(cfg.get("api_key")),
        "model": cfg.get("model") or "",
        "voice": cfg.get("voice") or "",
        "show_captions": bool(cfg.get("show_captions", False)),
        "default_pause_grace_ms": int(cfg.get("default_pause_grace_ms") or 750),
        "thinking_mode": str(cfg.get("thinking_mode") or "auto"),
        "proactive_video": bool(cfg.get("proactive_video", True)),
        "layers": resolve_layer_summary(catalog),
        "gpu_worker_connected": hub.is_connected,
        "gpu_worker_info": hub.worker_info,
        "available_adapters": ["local_duplex", "gemini_live", "remote_omni", "reverse_gpu_worker"],
    }


@router.get("/api/voice/realtime/config", dependencies=[Depends(require_learning_surface)])
async def get_realtime_config_endpoint() -> dict[str, Any]:
    """Return redacted 3-layer realtime teaching configuration and selectable models."""
    catalog = get_model_catalog_service().load()
    return _build_realtime_config_payload(catalog)


@router.put("/api/voice/realtime/config", dependencies=[Depends(require_learning_surface)])
async def update_realtime_config_endpoint(payload: RealtimeVoiceConfigUpdate) -> dict[str, Any]:
    """Update realtime voice provider/key/preferences and Layer 2/3 model assignments."""
    _require_settings_admin()
    svc = get_model_catalog_service()

    def _mutate(catalog: dict[str, Any]) -> None:
        services = catalog.setdefault("services", {})
        existing_cfg = get_realtime_voice_config(catalog)
        existing_rt = services.get(REALTIME_VOICE_SERVICE_NAME)
        if not isinstance(existing_rt, dict):
            existing_rt = {"active_profile_id": None, "active_model_id": None, "profiles": []}
            services[REALTIME_VOICE_SERVICE_NAME] = existing_rt

        raw_key = payload.api_key
        if raw_key is None or raw_key.strip() in {"", "***"}:
            resolved_key = str(existing_cfg.get("api_key") or "")
        else:
            resolved_key = raw_key.strip()

        provider = str(payload.provider or "gemini_live").strip().lower()
        default_url = _DEFAULT_GEMINI_WS_URL if provider in {"gemini_live", "gemini"} else ""
        endpoint_url = str(payload.endpoint_url or "").strip() or default_url
        model_id_str = str(payload.model or "").strip()
        if (
            provider in {"gemini_live", "gemini"}
            and model_id_str
            and not model_id_str.startswith(("models/", "publishers/"))
        ):
            model_id_str = f"models/{model_id_str}"
        voice = str(payload.voice or "Aoede").strip() or "Aoede"

        profiles = [p for p in (existing_rt.get("profiles") or []) if isinstance(p, dict)]
        target_pid = "realtime_voice-profile-primary"
        existing_profile = next(
            (p for p in profiles if p.get("id") == existing_rt.get("active_profile_id")),
            profiles[0] if profiles else None,
        )
        if existing_profile and existing_profile.get("id"):
            target_pid = str(existing_profile["id"])

        existing_models = [
            dict(m) for m in ((existing_profile or {}).get("models") or []) if isinstance(m, dict)
        ]
        if payload.models:
            normalized_models: list[dict[str, Any]] = []
            for idx, item in enumerate(payload.models):
                m_val = str(item.get("model") or "").strip()
                if not m_val:
                    continue
                normalized_models.append(
                    {
                        "id": str(item.get("id") or f"realtime_voice-model-{idx}"),
                        "name": str(item.get("name") or m_val),
                        "model": m_val,
                        "voice": str(item.get("voice") or voice),
                        "endpoint_url": "",
                    }
                )
            if normalized_models:
                existing_models = normalized_models

        active_mid = None
        for item in existing_models:
            if item.get("model") == model_id_str:
                item["voice"] = voice
                active_mid = str(item.get("id"))
                break
        if active_mid is None and model_id_str:
            active_mid = f"realtime_voice-model-{model_id_str.replace('/', '-')}"
            existing_models.insert(
                0,
                {
                    "id": active_mid,
                    "name": model_id_str.removeprefix("models/"),
                    "model": model_id_str,
                    "voice": voice,
                    "endpoint_url": "",
                },
            )
        if active_mid is None and existing_models:
            active_mid = str(existing_models[0].get("id"))

        new_profile = {
            "id": target_pid,
            "name": "Gemini Live" if provider in {"gemini_live", "gemini"} else provider,
            "provider": provider,
            "binding": provider,
            "endpoint_url": endpoint_url,
            "base_url": endpoint_url,
            "api_key": resolved_key,
            "extra_headers": {},
            "models": existing_models,
        }
        other_profiles = [p for p in profiles if p.get("id") != target_pid]
        existing_rt["profiles"] = [new_profile, *other_profiles]
        existing_rt["active_profile_id"] = target_pid
        existing_rt["active_model_id"] = active_mid
        existing_rt["show_captions"] = bool(payload.show_captions)
        existing_rt["default_pause_grace_ms"] = int(payload.default_pause_grace_ms)
        raw_tm = str(payload.thinking_mode or "auto").strip().lower()
        existing_rt["thinking_mode"] = raw_tm if raw_tm in {"auto", "on", "off"} else "auto"
        existing_rt["proactive_video"] = bool(payload.proactive_video)

        task_svc = services.setdefault(TASK_SERVICE, {})
        overrides = task_svc.setdefault(TASK_OVERRIDES_KEY, {})
        if isinstance(overrides, dict):
            for kind, choice_val in (
                (str(TaskKind.REALTIME_DISPATCHER), payload.dispatcher_choice),
                (str(TaskKind.REALTIME_THINKER), payload.thinker_choice),
            ):
                parsed_override = _value_to_task_override(choice_val)
                if parsed_override is None:
                    overrides.pop(kind, None)
                else:
                    overrides[kind] = parsed_override

    saved = svc.update(_mutate)
    return _build_realtime_config_payload(saved)


@router.post("/api/voice/realtime/probe", dependencies=[Depends(require_learning_surface)])
async def probe_realtime_models(payload: RealtimeVoiceProbeRequest) -> dict[str, Any]:
    """Test realtime provider connectivity and discover available bidirectional live models."""
    _require_settings_admin()
    provider = str(payload.provider or "gemini_live").strip().lower()
    raw_key = str(payload.api_key or "").strip()
    if not raw_key or raw_key == "***":
        raw_key = str(get_realtime_voice_config().get("api_key") or "").strip()

    if provider in {"gemini_live", "gemini"}:
        if not raw_key:
            raise HTTPException(status_code=400, detail="请先输入 Gemini API Key")
        import httpx

        url = f"https://generativelanguage.googleapis.com/v1beta/models?key={quote(raw_key, safe='')}&pageSize=200"
        try:
            async with httpx.AsyncClient(timeout=12.0) as client:
                resp = await client.get(url)
            if resp.status_code != 200:
                detail = _scrub_secret(resp.text[:240], raw_key)
                raise HTTPException(
                    status_code=502, detail=f"Gemini 连通性检查失败 ({resp.status_code}): {detail}"
                )
            data = resp.json()
            live_models = []
            for item in data.get("models") or []:
                methods = item.get("supportedGenerationMethods") or []
                if "bidiGenerateContent" in methods:
                    name = str(item.get("name") or "")
                    if "transcribe" in name or "translate" in name or "robotics" in name:
                        continue
                    live_models.append(
                        {
                            "id": name,
                            "name": str(item.get("displayName") or name.removeprefix("models/")),
                        }
                    )
            return {
                "ok": True,
                "provider": "gemini_live",
                "models": live_models,
                "message": f"连通成功，发现 {len(live_models)} 个原生双向语音模型",
            }
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(
                status_code=502,
                detail=f"Gemini 探测异常: {_scrub_secret(exc, raw_key)}",
            ) from None

    return {
        "ok": True,
        "provider": provider,
        "models": [],
        "message": f"已保存 {provider} 配置",
    }


@router.websocket("/api/voice/realtime/worker")
@router.websocket("/api/v1/voice/realtime/worker")
async def realtime_gpu_worker_ws(ws: WebSocket) -> None:
    """Reverse WebSocket endpoint for an authenticated remote GPU voice worker."""
    auth_header = str(ws.headers.get("authorization") or "")
    bearer = auth_header[7:].strip() if auth_header.lower().startswith("bearer ") else ""
    token = str(ws.query_params.get("token") or bearer or "").strip()

    if not verify_worker_token(token):
        await ws.accept()
        await ws.close(code=4401)
        return

    await ws.accept()
    hub = get_gpu_worker_hub()
    await hub.register(ws, {"remote": ws.client.host if ws.client else "unknown"})
    try:
        while True:
            message = await ws.receive()
            if message.get("type") == "websocket.disconnect":
                break
            if message.get("bytes") is not None:
                await hub.dispatch_from_worker_audio(message["bytes"])
                continue
            raw_text = message.get("text")
            if raw_text is None:
                continue
            try:
                msg = json.loads(raw_text)
            except json.JSONDecodeError:
                continue
            if not isinstance(msg, dict):
                continue
            msg_type = str(msg.get("type") or "")
            if msg_type == "worker.register":
                info = msg.get("info") if isinstance(msg.get("info"), dict) else {}
                await hub.register(ws, info)
                await ws.send_text(json.dumps({"type": "worker.registered", "status": "ok"}))
            elif msg_type == "worker.ping":
                await ws.send_text(json.dumps({"type": "worker.pong"}))
            else:
                await hub.dispatch_from_worker_json(msg)
    except WebSocketDisconnect:
        pass
    finally:
        await hub.unregister(ws)


@router.websocket("/api/voice/realtime")
@router.websocket("/api/v1/voice/realtime")
async def realtime_voice_ws(ws: WebSocket) -> None:
    """Bidirectional full-duplex voice, multimodal input, 3-layer orchestration & co-control WS."""
    from deeptutor.api.routers.auth import ws_auth_failed, ws_require_auth
    from deeptutor.multi_user.context import reset_current_user
    from deeptutor.services.workspace.context import install_workspace_scope

    user_token = await ws_require_auth(ws)
    if user_token is ws_auth_failed:
        return

    workspace_id = str(ws.query_params.get("workspace_id") or "").strip()
    session_id = str(ws.query_params.get("session_id") or "").strip() or None
    if workspace_id:
        with suppress(Exception):
            install_workspace_scope(workspace_id)

    await ws.accept()
    closed = False
    send_lock = asyncio.Lock()

    async def safe_send_json(payload: dict[str, Any]) -> None:
        nonlocal closed
        if closed:
            return
        async with send_lock:
            if closed:
                return
            try:
                await ws.send_text(json.dumps(payload, ensure_ascii=False, default=str))
            except Exception:
                closed = True

    async def safe_send_audio(pcm_bytes: bytes) -> None:
        nonlocal closed
        if closed or not pcm_bytes:
            return
        async with send_lock:
            if closed:
                return
            try:
                await ws.send_bytes(pcm_bytes)
            except Exception:
                closed = True

    catalog = get_model_catalog_service().load()
    cfg = get_realtime_voice_config(catalog)
    personal = _read_personal_voice_prefs()
    session = RealtimeVoiceSession(send_json=safe_send_json, send_audio=safe_send_audio)
    session.layer_summary = resolve_layer_summary(catalog)
    session.thinking_mode = str(cfg.get("thinking_mode") or "auto")
    session.proactive_video = bool(cfg.get("proactive_video", True))
    session.teaching_style = personal["teaching_style"]
    session.pause_tolerance = personal["pause_tolerance"]
    session.persona_name = personal["persona"]
    session.custom_instruction = personal["custom_instruction"]
    await session.bind_context(
        session_id=session_id,
        workspace_id=workspace_id,
        default_pause_grace_ms=int(cfg.get("default_pause_grace_ms") or 750),
    )

    adapter = _select_adapter(cfg)
    session.attach_adapter(adapter)
    try:
        try:
            await adapter.connect(session)
        except Exception as exc:
            logger.warning(
                "Realtime adapter connect failed (%s), falling back to local_duplex", exc
            )
            await safe_send_json(
                make_event(
                    "notice",
                    detail=f"Remote endpoint unavailable ({exc}); switched to local_duplex.",
                )
            )
            adapter = LocalDuplexAdapter()
            session.attach_adapter(adapter)
            await adapter.connect(session)

        await session.start()
        await safe_send_json(
            make_event(
                "session.ready",
                adapter=getattr(adapter, "name", "local_duplex"),
                session_id=session.history.session_id if session.history else None,
                show_captions=bool(cfg.get("show_captions", False)),
                default_pause_grace_ms=int(cfg.get("default_pause_grace_ms") or 750),
                thinking_mode=session.thinking_mode,
                proactive_video=session.proactive_video,
                teaching_style=session.teaching_style,
                pause_tolerance=session.pause_tolerance,
                standby=session.standby_active,
                layers=session.layer_summary,
                features=[
                    "adaptive_turn_policy",
                    "barge_in",
                    "route_c_stage",
                    "multi_layer_orchestration",
                    "multimodal_vision_upload",
                    "history_persistence",
                ],
            )
        )
        if not session.stage.snapshot.sandbox_mounted:
            await session.emit_sandbox(
                StageSandboxAction(
                    action="mount",
                    scene_id="free_board",
                    html=FREE_WHITEBOARD_HTML,
                )
            )

        while not closed:
            message = await ws.receive()
            msg_type = message.get("type")
            if msg_type == "websocket.disconnect":
                break
            if message.get("bytes") is not None:
                await session.handle_audio_input(message["bytes"])
                continue
            raw_text = message.get("text")
            if raw_text is None:
                continue
            try:
                frame = json.loads(raw_text)
            except json.JSONDecodeError:
                await safe_send_json(make_event("error", detail="Invalid JSON frame"))
                continue
            if not isinstance(frame, dict):
                continue

            frame_type = str(frame.get("type") or "").strip()
            if frame_type == "session.start":
                req_ws = str(frame.get("workspace_id") or workspace_id or "").strip()
                req_sid = str(frame.get("session_id") or "").strip() or (
                    session.history.session_id if session.history else None
                )
                req_kbs = frame.get("knowledge_bases")
                if req_ws:
                    with suppress(Exception):
                        install_workspace_scope(req_ws)
                await session.bind_context(
                    session_id=req_sid,
                    workspace_id=req_ws,
                    knowledge_bases=req_kbs if isinstance(req_kbs, list) else None,
                )
                if frame.get("adapter") or frame.get("endpoint_url") or frame.get("model"):
                    await adapter.close()
                    adapter = _select_adapter(cfg, frame)
                    session.attach_adapter(adapter)
                    await adapter.connect(session)
                await safe_send_json(
                    make_event(
                        "session.ready",
                        adapter=getattr(adapter, "name", "local_duplex"),
                        session_id=session.history.session_id if session.history else None,
                        show_captions=bool(cfg.get("show_captions", False)),
                        layers=session.layer_summary,
                    )
                )
            elif frame_type == "text.input":
                await session.handle_text_input(str(frame.get("text") or ""))
            elif frame_type == "video.frame":
                await session.handle_video_frame(
                    str(frame.get("mime_type") or "image/jpeg"),
                    str(frame.get("data") or ""),
                    source=str(frame.get("source") or "camera"),
                )
            elif frame_type == "media.upload":
                b64_payload = str(frame.get("data") or "")
                if "," in b64_payload and b64_payload.startswith("data:"):
                    b64_payload = b64_payload.split(",", 1)[1]
                try:
                    raw_bytes = base64.b64decode(b64_payload)
                except Exception:
                    await safe_send_json(make_event("error", detail="Invalid base64 media payload"))
                    continue
                if len(raw_bytes) > _MAX_MEDIA_UPLOAD_BYTES:
                    await safe_send_json(
                        make_event("error", detail="Uploaded file exceeds 20MB limit")
                    )
                    continue
                result = await session.handle_media_upload(
                    filename=str(frame.get("filename") or "upload"),
                    mime_type=str(frame.get("mime_type") or "application/octet-stream"),
                    raw_bytes=raw_bytes,
                    pin_to_stage=bool(frame.get("pin_to_stage", True)),
                    source=str(frame.get("source") or "upload"),
                )
                await safe_send_json(make_event("media.ack", **result))
            elif frame_type == "barge_in":
                result = await session.handle_barge_in(
                    reason=str(frame.get("reason") or "user_barge_in")
                )
                await safe_send_json(make_event("barge_in.ack", **result))
            elif frame_type == "ui.event":
                await session.handle_ui_event(
                    str(frame.get("event") or "interaction"),
                    frame.get("payload") if isinstance(frame.get("payload"), dict) else {},
                )
            elif frame_type == "stage.state":
                state = frame.get("state")
                if isinstance(state, dict):
                    session.stage.ingest_stage_state(state)
            elif frame_type == "playback.state":
                session.update_client_playback(
                    playing=bool(frame.get("playing")),
                    remaining_ms=int(frame.get("remaining_ms") or 0),
                )
            elif frame_type == "video.status":
                await session.handle_video_status(
                    source=str(frame.get("source") or "screen"),
                    active=bool(frame.get("active")),
                )
            elif frame_type == "session.prefs.update":
                next_tm = frame.get("thinking_mode")
                next_pv = frame.get("proactive_video")
                next_cap = frame.get("show_captions")
                next_style = frame.get("teaching_style")
                next_pause = frame.get("pause_tolerance")
                updated_prefs = await session.update_live_preferences(
                    thinking_mode=str(next_tm) if next_tm is not None else None,
                    proactive_video=bool(next_pv) if next_pv is not None else None,
                    show_captions=bool(next_cap) if next_cap is not None else None,
                    teaching_style=str(next_style) if next_style is not None else None,
                    pause_tolerance=str(next_pause) if next_pause is not None else None,
                )
                if next_style is not None or next_pause is not None:
                    with suppress(Exception):
                        from deeptutor.services.settings.interface_settings import (
                            update_ui_settings,
                        )

                        personal_patch: dict[str, Any] = {}
                        if next_style is not None:
                            personal_patch["voice_teaching_style"] = updated_prefs["teaching_style"]
                        if next_pause is not None:
                            personal_patch["voice_pause_tolerance"] = updated_prefs[
                                "pause_tolerance"
                            ]
                        if personal_patch:
                            update_ui_settings(personal_patch)
                with suppress(Exception):
                    from deeptutor.multi_user.context import get_current_user

                    if get_current_user().is_admin:

                        def _persist_prefs(cat: dict[str, Any]) -> None:
                            svcs = cat.setdefault("services", {})
                            rt_cfg = svcs.setdefault(REALTIME_VOICE_SERVICE_NAME, {})
                            if isinstance(rt_cfg, dict):
                                rt_cfg["thinking_mode"] = updated_prefs["thinking_mode"]
                                rt_cfg["proactive_video"] = updated_prefs["proactive_video"]
                                if "show_captions" in updated_prefs:
                                    rt_cfg["show_captions"] = bool(updated_prefs["show_captions"])

                        get_model_catalog_service().update(_persist_prefs)
            elif frame_type == "mic.status":
                # Keep-alive metadata frame; no-op when already tracked client-side
                pass
            elif frame_type == "hint.next":
                await session.reveal_next_hint()
            else:
                await safe_send_json(
                    make_event("error", detail=f"Unsupported frame type: {frame_type}")
                )
    except WebSocketDisconnect:
        pass
    finally:
        closed = True
        with suppress(Exception):
            await session.close()
        reset_current_user(user_token)
