"""Abstract base interface for realtime voice & co-control adapters."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from ..session import RealtimeVoiceSession


class BaseRealtimeVoiceAdapter(ABC):
    """Provider-agnostic full-duplex voice adapter."""

    name: str = "base"

    async def connect(self, session: RealtimeVoiceSession) -> None:
        """Initialize provider resources for ``session``."""

    @abstractmethod
    async def handle_text(self, text: str, session: RealtimeVoiceSession, turn_id: int) -> None:
        """Handle a learner utterance or simulated speech turn."""

    async def handle_audio(self, pcm_bytes: bytes, session: RealtimeVoiceSession) -> None:
        """Handle incoming 16kHz PCM16LE mono audio bytes."""

    @abstractmethod
    async def handle_ui_event(
        self,
        event_name: str,
        payload: dict[str, Any],
        session: RealtimeVoiceSession,
        turn_id: int,
    ) -> None:
        """React in real time to learner interaction inside the shared stage."""

    async def handle_barge_in(self, session: RealtimeVoiceSession) -> None:
        """Abort any active provider generation immediately."""

    async def close(self) -> None:
        """Release adapter resources."""
