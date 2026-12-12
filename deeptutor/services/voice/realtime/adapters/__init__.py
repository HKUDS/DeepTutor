"""Realtime voice adapter registry."""

from .base import BaseRealtimeVoiceAdapter
from .gemini_live import GeminiLiveRealtimeAdapter
from .local_duplex import LocalDuplexAdapter
from .remote_omni import RemoteOmniRealtimeAdapter
from .reverse_worker import ReverseWorkerAdapter

__all__ = [
    "BaseRealtimeVoiceAdapter",
    "GeminiLiveRealtimeAdapter",
    "LocalDuplexAdapter",
    "RemoteOmniRealtimeAdapter",
    "ReverseWorkerAdapter",
]
