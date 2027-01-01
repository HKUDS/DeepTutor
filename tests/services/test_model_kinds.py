"""Model IDs and listing rows shaped like the vendors' real ones."""

import pytest

from deeptutor.services.settings.model_kinds import (
    classify,
    infer_services,
    kind_from_name,
    read_statement,
)


@pytest.mark.parametrize(
    "row,expected",
    [
        ({"type": "chat"}, {"llm"}),
        ({"type": "model", "tool_call": True}, {"llm"}),
        ({"type": "embedding", "tool_call": False}, {"embedding"}),
        ({"type": "image"}, {"imagegen"}),
        ({"type": "text", "sub_type": "embedding"}, {"embedding"}),
        ({"mode": "audio_transcription"}, {"stt"}),
        ({"mode": "audio_speech"}, {"tts"}),
        ({"domain": "VideoGeneration", "task_type": ["TextToVideo"]}, {"videogen"}),
        ({"domain": "VLM", "task_type": ["VisualQuestionAnswering"]}, {"llm"}),
        (
            {"domain": "Embedding", "modalities": {"output_modalities": ["embedding"]}},
            {"embedding"},
        ),
        ({"capabilities": {"completion_chat": True, "vision": True}}, {"llm"}),
        ({"capabilities": {"completion_chat": False, "audio_transcription": True}}, {"stt"}),
        ({"capabilities": {"embedding": True}}, {"embedding"}),
        ({"capabilities": {"audio_speech": True}}, {"tts"}),
        # Qianfan spells its kinds with digits, AiHubMix joins several with commas.
        ({"type": "text2image"}, {"imagegen"}),
        ({"type": "text2video"}, {"videogen"}),
        ({"types": "llm,image_generation"}, {"llm", "imagegen"}),
        ({"category": "video"}, {"videogen"}),
        ({"api": "speech"}, {"tts"}),
        ({"labels": ["embeddings"]}, {"embedding"}),
        ({"endpoints": ["/api/v1/audio/speech"]}, {"tts"}),
        ({"endpoints": ["embed", "classify"]}, {"embedding"}),
        ({"architecture": {"output_modalities": ["speech"]}}, {"tts"}),
        ({"architecture": {"output_modalities": ["transcription"]}}, {"stt"}),
        ({"output_modalities": "text,image"}, {"llm", "imagegen"}),
        ({"kind": "text"}, {"llm"}),
        ({"kind": "image"}, {"imagegen"}),
        ({"kind": "video"}, {"videogen"}),
        ({"capabilities": ["Reasoning", "VU", "TG"]}, {"llm"}),
        ({"capabilities": ["TR"]}, {"embedding"}),
        ({"supportedGenerationMethods": ["embedContent"]}, {"embedding"}),
        # Too vague to place, or malformed.
        ({"type": "audio"}, set()),
        ({"capabilities": ["Reasoning"]}, set()),
        ({"type": {}, "task_type": [None, 3], "capabilities": None}, set()),
    ],
)
def test_stated_kinds(row, expected):
    said = read_statement(row)
    assert said.kinds == expected
    assert not said.unusable


@pytest.mark.parametrize(
    "row",
    [
        {"type": "rerank"},
        {"type": "image2image", "architecture": {"output_modalities": ["image"]}},
        {"domain": "3DGeneration", "modalities": {"output_modalities": ["3D"]}},
        {"task_type": ["ImageToVideo"], "domain": "VideoGeneration"},
        {"output_modalities": ["decisions"]},
        {"endpoints": ["/api/v1/rerank"]},
        {"capabilities": ["Realtime-Audio-Translate"]},
        {"mode": "realtime", "tool_call": True},
        {"supportedGenerationMethods": ["bidiGenerateContent"], "tool_call": True},
        {"capabilities": {"completion_chat": False, "embedding": False}},
    ],
)
def test_a_use_we_do_not_have_is_not_guessed_from_the_name(row):
    assert classify("qwen3-max", row) == ([], "metadata")


@pytest.mark.parametrize(
    "model_id,row,expected",
    [
        # Gemini answers chat, speech and image requests through one method.
        ("gemini-3.8-flash", {"supportedGenerationMethods": ["generateContent"]}, "llm"),
        ("gemini-3.8-flash-tts", {"supportedGenerationMethods": ["generateContent"]}, "tts"),
        ("gemini-nano-banana-3", {"supportedGenerationMethods": ["generateContent"]}, "imagegen"),
        # Transcription answers in text too.
        ("whisper-1", {"output_modalities": ["text"]}, "stt"),
        ("whisper-1", {"modalities": {"input": ["audio"], "output": ["text"]}}, "stt"),
        ("tenant-model", {"output_modalities": ["text"]}, "llm"),
        ("auto/dfmodel", {"modalities": {"input": ["text"], "output": ["text"]}}, "llm"),
        # A chat model that can also talk is not a speech endpoint.
        ("gpt-audio", {"output_modalities": ["text", "audio"]}, "llm"),
        # The embedding model of a vendor that denies chat keeps its name's meaning.
        ("mistral-embed", {"capabilities": {"completion_chat": False}}, "embedding"),
    ],
)
def test_vague_metadata_and_names_settle_it_together(model_id, row, expected):
    assert classify(model_id, row)[0] == [expected]


def test_text_output_does_not_make_an_ocr_model_a_chat_model():
    assert classify("deepseek-ocr", {"output_modalities": ["text"]}) is None
    assert (
        classify("deepseek-ocr", {"modalities": {"input": ["image"], "output": ["text"]}}) is None
    )


def test_tool_calling_routing_groups_beat_misleading_ids():
    assert classify("auto/dfmodel", {"type": "model", "tool_call": True}) == (
        ["llm"],
        "metadata",
    )
    assert classify(
        "group/embed-helper",
        {"type": "model", "tool_call": True, "modalities": {"output": ["text"]}},
    ) == (["llm"], "metadata")


@pytest.mark.parametrize(
    "model_id,expected",
    [
        ("deepseek-chat", "llm"),
        ("Qwen/Qwen3-235B-A22B-Instruct", "llm"),
        ("gpt-4o-mini", "llm"),
        ("o3-mini", "llm"),
        ("codestral-latest", "llm"),
        ("text-embedding-v4", "embedding"),
        ("Qwen/Qwen3-Embedding-8B", "embedding"),
        ("BAAI/bge-m3", "embedding"),
        ("mistral-embed", "embedding"),
        ("doubao-embedding-vision-250615", "embedding"),
        ("gpt-4o-mini-tts", "tts"),
        ("qwen3-tts-flash", "tts"),
        ("FunAudioLLM/CosyVoice2-0.5B", "tts"),
        ("speech-2.8-hd", "tts"),
        ("gpt-4o-transcribe", "stt"),
        ("whisper-large-v3-turbo", "stt"),
        ("FunAudioLLM/SenseVoiceSmall", "stt"),
        ("qwen3-asr-flash", "stt"),
        ("doubao-seedream-4-0-250828", "imagegen"),
        ("gemini-2.5-flash-image", "imagegen"),
        ("gpt-image-1", "imagegen"),
        ("black-forest-labs/FLUX.1-schnell", "imagegen"),
        ("doubao-seedance-1-0-pro-250528", "videogen"),
        ("happyhorse-1.1-t2v", "videogen"),
        ("sora-2", "videogen"),
        ("happywan", "videogen"),
        ("wan3.0-video-prime", "videogen"),
        ("wanx2.1-t2v-turbo", "videogen"),
        ("wanx-v1", "imagegen"),
        ("gemini-nano-banana-2.1", "imagegen"),
        ("dola-seed-2-1-turbo-260915", "llm"),
        ("stepaudio-3-chat", "llm"),
        ("veo-3.1-generate-preview", "videogen"),
        # No DeepTutor service calls these.
        ("BAAI/bge-reranker-v2-m3", None),
        ("omni-moderation-latest", None),
        ("wan2.6-i2v", None),
        ("gpt-4o-realtime-preview", None),
        ("deepseek-ocr", None),
        ("doubao-seed3d-1-0-250928", None),
        ("music-2.0", None),
        ("my-finetune-0412", None),
    ],
)
def test_kind_from_name(model_id, expected):
    assert kind_from_name(model_id) == expected


def test_documented_ids_beat_their_wording():
    from deeptutor.services.config.provider_runtime import IMAGEGEN_PROVIDERS

    documented = next(spec.default_model for spec in IMAGEGEN_PROVIDERS.values())
    services, source = infer_services(documented.upper())
    assert "imagegen" in services
    assert source == "catalog"


def test_unknown_ids_stay_unplaced():
    assert infer_services("my-finetune-0412") is None
