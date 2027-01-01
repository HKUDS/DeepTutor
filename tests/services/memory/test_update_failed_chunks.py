"""Regression: failed update chunks must not be marked as seen."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from deeptutor.services.memory import paths as paths_mod
from deeptutor.services.memory.consolidator.meta import load_l2_meta, load_l3_meta
from deeptutor.services.memory.consolidator.modes import update as update_mod
from deeptutor.services.memory.document import Document, Entry, serialize
from deeptutor.services.memory.settings import (
    ChunkingSettings,
    DedupSettings,
    MemorySettings,
    UpdateSettings,
)
from deeptutor.services.memory.snapshot.entity import Entity


@pytest.fixture()
def memory_dir(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(paths_mod, "memory_root", lambda: tmp_path)
    for sub in ("L2", "L3", "trace"):
        (tmp_path / sub).mkdir(parents=True, exist_ok=True)
    return tmp_path


def _settings(budget: int) -> MemorySettings:
    return MemorySettings(
        update=UpdateSettings(l2_budget=budget, l3_budget=budget),
        chunking=ChunkingSettings(min_chunk_chars=200, max_chunk_chars=400, overlap_ratio=0.0),
        dedup=DedupSettings(auto_after_update=False),
    )


def _entity(eid: str) -> Entity:
    return Entity(
        id=eid,
        label=f"entry {eid}",
        ts="2026-05-19T00:00:00Z",
        content="user prefers spaced repetition with the FSRS scheduler.",
        metadata={},
        fingerprint=f"fp-{eid}",
    )


@pytest.mark.asyncio
async def test_l2_failed_llm_call_does_not_advance_meta_and_raises(memory_dir, monkeypatch):
    entities = [_entity("01AAA"), _entity("01BBB")]
    monkeypatch.setattr(update_mod.snap, "read_snapshot", lambda surface: entities)
    monkeypatch.setattr(update_mod, "load_memory_settings", lambda: _settings(budget=2))

    async def failing_llm(**kwargs):
        return ""  # call_llm returns "" when both stream and fallback fail

    with patch.object(update_mod, "call_llm", side_effect=failing_llm):
        with pytest.raises(RuntimeError, match="chunk"):
            await update_mod.run_update("L2", "chat", language="en")

    meta = load_l2_meta("chat")
    assert meta.seen_entity_refs == set()

    # Once the provider recovers, the next update must ingest every entity.
    calls: list[str] = []

    async def healthy_llm(*, user_prompt, **kwargs):
        calls.append(user_prompt)
        return '{"facts": []}'

    with patch.object(update_mod, "call_llm", side_effect=healthy_llm):
        result = await update_mod.run_update("L2", "chat", language="en")

    assert result.chunks_processed > 0
    assert len(calls) == result.chunks_processed
    assert load_l2_meta("chat").seen_entity_refs == {"chat:01AAA", "chat:01BBB"}


@pytest.mark.asyncio
async def test_l2_partial_chunk_failure_keeps_only_successful_chunks_seen(memory_dir, monkeypatch):
    entities = [_entity("01AAA"), _entity("01BBB"), _entity("01CCC"), _entity("01DDD")]
    monkeypatch.setattr(update_mod.snap, "read_snapshot", lambda surface: entities)
    monkeypatch.setattr(update_mod, "load_memory_settings", lambda: _settings(budget=4))
    state = {"fail": True}

    async def flaky_llm(*, user_prompt, **kwargs):
        if state["fail"] and "01CCC" in user_prompt:
            return "not json at all"
        if "01AAA" in user_prompt:
            return '{"facts": [{"text": "fact AAA", "section": "Notes", "refs": []}]}'
        return '{"facts": []}'

    with patch.object(update_mod, "call_llm", side_effect=flaky_llm):
        with pytest.raises(RuntimeError, match="failed"):
            await update_mod.run_update("L2", "chat", language="en")

    seen_after_first = load_l2_meta("chat").seen_entity_refs
    assert "chat:01AAA" in seen_after_first
    # No entity touched by a failed chunk may be marked as seen.
    retried_prompts: list[str] = []

    async def retry_llm(*, user_prompt, **kwargs):
        retried_prompts.append(user_prompt)
        return '{"facts": []}'

    with patch.object(update_mod, "call_llm", side_effect=retry_llm):
        await update_mod.run_update("L2", "chat", language="en")

    # Every unprocessed entity is offered again on retry.
    combined_retry = "\n".join(retried_prompts)
    for ref in set(f"chat:{e.id}" for e in entities) - seen_after_first:
        assert ref in combined_retry


@pytest.mark.asyncio
async def test_l2_garbage_json_is_not_treated_as_empty_facts(memory_dir, monkeypatch):
    monkeypatch.setattr(update_mod.snap, "read_snapshot", lambda surface: [_entity("01AAA")])
    monkeypatch.setattr(update_mod, "load_memory_settings", lambda: _settings(budget=1))

    async def garbage_llm(**kwargs):
        return "Sorry, I cannot help with that."

    with patch.object(update_mod, "call_llm", side_effect=garbage_llm):
        with pytest.raises(RuntimeError, match="failed"):
            await update_mod.run_update("L2", "chat", language="en")

    assert load_l2_meta("chat").seen_entity_refs == set()


@pytest.mark.asyncio
async def test_l3_failed_chunk_does_not_mark_l2_entries_seen(memory_dir, monkeypatch):
    from deeptutor.services.memory.ids import new_entry_id

    doc = Document(title="chat memory")
    doc.section_entries("Notes").append(
        Entry(id=new_entry_id(), section="Notes", text="uses FSRS", refs=["chat:01AAA"])
    )
    (memory_dir / "L2" / "chat.md").write_text(serialize(doc), encoding="utf-8")
    monkeypatch.setattr(update_mod, "load_memory_settings", lambda: _settings(budget=1))

    async def failing_llm(**kwargs):
        return ""

    with patch.object(update_mod, "call_llm", side_effect=failing_llm):
        with pytest.raises(RuntimeError, match="failed"):
            await update_mod.run_update("L3", "profile", language="en")

    assert load_l3_meta("profile").seen_l2_entry_ids.get("chat", set()) == set()
