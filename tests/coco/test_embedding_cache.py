"""The embedding cache only sends unseen text to the embedding API."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from deeptutor.coco import embedding_cache


@pytest.fixture(autouse=True)
def cache_file(tmp_path: Path):
    embedding_cache.set_cache_path(tmp_path / "cache.sqlite3")
    yield tmp_path / "cache.sqlite3"
    embedding_cache.set_cache_path(None)


class FakeApi:
    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    async def __call__(self, texts: list[str]) -> list[list[float]]:
        self.calls.append(list(texts))
        return [[float(len(t)), 0.5, -1.25] for t in texts]


def embed(fingerprint, texts, api):
    return asyncio.run(embedding_cache.embed_with_cache(fingerprint, texts, api))


def test_second_run_reuses_vectors_and_only_embeds_new_text():
    api = FakeApi()
    first = embed(("vllm", "m", 3), ["甲", "乙乙"], api)
    second = embed(("vllm", "m", 3), ["乙乙", "丙丙丙", "甲"], api)
    assert api.calls == [["甲", "乙乙"], ["丙丙丙"]]
    assert second == [first[1], [3.0, 0.5, -1.25], first[0]]


def test_vectors_round_trip_exactly():
    api = FakeApi()
    embed("fp", ["x"], api)
    assert embedding_cache.lookup(embedding_cache.model_key("fp"), ["x"]) == [[1.0, 0.5, -1.25]]


def test_another_model_does_not_share_vectors():
    api = FakeApi()
    embed(("vllm", "a", 3), ["同一段"], api)
    embed(("vllm", "b", 3), ["同一段"], api)
    assert len(api.calls) == 2


def test_no_fingerprint_bypasses_the_cache():
    api = FakeApi()
    embed(None, ["x"], api)
    embed(None, ["x"], api)
    assert len(api.calls) == 2


def test_a_broken_cache_still_embeds(cache_file: Path):
    cache_file.mkdir()  # a directory where the database should be
    api = FakeApi()
    assert embed("fp", ["x", "y"], api) == [[1.0, 0.5, -1.25], [1.0, 0.5, -1.25]]
    assert api.calls == [["x", "y"]]
