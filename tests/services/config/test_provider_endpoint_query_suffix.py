"""Regression tests for provider_endpoint with query strings and fragments."""

from __future__ import annotations

import pytest

from deeptutor.services.config.provider_links import provider_endpoint

QUERY = "?api-version=2024-02-01"
CHAT_URL = "https://gateway.example.com/v1/chat/completions"


@pytest.mark.parametrize(
    "service,expected",
    [
        ("embedding", "https://gateway.example.com/v1/embeddings" + QUERY),
        ("tts", "https://gateway.example.com/v1" + QUERY),
        ("stt", "https://gateway.example.com/v1" + QUERY),
        ("imagegen", "https://gateway.example.com/v1" + QUERY),
        ("videogen", "https://gateway.example.com/v1" + QUERY),
    ],
)
def test_chat_suffix_is_stripped_from_path_before_query(service: str, expected: str) -> None:
    assert provider_endpoint(CHAT_URL + QUERY, "llm", service, "custom") == expected


@pytest.mark.parametrize(
    "url,source_service,service,binding,expected",
    [
        (
            CHAT_URL + "/" + QUERY,
            "llm",
            "embedding",
            "custom",
            "https://gateway.example.com/v1/embeddings" + QUERY,
        ),
        (
            CHAT_URL + "/" + QUERY,
            "llm",
            "tts",
            "custom",
            "https://gateway.example.com/v1" + QUERY,
        ),
        (
            CHAT_URL + "#deploy",
            "llm",
            "embedding",
            "custom",
            "https://gateway.example.com/v1/embeddings#deploy",
        ),
        (
            CHAT_URL + "#deploy",
            "llm",
            "tts",
            "custom",
            "https://gateway.example.com/v1#deploy",
        ),
        (
            CHAT_URL + QUERY + "#deploy",
            "llm",
            "embedding",
            "custom",
            "https://gateway.example.com/v1/embeddings" + QUERY + "#deploy",
        ),
        (
            CHAT_URL + QUERY + "#deploy",
            "llm",
            "tts",
            "custom",
            "https://gateway.example.com/v1" + QUERY + "#deploy",
        ),
        (
            "https://gateway.example.com/v1/embeddings" + QUERY,
            "llm",
            "tts",
            "custom",
            "https://gateway.example.com/v1" + QUERY,
        ),
        (
            "https://speech.example/api/v3/tts/unidirectional/sse?region=test",
            "tts",
            "stt",
            "custom",
            "https://speech.example/api/v3?region=test",
        ),
        (
            CHAT_URL + QUERY,
            "llm",
            "embedding",
            "ollama",
            "https://gateway.example.com/api/embed" + QUERY,
        ),
        (
            CHAT_URL + QUERY,
            "llm",
            "embedding",
            "cohere",
            "https://gateway.example.com/v2/embed" + QUERY,
        ),
    ],
)
def test_query_and_fragment_are_preserved_across_endpoint_shapes(
    url: str, source_service: str, service: str, binding: str, expected: str
) -> None:
    assert provider_endpoint(url, source_service, service, binding) == expected


@pytest.mark.parametrize(
    "service,expected",
    [
        ("embedding", "https://gateway.example.com/v1/embeddings"),
        ("tts", "https://gateway.example.com/v1"),
    ],
)
def test_no_query_behavior_is_unchanged(service: str, expected: str) -> None:
    assert provider_endpoint(CHAT_URL, "llm", service, "custom") == expected
    assert provider_endpoint(CHAT_URL + "/", "llm", service, "custom") == expected


def test_same_service_url_is_preserved_verbatim() -> None:
    assert provider_endpoint(CHAT_URL + QUERY, "llm", "llm", "custom") == CHAT_URL + QUERY


@pytest.mark.asyncio
@pytest.mark.parametrize("suffix", [QUERY, "#deploy", QUERY + "#deploy"])
async def test_query_suffix_end_to_end_adapter_post_urls(
    monkeypatch: pytest.MonkeyPatch, suffix: str
) -> None:
    from deeptutor.services.config.model_catalog import _default_catalog
    from deeptutor.services.config.provider_runtime import (
        resolve_embedding_runtime_config,
        resolve_imagegen_runtime_config,
        resolve_tts_runtime_config,
    )
    from deeptutor.services.embedding.client import EmbeddingClient
    from deeptutor.services.embedding.config import EmbeddingConfig
    from deeptutor.services.generation_http import join_api_path
    from deeptutor.services.voice import synthesize_speech

    catalog = _default_catalog()
    catalog["services"]["llm"]["profiles"] = [
        {
            "id": "prof-llm-src",
            "name": "Gateway LLM",
            "binding": "custom",
            "base_url": CHAT_URL + suffix,
            "api_key": "sk-test",
            "models": [{"id": "m-chat", "model": "gpt-4o"}],
        }
    ]
    for service, profile_id, model_id, model in (
        ("embedding", "p-emb", "m-emb", "text-embedding-3-small"),
        ("tts", "p-tts", "m-tts", "tts-1"),
        ("imagegen", "p-img", "m-img", "gpt-image-1"),
    ):
        entry = catalog["services"][service]
        entry["profiles"] = [
            {
                "id": profile_id,
                "provider_ref": {
                    "service": "llm",
                    "profile_id": "prof-llm-src",
                    "binding": "custom",
                },
                "models": [{"id": model_id, "model": model, "voice": "alloy"}],
            }
        ]
        entry["active_profile_id"] = profile_id
        entry["active_model_id"] = model_id

    emb_cfg = resolve_embedding_runtime_config(catalog=catalog)
    tts_cfg = resolve_tts_runtime_config(catalog=catalog)
    img_cfg = resolve_imagegen_runtime_config(catalog=catalog)
    assert emb_cfg.effective_url == "https://gateway.example.com/v1/embeddings" + suffix
    assert tts_cfg.base_url == "https://gateway.example.com/v1" + suffix
    assert (
        join_api_path(img_cfg.base_url, "/images/generations")
        == "https://gateway.example.com/v1/images/generations" + suffix
    )

    # The embedding adapter validates the visible endpoint on construction.
    client = EmbeddingClient(
        EmbeddingConfig(
            model=emb_cfg.model,
            api_key=emb_cfg.api_key,
            base_url=emb_cfg.base_url,
            effective_url=emb_cfg.effective_url,
            binding=emb_cfg.binding,
        )
    )

    captured: list[str] = []

    class FakeResp:
        status_code = 200
        text = '{"data": [{"embedding": [0.1, 0.2]}]}'
        content = b"RIFF\x24\x00\x00\x00WAVEfmt fake-audio"
        headers = {"content-type": "audio/mpeg"}

        def json(self) -> dict:
            return {"data": [{"embedding": [0.1, 0.2]}]}

    class FakeClient:
        def __init__(self, *args: object, **kwargs: object) -> None:
            pass

        async def __aenter__(self) -> FakeClient:
            return self

        async def __aexit__(self, *args: object) -> None:
            pass

        async def post(self, url: str, **kwargs: object) -> FakeResp:
            captured.append(str(url))
            return FakeResp()

    monkeypatch.setattr("httpx.AsyncClient", FakeClient)
    await client.embed(["hello"])
    await synthesize_speech("hello", catalog=catalog)

    assert captured == [
        "https://gateway.example.com/v1/embeddings" + suffix,
        "https://gateway.example.com/v1/audio/speech" + suffix,
    ]
