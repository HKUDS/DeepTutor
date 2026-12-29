"""Vendor rules for embedding requests: how much fits, which size, which address."""

from __future__ import annotations

import json
import sys
import types
from typing import Any

import httpx
import pytest

from deeptutor.services.config.embedding_endpoint import (
    dashscope_embedding_endpoint,
    normalize_embedding_endpoint_for_display,
)
from deeptutor.services.config.provider_runtime import EMBEDDING_PROVIDERS
from deeptutor.services.embedding.adapters.base import EmbeddingRequest
from deeptutor.services.embedding.adapters.cohere import CohereEmbeddingAdapter
from deeptutor.services.embedding.adapters.dashscope_native import (
    DashScopeMultiModalEmbeddingAdapter,
)
from deeptutor.services.embedding.adapters.jina import JinaEmbeddingAdapter
from deeptutor.services.embedding.adapters.openai_compatible import (
    OpenAICompatibleEmbeddingAdapter,
)
from deeptutor.services.embedding.limits import RequestLimits, request_limits, split_batches


@pytest.mark.parametrize(
    ("binding", "model", "items"),
    [
        ("aliyun", "text-embedding-v4", 10),
        ("aliyun", "qwen3-vl-embedding", 20),
        ("aliyun", "qwen2.5-vl-embedding", 1),
        ("cohere", "embed-v4.0", 96),
        ("zhipu", "embedding-3", 64),
        ("qianfan", "qwen3-embedding-8b", 16),
        ("qianfan", "tao-8k", 1),
        ("tencent_tokenhub", "kinfra-text-embedding-4b", 128),
        ("someone-else", "whatever", 256),
    ],
)
def test_items_per_request(binding: str, model: str, items: int) -> None:
    assert request_limits(binding, model).items == items


def test_batches_cover_every_item_in_order() -> None:
    assert split_batches(["a"] * 25, RequestLimits(10), 100) == [(0, 10), (10, 20), (20, 25)]
    assert split_batches(["a"] * 5, RequestLimits(10), 2) == [(0, 2), (2, 4), (4, 5)]
    assert split_batches([], RequestLimits(10), 2) == []


def test_batches_stop_at_the_token_total() -> None:
    limits = RequestLimits(100, tokens=10)
    assert split_batches(["a" * 15, "a" * 15, "a" * 15], limits, 100) == [(0, 2), (2, 3)]
    # A single oversized text is still sent: the vendor's own message explains it.
    assert split_batches(["a" * 90, "b"], limits, 100) == [(0, 1), (1, 2)]


def test_batches_stop_at_the_picture_and_clip_count() -> None:
    limits = RequestLimits(20, images=1, videos=1)
    contents = [{"text": "t"}, {"image": "1"}, {"video": "v"}, {"image": "2"}, {"text": "u"}]
    assert split_batches(contents, limits, 20) == [(0, 3), (3, 5)]


def _record(monkeypatch: pytest.MonkeyPatch, answer: dict[str, Any]) -> dict[str, Any]:
    seen: dict[str, Any] = {}

    async def fake_post(self: httpx.AsyncClient, url: str, **kwargs: Any) -> httpx.Response:
        seen.update(url=url, json=json.loads(json.dumps(kwargs.get("json"))))
        return httpx.Response(200, json=answer, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    return seen


@pytest.mark.parametrize(
    ("binding", "model", "field"),
    [
        ("mistral", "codestral-embed", "output_dimension"),
        ("zhipu", "embedding-3", "dimensions"),
        ("qianfan", "qwen3-embedding-8b", None),
        ("tencent_tokenhub", "kinfra-text-embedding-4b", None),
        ("siliconflow", "Qwen/Qwen3-Embedding-8B", "dimensions"),
    ],
)
@pytest.mark.asyncio
async def test_size_field_follows_the_vendor(
    monkeypatch: pytest.MonkeyPatch, binding: str, model: str, field: str | None
) -> None:
    seen = _record(monkeypatch, {"data": [{"index": 0, "embedding": [0.1]}]})
    adapter = OpenAICompatibleEmbeddingAdapter(
        {
            "api_key": "test",
            "base_url": "https://fixture.invalid/v1/embeddings",
            "model": model,
            "binding": binding,
            "dimensions": 1024,
            # Mistral only takes a size when asked to.
            "send_dimensions": True if binding == "mistral" else None,
        }
    )
    await adapter.embed(EmbeddingRequest(texts=["a"], model=model))
    sent = {key: seen["json"].get(key) for key in ("dimensions", "output_dimension")}
    assert sent == {
        key: (1024 if key == field else None) for key in ("dimensions", "output_dimension")
    }


@pytest.mark.asyncio
async def test_azure_version_is_added_once(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = _record(monkeypatch, {"data": [{"index": 0, "embedding": [0.1]}]})
    url = "https://x.openai.azure.com/openai/deployments/d/embeddings?api-version=2024-10-21"
    adapter = OpenAICompatibleEmbeddingAdapter(
        {"api_key": "test", "base_url": url, "model": "d", "api_version": "2024-10-21"}
    )
    await adapter.embed(EmbeddingRequest(texts=["a"], model="d"))
    assert seen["url"] == url


@pytest.mark.parametrize(
    ("version", "expected"), [("v2", "texts embedding_types"), ("v1", "texts")]
)
@pytest.mark.asyncio
async def test_cohere_v3_models_speak_the_version_in_the_address(
    monkeypatch: pytest.MonkeyPatch, version: str, expected: str
) -> None:
    vectors = [[0.1, 0.2]]
    seen = _record(monkeypatch, {"embeddings": {"float": vectors} if version == "v2" else vectors})
    adapter = CohereEmbeddingAdapter(
        {
            "api_key": "test",
            "base_url": f"https://api.cohere.com/{version}/embed",
            "model": "embed-multilingual-v3.0",
        }
    )
    result = await adapter.embed(EmbeddingRequest(texts=["a"], model="embed-multilingual-v3.0"))
    assert result.embeddings == vectors
    assert set(expected.split()) <= set(seen["json"])
    assert ("embedding_types" in seen["json"]) is (version == "v2")


@pytest.mark.parametrize(
    ("model", "role", "task"),
    [
        ("jina-embeddings-v3", "search_query", "retrieval.query"),
        ("jina-embeddings-v5.1-omni-small", "search_query", "retrieval"),
        ("jina-embeddings-v5-text-nano", "clustering", "clustering"),
    ],
)
@pytest.mark.asyncio
async def test_jina_task_names_follow_the_generation(
    monkeypatch: pytest.MonkeyPatch, model: str, role: str, task: str
) -> None:
    seen = _record(monkeypatch, {"data": [{"index": 0, "embedding": [0.1]}]})
    adapter = JinaEmbeddingAdapter(
        {"api_key": "test", "base_url": "https://api.jina.ai/v1/embeddings", "model": model}
    )
    await adapter.embed(EmbeddingRequest(texts=["a"], model=model, input_type=role))
    assert seen["json"]["task"] == task


def _dashscope(monkeypatch: pytest.MonkeyPatch, rows: list[dict[str, Any]]) -> dict[str, Any]:
    seen: dict[str, Any] = {}

    def call(**kwargs: Any) -> Any:
        seen.update(kwargs)
        return types.SimpleNamespace(
            status_code=200, output={"embeddings": rows}, usage={}, code="", message=""
        )

    surface = types.SimpleNamespace(call=call)
    module = types.SimpleNamespace(TextEmbedding=surface, MultiModalEmbedding=surface)
    monkeypatch.setitem(sys.modules, "dashscope", module)
    return seen


@pytest.mark.parametrize(
    ("model", "sent"),
    [("text-embedding-v4", 1024), ("text-embedding-v2", None), ("multimodal-embedding-v1", None)],
)
@pytest.mark.asyncio
async def test_dashscope_sends_a_size_only_where_one_can_be_chosen(
    monkeypatch: pytest.MonkeyPatch, model: str, sent: int | None
) -> None:
    seen = _dashscope(monkeypatch, [{"index": 0, "embedding": [0.1]}])
    adapter = DashScopeMultiModalEmbeddingAdapter(
        {"api_key": "test", "base_url": "", "model": model, "dimensions": 1024}
    )
    await adapter.embed(EmbeddingRequest(texts=["a"], model=model))
    assert seen.get("dimension") == sent


@pytest.mark.asyncio
async def test_dashscope_keeps_the_host_and_restores_the_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rows = [{"text_index": 1, "embedding": [2.0]}, {"text_index": 0, "embedding": [1.0]}]
    seen = _dashscope(monkeypatch, rows)
    adapter = DashScopeMultiModalEmbeddingAdapter(
        {
            "api_key": "test",
            "base_url": "https://dashscope-intl.aliyuncs.com/compatible-mode/v1",
            "model": "text-embedding-v4",
        }
    )
    result = await adapter.embed(EmbeddingRequest(texts=["a", "b"], model="text-embedding-v4"))
    assert result.embeddings == [[1.0], [2.0]]
    assert seen["base_address"] == "https://dashscope-intl.aliyuncs.com/api/v1"


def test_dashscope_address_never_follows_a_foreign_host() -> None:
    path = "/api/v1/services/embeddings/text-embedding/text-embedding"
    for saved in (None, "https://aliyuncs.com.evil.test/api/v1", "http://x.aliyuncs.com/api/v1"):
        assert (
            dashscope_embedding_endpoint("text-embedding-v4", saved)
            == f"https://dashscope.aliyuncs.com{path}"
        )


@pytest.mark.parametrize(
    ("binding", "root"),
    [
        ("zhipu", "https://open.bigmodel.cn/api/paas/v4"),
        ("qianfan", "https://qianfan.baidubce.com/v2"),
        ("tencent_tokenhub", "https://tokenhub.tencentmaas.com/v1"),
    ],
)
def test_new_vendors_complete_the_address(binding: str, root: str) -> None:
    endpoint = EMBEDDING_PROVIDERS[binding].default_api_base
    assert endpoint == f"{root}/embeddings"
    assert normalize_embedding_endpoint_for_display(binding, root) == endpoint
