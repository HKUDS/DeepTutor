"""Short-lived, process-local storage for completed read-aloud audio files."""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import asdict
from hashlib import sha256
import json
from threading import Lock
from time import monotonic

from .config import TTSConfig

AudioFile = tuple[bytes, str]


def replay_key(user_id: str, text: str, config: TTSConfig) -> bytes:
    # Vary on every effective setting, including provider credentials, without
    # retaining them or the spoken text in the cache key.
    fields = json.dumps([user_id, text, asdict(config)], sort_keys=True, ensure_ascii=False)
    return sha256(fields.encode("utf-8")).digest()


class AudioReplayCache:
    def __init__(
        self, *, max_bytes: int = 32 * 1024 * 1024, max_entries: int = 64, ttl: float = 30 * 60
    ) -> None:
        self.max_bytes = max_bytes
        self.max_entries = max_entries
        self.ttl = ttl
        self._entries: OrderedDict[bytes, tuple[float, AudioFile]] = OrderedDict()
        self._lock = Lock()

    def get(self, key: bytes) -> AudioFile | None:
        with self._lock:
            now = monotonic()
            for expired in [k for k, (until, _) in self._entries.items() if until <= now]:
                del self._entries[expired]
            entry = self._entries.get(key)
            if entry is None:
                return None
            self._entries.move_to_end(key)
            return entry[1]

    def put(self, key: bytes, audio: AudioFile) -> None:
        if not audio[0] or len(audio[0]) > self.max_bytes:
            return
        with self._lock:
            self._entries[key] = (monotonic() + self.ttl, audio)
            self._entries.move_to_end(key)
            size = sum(len(value[0]) for _, value in self._entries.values())
            while size > self.max_bytes or len(self._entries) > self.max_entries:
                _, (_, removed) = self._entries.popitem(last=False)
                size -= len(removed[0])


read_aloud_cache = AudioReplayCache()
