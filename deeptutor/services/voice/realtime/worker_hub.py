"""Reverse GPU worker registration, token verification, and audio/event hub."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from contextlib import suppress
import json
import logging
import os
from pathlib import Path
import secrets
import time
from typing import Any

from fastapi import WebSocket

logger = logging.getLogger(__name__)

WorkerEventCallback = Callable[[dict[str, Any]], Awaitable[None]]
WorkerAudioCallback = Callable[[bytes], Awaitable[None]]


def _token_file_path() -> Path:
    home = os.environ.get("DEEPTUTOR_HOME")
    if home:
        return Path(home) / "data" / "user" / "runtime" / "gpu_worker_token"
    try:
        from deeptutor.services.path_service import get_path_service

        return get_path_service().get_data_root() / "user" / "runtime" / "gpu_worker_token"
    except Exception:
        return Path.cwd() / "data" / "user" / "runtime" / "gpu_worker_token"


def get_or_create_worker_token() -> str:
    """Return the GPU worker bearer token from env or persistent runtime file."""
    env_token = str(os.environ.get("DEEPTUTOR_GPU_WORKER_TOKEN") or "").strip()
    if env_token:
        return env_token
    path = _token_file_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        existing = path.read_text(encoding="utf-8").strip()
        if existing:
            return existing
    token = secrets.token_urlsafe(24)
    path.write_text(token + "\n", encoding="utf-8")
    with suppress(OSError):
        os.chmod(path, 0o600)
    return token


def verify_worker_token(candidate: str | None) -> bool:
    """Constant-time check for worker authentication."""
    if not candidate:
        return False
    expected = get_or_create_worker_token()
    return secrets.compare_digest(candidate.strip(), expected)


class GPUWorkerHub:
    """Coordinates a single reverse-connected GPU voice worker and active session."""

    def __init__(self) -> None:
        self._ws: WebSocket | None = None
        self._send_lock = asyncio.Lock()
        self._worker_info: dict[str, Any] = {}
        self._on_event: WorkerEventCallback | None = None
        self._on_audio: WorkerAudioCallback | None = None

    @property
    def is_connected(self) -> bool:
        return self._ws is not None

    @property
    def worker_info(self) -> dict[str, Any]:
        return dict(self._worker_info) if self._ws is not None else {}

    async def register(self, ws: WebSocket, info: dict[str, Any] | None = None) -> None:
        previous = self._ws
        self._ws = ws
        self._worker_info = {
            **(info or {}),
            "connected_at": round(time.time(), 3),
        }
        if previous is not None and previous is not ws:
            with suppress(Exception):
                await previous.close(code=4000, reason="superseded_by_new_worker")

    async def unregister(self, ws: WebSocket) -> None:
        if self._ws is ws:
            self._ws = None
            self._worker_info = {}

    def bind_session(
        self,
        *,
        on_event: WorkerEventCallback,
        on_audio: WorkerAudioCallback,
    ) -> None:
        self._on_event = on_event
        self._on_audio = on_audio

    def unbind_session(self, on_event: WorkerEventCallback) -> None:
        if self._on_event is on_event:
            self._on_event = None
            self._on_audio = None

    async def send_json_to_worker(self, payload: dict[str, Any]) -> bool:
        ws = self._ws
        if ws is None:
            return False
        async with self._send_lock:
            if self._ws is not ws:
                return False
            try:
                await ws.send_text(json.dumps(payload, ensure_ascii=False))
                return True
            except Exception as exc:
                logger.warning("Failed sending JSON to GPU worker: %s", exc)
                await self.unregister(ws)
                return False

    async def send_audio_to_worker(self, pcm16_16k: bytes) -> bool:
        ws = self._ws
        if ws is None or not pcm16_16k:
            return False
        async with self._send_lock:
            if self._ws is not ws:
                return False
            try:
                await ws.send_bytes(pcm16_16k)
                return True
            except Exception as exc:
                logger.warning("Failed sending audio to GPU worker: %s", exc)
                await self.unregister(ws)
                return False

    async def dispatch_from_worker_json(self, msg: dict[str, Any]) -> None:
        callback = self._on_event
        if callback is not None:
            await callback(msg)

    async def dispatch_from_worker_audio(self, pcm24k: bytes) -> None:
        callback = self._on_audio
        if callback is not None and pcm24k:
            await callback(pcm24k)


_HUB: GPUWorkerHub | None = None


def get_gpu_worker_hub() -> GPUWorkerHub:
    global _HUB
    if _HUB is None:
        _HUB = GPUWorkerHub()
    return _HUB
