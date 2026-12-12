"""Speech parameter hints, shared by settings and runtime defaults.

Voice IDs are never bundled here. They are discovered live by voice.discovery.
These model/parameter hints are not an exhaustive entitlement/model inventory.
Unknown models and private voices remain editable.
Sources checked 2026-09-17 are included in each provider's public metadata.
"""

from __future__ import annotations

from copy import deepcopy


def choices(values: list[str]) -> list[dict]:
    return [{"id": value, "label": value} for value in values]


def is_qwen_audio_tts(model: str) -> bool:
    """Qwen-Audio TTS uses SpeechSynthesizer, unlike Qwen3's multimodal API."""
    return model.startswith("qwen-audio-") and "-tts-" in model


ISO_LANGUAGES = choices("zh en ja ko de fr es pt it ru ar id tr hu".split())
VOLC_LANGUAGES = choices(
    "zh-CN en-US ja-JP id-ID es-MX pt-BR de-DE fr-FR ko-KR fil-PH ms-MY th-TH ar-SA it-IT bn-BD el-GR nl-NL ru-RU tr-TR vi-VN pl-PL ro-RO ne-NP uk-UA yue-CN".split()
)
OPENAI_FORMATS = ["mp3", "wav", "opus", "aac", "flac", "pcm"]
DEEPGRAM_AURA_VOICES = choices(
    [
        "aura-2-thalia-en",
        "aura-2-andromeda-en",
        "aura-2-helena-en",
        "aura-2-apollo-en",
        "aura-2-arcas-en",
        "aura-2-aries-en",
        "aura-2-celeste-es",
        "aura-2-nestor-es",
    ]
)


def preset(model: str, *, languages=None, formats=None, **kwargs) -> dict:
    return {
        "id": model,
        "label": model,
        "voices": [],
        "languages": languages or [],
        "formats": formats or [],
        **kwargs,
    }


def _tts_models(provider: str) -> tuple[list[dict], str]:
    if provider == "xiaomi_mimo":
        return [
            preset(
                "mimo-v2.5-tts",
                formats=["wav", "pcm16"],
                instructions=True,
            )
        ], "https://mimo.mi.com/docs/zh-CN/quick-start/usage-guide/audio/speech-synthesis-v2.5"
    if provider == "minimax":
        return [
            preset(
                model,
                languages=choices(["auto", "Chinese", "English"]),
                formats=["mp3", "wav", "flac", "pcm"],
                sample_rates=[8000, 16000, 22050, 24000, 32000, 44100],
                speed={"min": 0.5, "max": 2, "step": 0.05},
            )
            for model in [
                "speech-2.8-hd",
                "speech-2.8-turbo",
                "speech-2.6-hd",
                "speech-2.6-turbo",
                "speech-02-hd",
                "speech-02-turbo",
                "speech-01-hd",
                "speech-01-turbo",
            ]
        ], "https://platform.minimax.io/docs/api-reference/speech-t2a-http"
    openai = [
        preset(
            "gpt-4o-mini-tts",
            formats=OPENAI_FORMATS,
            speed={"min": 0.25, "max": 4, "step": 0.05},
            instructions=True,
        ),
        *[
            preset(
                m,
                formats=OPENAI_FORMATS,
                speed={"min": 0.25, "max": 4, "step": 0.05},
            )
            for m in ["tts-1", "tts-1-hd"]
        ],
    ]
    if provider in {"openai", "azure_openai"}:
        return openai, "https://developers.openai.com/api/docs/guides/text-to-speech"
    if provider == "openrouter":
        for model in openai:
            model["id"] = model["label"] = "openai/" + model["id"]
        # Additional gateway model IDs can still be entered manually.
        return openai + [
            preset(m, formats=["wav", "mp3", "pcm"])
            for m in [
                "google/gemini-2.5-flash-preview-tts",
                "google/gemini-2.5-pro-preview-tts",
                "google/gemini-3.1-flash-tts-preview",
            ]
        ], "https://openrouter.ai/docs/guides/overview/multimodal/audio"
    if provider == "volcengine_speech":
        return [
            preset(
                m,
                languages=choices(["zh-cn", "en", "ja", "id", "es-mx"]),
                formats=["mp3", "wav", "ogg_opus", "pcm"],
                sample_rates=[8000, 16000, 22050, 24000, 32000, 44100, 48000],
                speed={"min": 0.5, "max": 2, "step": 0.05},
                instructions=m == "seed-tts-2.0",
            )
            for m in ["seed-tts-2.0", "seed-tts-1.0", "seed-tts-1.0-concurr"]
        ], "https://www.volcengine.com/docs/6561/1257544"
    if provider == "dashscope":
        qwen_models = [
            preset(
                m,
                languages=choices(
                    "Auto Chinese English German Italian Portuguese Spanish Japanese Korean French Russian".split()
                ),
                formats=["wav"],
                instructions="instruct" in m,
                configuration_note="Qwen3 TTS outputs WAV audio. Match the API key region to the provider URL.",
            )
            for m in ["qwen3-tts-flash", "qwen3-tts-instruct-flash", "qwen3-tts-flash-2025-09-18"]
        ]
        audio_models = ["qwen-audio-3.0-tts-plus", "qwen-audio-3.0-tts-flash"]
        return qwen_models + [
            preset(
                m,
                languages=choices(["zh", "en"]),
                formats=["mp3", "wav", "opus", "pcm"],
                sample_rates=[8000, 12000, 16000, 24000, 48000],
                speed={"min": 0.5, "max": 2, "step": 0.05},
                instructions=True,
                configuration_note="Qwen-Audio TTS requires a Beijing API key. You can set a Beijing workspace URL in the provider connection; the speech endpoint is selected automatically.",
                docs_url="https://help.aliyun.com/zh/model-studio/qwen-audio-tts-voice-list",
            )
            for m in audio_models
        ], "https://help.aliyun.com/zh/model-studio/qwen-tts-voice-list"
    if provider == "deepseek":
        return [
            preset(
                "deepseek-tts",
                formats=["wav", "pcm"],
                voices=choices(["stella", "tide"]),
                max_input_chars=10000,
                configuration_note=(
                    "DeepSeek TTS has two fixed voices (stella, tide) and no speed "
                    "control; the language is detected from the text. Audio is "
                    "capped at 10,000 billed characters per request."
                ),
            )
        ], "https://api-docs.deepseek.com/zh-cn/guides/tts/"
    if provider == "deepgram":
        return [
            preset(
                model,
                formats=["mp3", "wav"],
                voices=DEEPGRAM_AURA_VOICES,
                configuration_note=(
                    "Each Aura voice is its own model id (aura-2-<name>-<language>); a voice "
                    "set here overrides the model. Long text is sent in 2,000-character pieces."
                ),
            )
            for model in ["aura-2-thalia-en", "aura-2-andromeda-en", "aura-2-apollo-en"]
        ], "https://developers.deepgram.com/docs/tts-models"
    if provider == "gemini":
        return [
            preset(
                model,
                formats=["wav", "pcm"],
                instructions=True,
                configuration_note=(
                    "Gemini TTS outputs PCM audio served as WAV. Voices are Google "
                    "prebuilt names such as Kore or Puck."
                ),
            )
            for model in [
                "gemini-3.8-flash-tts",
                "gemini-3.8-flash-lite-tts",
                "gemini-2.5-flash-preview-tts",
                "gemini-2.5-pro-preview-tts",
                "gemini-3.1-flash-tts-preview",
            ]
        ], "https://ai.google.dev/gemini-api/docs/speech-generation"
    if provider == "groq":
        return [
            preset(
                "canopylabs/orpheus-v1-english",
                max_input_chars=200,
                formats=["wav"],
                language_note="English; vocal directions go in the spoken text.",
            ),
            preset(
                "canopylabs/orpheus-arabic-saudi",
                max_input_chars=200,
                formats=["wav"],
                language_note="Saudi Arabic; enter a voice ID from the provider documentation.",
            ),
        ], "https://console.groq.com/docs/text-to-speech"
    if provider == "edge":
        return [
            preset(
                "edge-tts",
                formats=["mp3"],
                speed={"min": 0.5, "max": 2, "step": 0.05},
                configuration_note=(
                    "Free Microsoft Edge read-aloud voices; no API key. Not an official API, "
                    "so it may be rate limited. Voices look like zh-CN-XiaoxiaoNeural."
                ),
            )
        ], "https://github.com/rany2/edge-tts"
    if provider == "siliconflow":
        siliconflow_model = "FunAudioLLM/CosyVoice2-0.5B"
        return [
            preset(
                siliconflow_model,
                formats=["mp3", "wav", "opus", "pcm"],
                language_note="Language follows the text and selected voice. Custom speech: voice IDs are accepted.",
            )
        ], "https://docs.siliconflow.cn/cn/userguide/capabilities/text-to-speech"
    if provider == "mistral":
        return [
            preset(
                "voxtral-mini-tts-2603",
                languages=ISO_LANGUAGES,
                formats=["mp3", "wav", "pcm", "flac", "opus"],
                language_note="Language follows the text; a reference voice can be supplied as voice_id.",
            )
        ], "https://docs.mistral.ai/capabilities/audio/"
    if provider == "xai":
        return [
            preset(
                "grok-tts",
                languages=choices(
                    ["auto", "fr", "en", "de", "es", "it", "pt", "nl", "pl", "ru", "tr"]
                ),
                formats=["mp3", "wav", "pcm"],
                voices=choices(["eve", "ara", "leo", "rex", "sal"]),
                language_note="xAI auto-detects the language when set to auto.",
            )
        ], "https://docs.x.ai/developers/model-capabilities/audio/text-to-speech"
    return [], ""


def voice_options(provider: str, service: str) -> dict:
    if service == "tts":
        models, docs = _tts_models(provider)
        fallback = preset(
            "",
            formats=OPENAI_FORMATS,
            language_note="Language follows the text and selected voice.",
        )
        if provider == "minimax":
            fallback = {**deepcopy(models[0]), "id": "", "voices": []}
        elif provider == "volcengine_speech":
            fallback = {**deepcopy(models[0]), "id": "", "voices": [], "instructions": False}
        elif provider == "dashscope":
            fallback = {**deepcopy(models[0]), "id": "", "voices": [], "instructions": False}
            fallback.pop("configuration_note", None)
        elif provider == "deepseek":
            fallback = {**deepcopy(models[0]), "id": ""}
        elif provider == "groq":
            fallback = preset("", formats=["wav"])
        elif provider == "xiaomi_mimo":
            fallback = preset("", formats=["wav", "pcm16"], instructions=True)
        elif provider == "gemini":
            fallback = preset("", formats=["wav", "pcm"], instructions=True)
        elif provider == "edge":
            fallback = {**deepcopy(models[0]), "id": ""}
        elif provider == "xai":
            fallback = preset(
                "",
                formats=["mp3", "wav", "pcm"],
                voices=choices(["eve", "ara", "leo", "rex", "sal"]),
            )
        elif provider == "mistral":
            fallback = preset("", formats=["mp3", "wav", "pcm", "flac", "opus"])
        elif provider == "deepgram":
            fallback = {**deepcopy(models[0]), "id": ""}
    else:
        ids = {
            "openai": ["gpt-4o-mini-transcribe", "gpt-4o-transcribe", "whisper-1"],
            "azure_openai": ["whisper-1", "gpt-4o-mini-transcribe"],
            "openrouter": ["openai/whisper-large-v3"],
            "groq": ["whisper-large-v3-turbo", "whisper-large-v3"],
            "siliconflow": ["FunAudioLLM/SenseVoiceSmall"],
            "dashscope": ["paraformer-realtime-v2"],
            "volcengine_speech": ["bigmodel"],
            "mistral": ["voxtral-mini-latest", "voxtral-small-latest"],
            "xai": ["grok-voice-transcribe-2.0"],
            "deepgram": ["nova-3", "nova-2"],
        }.get(provider, [])
        languages = VOLC_LANGUAGES if provider == "volcengine_speech" else ISO_LANGUAGES
        if provider == "siliconflow":
            languages = choices(["zh", "en", "ja", "ko", "yue"])
        if provider == "dashscope":
            languages = choices(["zh", "en"])
        if provider == "deepgram":
            # "multi" is Nova-3's code-switching mode; Nova-2 covers more single languages.
            languages = choices("multi en es fr de hi ru pt ja it nl zh ko".split())
        models = [preset(m, languages=languages) for m in ids]
        fallback = preset("", languages=languages)
        docs = {
            "volcengine_speech": "https://www.volcengine.com/docs/6561/2608628",
            "deepgram": "https://developers.deepgram.com/docs/models-languages-overview",
        }.get(provider, "")
    return {"models": models, "fallback": fallback, "docs_url": docs}


def voice_model_options(provider: str, service: str, model: str) -> dict:
    options = voice_options(provider, service)
    # Longest match keeps tts-1-hd distinct from tts-1 and supports dated releases.
    return next(
        (
            item
            for item in sorted(options["models"], key=lambda x: -len(x["id"]))
            if model == item["id"] or model.startswith(item["id"] + "-")
        ),
        options["fallback"],
    )
