"""Work out what a listed model is for: chat, embedding, speech, image or video.

Three sources, strongest first:

1. ``metadata`` — the vendor's own listing says so.
2. ``catalog`` — the ID is one our provider tables document for a service.
3. ``name`` — the ID follows a naming habit shared across vendors.

A model none of them recognizes stays unclassified, for the user to place. One
its vendor lists for something DeepTutor has no service for, such as reranking,
is classified as nothing, so its name cannot turn it into a chat model.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from functools import lru_cache
import re
from typing import Any

# A use the vendor names plainly, and that no DeepTutor service has.
_NONE = ""

# What vendors call each kind in ``type``/``task_type``/``domain``-like fields,
# compared with case and punctuation removed.
_KIND_WORDS: dict[str, str] = {
    **dict.fromkeys(
        (
            "chat",
            "language",
            "llm",
            "vlm",
            "text",
            "code",
            "completion",
            "completionchat",
            "t2t",
            "textgeneration",
            "visualquestionanswering",
            "imagetexttotext",
        ),
        "llm",
    ),
    **dict.fromkeys(
        (
            "embedding",
            "embeddings",
            "embed",
            "textembedding",
            "imageembedding",
            "multimodalembedding",
            "featureextraction",
        ),
        "embedding",
    ),
    **dict.fromkeys(("tts", "speech", "texttospeech", "speechsynthesis", "audiospeech"), "tts"),
    **dict.fromkeys(
        (
            "stt",
            "asr",
            "transcription",
            "transcribe",
            "speechtotext",
            "speechrecognition",
            "automaticspeechrecognition",
            "audiotranscription",
        ),
        "stt",
    ),
    **dict.fromkeys(("image", "t2i", "texttoimage", "text2image", "imagegeneration"), "imagegen"),
    **dict.fromkeys(("video", "t2v", "texttovideo", "text2video", "videogeneration"), "videogen"),
    **dict.fromkeys(
        (
            "rerank",
            "reranker",
            "reranking",
            "moderation",
            "moderations",
            "classification",
            "classifier",
            "classify",
            "decision",
            "decisions",
            "ocr",
            "3d",
            "3dgeneration",
            "music",
            "sound",
            "audiogeneration",
            "imagetoimage",
            "image2image",
            "imagetovideo",
            "image2video",
            "forecast",
            "evaluation",
            "extraction",
            "realtime",
        ),
        _NONE,
    ),
}
# Aliyun's own codes. ``Reasoning`` and ``VU`` only describe a model that some
# other code already places.
_ALIYUN_CODES = {
    "TG": "llm",
    "ME": "embedding",
    "TR": "embedding",
    "TTS": "tts",
    "ASR": "stt",
    "IG": "imagegen",
    "VG": "videogen",
    "3D-generation": _NONE,
    "Realtime-Omni": _NONE,
    "Realtime-Chatting": _NONE,
    "Realtime-Audio-Translate": _NONE,
}
_ALIYUN_REALTIME = {"Realtime-Text-to-Speech": "tts", "Realtime-ASR": "stt"}
_ENDPOINTS = (
    ("embeddings", "embedding"),
    ("audio/speech", "tts"),
    ("audio/transcriptions", "stt"),
    ("images", "imagegen"),
    ("images/generations", "imagegen"),
    ("videos", "videogen"),
    ("rerank", _NONE),
    ("decisions", _NONE),
)
# Narrow first: ``text`` + ``embedding`` is not a chat model.
_KIND_FIELDS = (
    ("sub_type",),
    ("task_type",),
    ("type", "types", "model_type", "domain", "mode", "category", "api", "labels", "kind"),
)
_PUNCTUATION = re.compile(r"[^a-z0-9]")


@dataclass(frozen=True)
class Statement:
    """What one listing row says about its model."""

    # Services it names outright.
    kinds: frozenset[str] = frozenset()
    # Services its wording leaves open, likeliest first.
    possible: tuple[str, ...] = ()
    # Services it says the model does not have.
    denied: frozenset[str] = frozenset()
    # It names a use, and DeepTutor has no service for that use.
    unusable: bool = False


def _values(value: Any) -> list[str]:
    """Strings of a list, or of the comma-separated text some vendors send."""
    parts = value.split(",") if isinstance(value, str) else value
    if not isinstance(parts, list):
        return []
    return [part.strip() for part in parts if isinstance(part, str) and part.strip()]


def _words(values: Iterable[str]) -> set[str]:
    keys = (_PUNCTUATION.sub("", value.lower()) for value in values)
    return {_KIND_WORDS[key] for key in keys if key in _KIND_WORDS}


def _output_types(item: dict[str, Any]) -> set[str]:
    found: list[str] = []
    for holder in (
        item,
        item.get("architecture"),
        item.get("modalities"),
        item.get("capabilities"),
    ):
        if isinstance(holder, dict):
            found += _values(holder.get("output_modalities"))
    modalities = item.get("modalities")
    if isinstance(modalities, dict):
        # Gateways also group modalities as {"input": ..., "output": ...}.
        found += _values(modalities.get("output"))
    metadata = item.get("inference_metadata")
    if isinstance(metadata, dict):
        found += _values(metadata.get("response_modality"))
    return {value.lower() for value in found}


def _from_endpoints(endpoints: list[str]) -> set[str]:
    kinds = _words(endpoints) - {"llm"}
    for endpoint in endpoints:
        path = endpoint.strip("/").lower()
        kinds |= {kind for suffix, kind in _ENDPOINTS if path.endswith(suffix)}
    return kinds


def read_statement(item: dict[str, Any]) -> Statement:
    """Read the vendor's own words. A model name is never evidence here."""
    stated: set[str] = set()
    for fields in _KIND_FIELDS:
        if stated := set().union(*(_words(_values(item.get(name))) for name in fields)):
            break

    possible: list[str] = []
    denied: set[str] = set()
    flags = item.get("capabilities")
    if isinstance(flags, dict):
        for flag, kind in (
            ("completion_chat", "llm"),
            ("embedding", "embedding"),
            ("audio_speech", "tts"),
            ("audio_transcription", "stt"),
        ):
            if flags.get(flag) is True:
                stated.add(kind)
            elif flags.get(flag) is False:
                denied.add(kind)
    codes = set(_values(flags))
    stated |= {kind for code, kind in _ALIYUN_CODES.items() if code in codes}
    # The speech tools use the plain protocols, so the model's name decides.
    possible += [kind for code, kind in _ALIYUN_REALTIME.items() if code in codes]

    methods = set(
        _values(item.get("supportedGenerationMethods", item.get("supported_generation_methods")))
    )
    if methods & {"embedContent", "batchEmbedContents", "embedText", "embedding"}:
        stated.add("embedding")
    if methods & {"chat", "completion"}:
        stated.add("llm")
    if methods & {"generateContent", "generateMessage"}:
        # Gemini's image and speech models answer the same call.
        possible += ["llm", "imagegen", "tts"]
    elif "bidiGenerateContent" in methods:
        stated.add(_NONE)

    if not stated:
        stated = _from_endpoints(_values(item.get("endpoints")))
        if item.get("tool_call") is True and not stated and "llm" not in denied:
            # Chat routes on gateways can carry a generic type such as "model".
            stated.add("llm")
    if _NONE not in stated or stated - {_NONE}:
        outputs = _output_types(item)
        stated |= _words(outputs) - {"llm"}
        if "text" in outputs and not stated & {"embedding", "stt", "tts"}:
            if stated & {"imagegen", "videogen"}:
                stated.add("llm")
            # Transcription also answers in text.
            possible += ["llm", "stt"]
        elif "audio" in outputs:
            possible.append("tts")

    kinds = frozenset(stated - {_NONE})
    return Statement(
        kinds=kinds,
        possible=() if kinds else tuple(dict.fromkeys(possible)),
        denied=frozenset(denied - kinds),
        unusable=not kinds and _NONE in stated,
    )


def classify(model_id: str, item: dict[str, Any]) -> tuple[list[str], str] | None:
    """Services for a listed model and where that came from.

    An empty list means the vendor lists it for something else; ``None`` means
    nobody says.
    """
    said = read_statement(item)
    if said.kinds:
        return sorted(said.kinds), "metadata"
    if said.unusable:
        return [], "metadata"
    guess = infer_services(model_id)
    if guess and said.denied.issuperset(guess[0]):
        return [], "metadata"
    if not said.possible:
        return guess
    if guess and said.possible[0] not in guess[0] and set(guess[0]) <= set(said.possible):
        return guess
    if not guess and has_no_service(model_id):
        return None
    return [said.possible[0]], "metadata"


@lru_cache(maxsize=1)
def _documented() -> dict[str, frozenset[str]]:
    from deeptutor.services.config.provider_runtime import (
        EMBEDDING_PROVIDERS,
        IMAGEGEN_PROVIDERS,
        STT_PROVIDERS,
        TTS_PROVIDERS,
        VIDEOGEN_PROVIDERS,
    )

    found: dict[str, set[str]] = {}
    for service, table in (
        ("embedding", EMBEDDING_PROVIDERS),
        ("tts", TTS_PROVIDERS),
        ("stt", STT_PROVIDERS),
        ("imagegen", IMAGEGEN_PROVIDERS),
        ("videogen", VIDEOGEN_PROVIDERS),
    ):
        for spec in table.values():
            for model in (spec.default_model, *getattr(spec, "models", ())):
                if model:
                    found.setdefault(model.lower(), set()).add(service)
    return {model: frozenset(services) for model, services in found.items()}


def _pattern(*words: str) -> re.Pattern[str]:
    """Match whole parts of an ID, so ``tts`` is not found inside another word."""
    return re.compile(rf"(?:^|[^a-z0-9])(?:{'|'.join(words)})(?![a-z])")


# Models no DeepTutor service calls. Generation that starts from a picture is
# here too: the image and video tools send text.
_UNUSED = _pattern(
    r"re-?rank(?:er|ing)?",
    r"moderations?",
    r"(?:llama-?)?guard",
    r"safeguard",
    r"ocr",
    r"i2v",
    r"i2i",
    r"r2v",
    r"kf2v",
    r"s2v",
    r"image-to-(?:video|image)",
    r"reference-to-video",
    r"video-to-video",
    r"image-edit",
    r"voice-(?:clone|cloning|enrollment|design)",
    r"realtime",
    r"music",
    r"lyria",
    r"seededit",
    r"[a-z]*3d",
)
# Order matters: "gpt-4o-mini-tts" and "gemini-flash-image" are not chat models.
_NAMES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "embedding",
        _pattern(
            r"[a-z]*embed(?:ding)?s?",
            r"bge",
            r"gte",
            r"e5",
            r"m3e",
            r"bce",
            r"minilm",
            r"voyage",
            r"nomic-embed",
        ),
    ),
    (
        "stt",
        _pattern(
            r"whisper",
            r"[a-z]*transcri(?:be|ption)",
            r"asr",
            r"stt",
            r"paraformer",
            r"sensevoice(?:small)?",
            r"speech-to-text",
            r"scribe",
        ),
    ),
    (
        "tts",
        _pattern(
            r"tts",
            r"cosyvoice\d*",
            r"text-to-speech",
            r"orpheus",
            r"sambert",
            r"kokoro",
            r"fish-speech",
            r"speech-\d+(?:\.\d+)?(?:-(?:hd|turbo))?",
        ),
    ),
    (
        "videogen",
        _pattern(
            r"seedance",
            r"sora",
            r"veo",
            r"kling",
            r"hailuo",
            r"happy-?horse",
            r"happywan",
            r"wan[\d.]*-video",
            r"cogvideox?",
            r"hunyuan-?video",
            r"vidu[a-z0-9]*",
            r"t2v",
            r"text-to-video",
            r"imagine-video",
            r"ltx",
            r"mochi",
        ),
    ),
    (
        "imagegen",
        _pattern(
            r"seedream",
            r"nano-banana",
            r"wanx",
            r"dall-?e",
            r"imagen",
            r"cogview",
            r"kolors",
            r"flux",
            r"stable-diffusion",
            r"sdxl",
            r"sd\d",
            r"t2i",
            r"text-to-image",
            r"image",
            r"hidream",
            r"ideogram",
            r"recraft[a-z0-9]*",
            r"midjourney",
        ),
    ),
    (
        "llm",
        _pattern(
            r"gpt",
            r"chatgpt",
            r"o[1-9]",
            r"claude",
            r"gemini",
            r"gemma",
            r"[a-z]*llama",
            r"qwen",
            r"qwq",
            r"qvq",
            r"deepseek",
            r"glm",
            r"chatglm\d*",
            r"kimi",
            r"moonshot",
            r"doubao",
            r"dola",
            r"seed",
            r"ernie",
            r"hunyuan",
            r"minimax",
            r"abab\d*",
            r"[a-z]*stral",
            r"mixtral",
            r"grok",
            r"command",
            r"phi",
            r"yi",
            r"step",
            r"stepaudio-[\d.]+-chat",
            r"mimo",
            r"nemotron",
            r"internlm\d*",
            r"baichuan\d*",
            r"spark",
            r"sonar",
            r"granite",
            r"jamba",
            r"nova",
        ),
    ),
)


def _spelled(model_id: str) -> str:
    return model_id.strip().lower().replace("_", "-")


def has_no_service(model_id: str) -> bool:
    """Whether an ID's wording points at a use DeepTutor has no service for."""
    return bool(_UNUSED.search(_spelled(model_id)))


def kind_from_name(model_id: str) -> str | None:
    """The service an ID's wording points at, or ``None`` when it says nothing."""
    name = _spelled(model_id)
    if has_no_service(name):
        return None
    matched = next((service for service, words in _NAMES if words.search(name)), None)
    if matched == "imagegen":
        from deeptutor.services.llm.models_dev_catalog import lookup_catalog_model

        record = lookup_catalog_model(model_id)
        if (
            record is not None
            and "text" in record.outputs
            and "image" not in record.outputs
            and record.tool_call is True
        ):
            return "llm"
    return matched


def infer_services(model_id: str) -> tuple[list[str], str] | None:
    """Kinds for a model its vendor lists without saying what it is."""
    documented = _documented().get(model_id.strip().lower())
    if documented:
        return sorted(documented), "catalog"
    kind = kind_from_name(model_id)
    return ([kind], "name") if kind else None
