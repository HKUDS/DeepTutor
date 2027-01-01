"""Session-scoped recovery for interrupted listening transcription jobs."""

from dataclasses import dataclass, replace
import hashlib
import json

from pydantic import BaseModel, ConfigDict, ValidationError

from deeptutor.services.listening import store
from deeptutor.services.voice import STTConfig, TranscriptCue
from deeptutor.services.voice.adapters import get_stt_adapter


class _Checkpoint(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False, strict=True)

    fingerprint: str
    cues: list[TranscriptCue]


@dataclass(frozen=True)
class ResumableTranscriber:
    """Pin the provider for this run and store only chunk-relative timings."""

    session_id: str
    config: STTConfig

    async def __call__(
        self, audio: bytes, *, filename: str, content_type: str, language: str | None
    ) -> list[TranscriptCue]:
        # One atomic attachment per position. Re-cut media can reuse a result
        # only when the actual audio bytes and recognition settings still match.
        config = replace(self.config, language=language or self.config.language)
        key = hashlib.sha256(filename.encode()).hexdigest() + ".json"
        identity = (
            1,
            config.provider_name,
            config.adapter,
            config.base_url,
            config.api_version,
            config.resource_id,
            config.model,
            config.request_style,
            config.language,
            content_type,
        )
        digest = hashlib.sha256(json.dumps(identity).encode())
        digest.update(audio)
        fingerprint = digest.hexdigest()
        saved = await store.load_transcription_checkpoint(self.session_id, key)
        if saved:
            try:
                previous = _Checkpoint.model_validate_json(saved)
            except ValidationError:
                pass  # A damaged record invalidates only this chunk.
            else:
                if previous.fingerprint == fingerprint:
                    return previous.cues

        cues = await get_stt_adapter(config.adapter).transcribe_cues(
            audio, config, filename=filename, content_type=content_type
        )
        data = _Checkpoint(fingerprint=fingerprint, cues=cues).model_dump_json().encode()
        await store.save_transcription_checkpoint(self.session_id, key, data)
        return cues
