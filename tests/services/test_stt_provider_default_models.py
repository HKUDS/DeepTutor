"""Speech-to-text Settings prefills must name models the provider still serves.

OpenAI shuts down whisper-1, gpt-4o-transcribe and gpt-4o-mini-transcribe
(including its dated snapshots) on 2027-02-26 and names gpt-transcribe for
recorded audio: https://developers.openai.com/api/docs/deprecations
"""

from deeptutor.services.config.provider_runtime import STT_PROVIDERS
from deeptutor.services.voice.options import voice_model_options, voice_options

RETIRED = {
    "whisper-1",
    "gpt-4o-transcribe",
    "gpt-4o-mini-transcribe",
    "gpt-4o-mini-transcribe-2025-03-20",
    "gpt-4o-mini-transcribe-2025-12-15",
    "gpt-4o-transcribe-diarize",
}


def test_openai_stt_prefill_is_a_served_model() -> None:
    assert STT_PROVIDERS["openai"].default_model == "gpt-transcribe"


def test_openai_stt_suggestions_skip_retired_models() -> None:
    ids = {model["id"] for model in voice_options("openai", "stt")["models"]}

    assert ids == {"gpt-transcribe"}
    assert not ids & RETIRED


def test_saved_retired_model_still_gets_language_choices() -> None:
    # A profile saved with an older model keeps working until the shutdown.
    options = voice_model_options("openai", "stt", "gpt-4o-mini-transcribe")

    assert options["id"] == ""
    assert (
        options["languages"] == voice_model_options("openai", "stt", "gpt-transcribe")["languages"]
    )
