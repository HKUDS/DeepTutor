"""Exercise the Telnyx embedding catalog-to-HTTP path without provider calls.

https://developers.telnyx.com/api-reference/openai-embeddings/create-embeddings
"""

from __future__ import annotations

import json

import httpx
import pytest

from deeptutor.services.config.provider_runtime import EMBEDDING_PROVIDERS
from deeptutor.services.embedding.client import EmbeddingClient
from deeptutor.services.embedding.config import get_embedding_config


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "model_options,dimension,expected_extra",
    [
        ({}, 4096, {"dimensions": 4096}),
        ({"send_dimensions": False}, 4096, {}),
        ({"dimension": 1024}, 1024, {"dimensions": 1024}),
    ],
)
async def test_telnyx_embedding_posts_the_batch_and_reads_vectors(
    monkeypatch, model_options, dimension, expected_extra
):
    spec = EMBEDDING_PROVIDERS["telnyx"]
    model = {"id": "m", "model": spec.default_model, "dimension": spec.default_dim}
    # A blank base URL: the registry default must supply the endpoint.
    profile = {
        "id": "p",
        "binding": "telnyx",
        "base_url": "",
        "api_key": "test-telnyx-key",
        "models": [model | model_options],
    }
    catalog = {
        "version": 1,
        "services": {
            "embedding": {"active_profile_id": "p", "active_model_id": "m", "profiles": [profile]}
        },
    }
    requests = []

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        # Out of order on purpose: vectors are matched to inputs by index.
        data = [
            {"object": "embedding", "index": 1, "embedding": [0.2] * dimension},
            {"object": "embedding", "index": 0, "embedding": [0.1] * dimension},
        ]
        return httpx.Response(
            200, json={"object": "list", "model": spec.default_model, "data": data}
        )

    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kwargs: real_client(transport=httpx.MockTransport(respond), **kwargs),
    )

    result = await EmbeddingClient(get_embedding_config(catalog=catalog)).embed(["first", "second"])

    assert result == [[0.1] * dimension, [0.2] * dimension]
    [request] = requests
    assert request.method == "POST"
    assert str(request.url) == "https://api.telnyx.com/v2/ai/openai/embeddings"
    assert request.headers["Authorization"] == "Bearer test-telnyx-key"
    assert json.loads(request.content) == {
        "model": "Qwen/Qwen3-Embedding-8B",
        "input": ["first", "second"],
        **expected_extra,
    }
