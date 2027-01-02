from __future__ import annotations

import asyncio
from copy import deepcopy
import json
from threading import Event
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from deeptutor.services.embedding.config import get_embedding_config
from deeptutor.services.rag import embedding_binding as binding
from deeptutor.services.rag.embedding_signature import signature_from_config
from deeptutor.services.rag.service import RAGService


@pytest.fixture
def catalog(monkeypatch):
    value = {
        "version": 1,
        "services": {
            "embedding": {
                "active_profile_id": "p",
                "active_model_id": "a",
                "profiles": [
                    {
                        "id": "p",
                        "name": "Provider",
                        "binding": "openai",
                        "api_key": "original-key",
                        "base_url": "https://example.test/v1/embeddings",
                        "models": [
                            {"id": "a", "model": "embed-a", "dimension": "2"},
                            {"id": "b", "model": "embed-b", "dimension": "3"},
                        ],
                    }
                ],
            }
        },
    }
    from deeptutor.services import config
    from deeptutor.services.config import provider_runtime

    monkeypatch.setattr(
        config,
        "get_model_catalog_service",
        lambda: SimpleNamespace(load=lambda: deepcopy(value), update=lambda mutate: mutate(value)),
    )
    monkeypatch.setattr(binding, "load_catalog", lambda: deepcopy(value))
    monkeypatch.setattr(
        provider_runtime,
        "_load_catalog",
        lambda supplied: supplied if supplied is not None else deepcopy(value),
    )
    return value


def selection(model="a"):
    return {"profile_id": "p", "model_id": model}


def write_entry(root, name="kb", model="a", **overrides):
    config = get_embedding_config(selection(model))
    entry = {
        "path": name,
        "rag_provider": "llamaindex",
        "status": "ready",
        **binding.binding_fields(selection(model), config),
        **overrides,
    }
    path = root / "kb_config.json"
    payload = json.loads(path.read_text()) if path.exists() else {"knowledge_bases": {}}
    payload["knowledge_bases"][name] = entry
    path.write_text(json.dumps(payload))
    (root / name / "raw").mkdir(parents=True, exist_ok=True)
    return entry


def read_entry(root, name="kb"):
    return json.loads((root / "kb_config.json").read_text())["knowledge_bases"][name]


@pytest.mark.asyncio
@pytest.mark.parametrize("legacy", [False, True])
async def test_search_yields_while_the_embedding_catalog_is_locked(
    catalog, tmp_path, monkeypatch, legacy
):
    from deeptutor.services.config.model_catalog import ModelCatalogService

    if legacy:
        write_entry(tmp_path, embedding_selection=None)
    else:
        write_entry(tmp_path)
    catalog_path = tmp_path / "model_catalog.json"
    writer = ModelCatalogService(catalog_path)
    reader = ModelCatalogService(catalog_path)
    writer.save(catalog)
    loop = asyncio.get_running_loop()
    catalog_locked = asyncio.Event()
    catalog_read_started = asyncio.Event()
    release_catalog = Event()

    def hold_catalog():
        with writer._interprocess_lock():
            loop.call_soon_threadsafe(catalog_locked.set)
            assert release_catalog.wait(timeout=3), "Catalog read blocked the search event loop"

    def load_catalog():
        loop.call_soon_threadsafe(catalog_read_started.set)
        return reader.load()

    async def search(**_kwargs):
        assert get_embedding_config().model == "embed-a"
        return {"answer": "retrieved"}

    monkeypatch.setattr(binding, "load_catalog", load_catalog)
    service = RAGService(kb_base_dir=str(tmp_path))
    service._pipelines["llamaindex"] = SimpleNamespace(search=search)

    async with asyncio.TaskGroup() as tasks:
        tasks.create_task(asyncio.to_thread(hold_catalog))
        try:
            await asyncio.wait_for(catalog_locked.wait(), timeout=5)
            result = tasks.create_task(service.search("query", "kb", rewrite=False))
            await asyncio.wait_for(catalog_read_started.wait(), timeout=5)
            assert not result.done()
        finally:
            release_catalog.set()

    assert result.result()["answer"] == "retrieved"
    assert read_entry(tmp_path)["embedding_selection"] == selection()


@pytest.mark.asyncio
@pytest.mark.parametrize("concurrent_change", ["rebind", "delete"])
async def test_legacy_migration_does_not_overwrite_concurrent_changes(
    catalog, tmp_path, monkeypatch, concurrent_change
):
    from deeptutor.services.config.knowledge_base_config import KnowledgeBaseConfigService

    write_entry(tmp_path, embedding_selection=None)
    kb_config = KnowledgeBaseConfigService(tmp_path / "kb_config.json")
    service = RAGService(kb_base_dir=str(tmp_path))
    search = AsyncMock(return_value={"answer": "retrieved"})
    service._pipelines["llamaindex"] = SimpleNamespace(search=search)
    migration_started = Event()
    release_migration = Event()

    def load_catalog():
        migration_started.set()
        assert release_migration.wait(timeout=5)
        return catalog

    replacement = binding.binding_fields(selection("b"), get_embedding_config(selection("b")))
    monkeypatch.setattr(binding, "load_catalog", load_catalog)

    def change_config():
        try:
            assert migration_started.wait(timeout=5)
            if concurrent_change == "rebind":
                kb_config.set_kb_config("kb", replacement)
            else:
                kb_config.delete_kb_config("kb")
        finally:
            release_migration.set()

    async with asyncio.TaskGroup() as tasks:
        tasks.create_task(asyncio.to_thread(change_config))
        result = tasks.create_task(service.search("query", "kb", rewrite=False))

    if concurrent_change == "rebind":
        persisted = read_entry(tmp_path)
        assert {key: persisted[key] for key in replacement} == replacement
    else:
        assert "kb" not in kb_config.get_all_configs()["knowledge_bases"]
    assert result.result()["error_type"] == "embedding_binding_unavailable"
    search.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [None, "metadata", "binding"])
@pytest.mark.parametrize("target_model", ["a", "b"])
async def test_lightrag_rebuild_persists_binding_after_meta_under_write_ownership(
    catalog, tmp_path, monkeypatch, failure, target_model
):
    from deeptutor.services.rag.pipelines.lightrag import engine, storage
    from deeptutor.services.rag.pipelines.lightrag import pipeline as pipeline_module
    from deeptutor.services.rag.pipelines.lightrag.indexing_policy import IndexingPolicyError
    from deeptutor.services.rag.pipelines.lightrag.write_lock import write_ownership

    monkeypatch.setattr(engine, "installed_version", lambda: "synthetic-test-version")
    write_entry(tmp_path, rag_provider="lightrag")
    old = tmp_path / "kb" / "version-1"
    old.mkdir()
    (old / "kv_store_doc_status.json").write_text('{"old":{"status":"processed"}}')
    storage.write_meta(old, embedding_config=get_embedding_config(selection("a")))
    old_meta = (old / "meta.json").read_bytes()
    service = RAGService(kb_base_dir=str(tmp_path))
    pipeline = pipeline_module.LightRagPipeline(str(tmp_path))
    service._pipelines["lightrag"] = pipeline
    monkeypatch.setattr(pipeline, "_ensure_available", lambda: None)
    monkeypatch.setattr(
        pipeline_module,
        "freeze_default_snapshot",
        lambda: SimpleNamespace(embedding_config=get_embedding_config()),
    )

    async def finish_index(root, *_args, **_kwargs):
        (root / "kv_store_doc_status.json").write_text(
            json.dumps({"doc": {"status": "processed", "chunks_list": ["chunk"]}})
        )
        return pipeline_module.BatchOutcome(
            requested=1,
            accepted=1,
            processed=("doc",),
            indexing_policy={"policy": "legacy_unpinned"},
        )

    monkeypatch.setattr(pipeline, "_run_indexing", finish_index)
    original_persist = binding.persist_binding
    calls = []

    def persist(*args):
        root = storage.latest_published_root(tmp_path / "kb")
        assert root is not None
        assert (
            json.loads((root / "meta.json").read_text())["embedding_model"]
            == f"embed-{target_model}"
        )
        with pytest.raises(IndexingPolicyError, match="Another indexing operation"):
            with write_ownership(tmp_path / "kb"):
                pytest.fail("Binding publication must retain indexing ownership")
        calls.append(True)
        if failure == "binding":
            raise OSError("binding publication failed")
        original_persist(*args)

    monkeypatch.setattr(binding, "persist_binding", persist)
    if failure == "metadata":

        def fail_meta(*args, **kwargs):
            raise OSError("publication failed")

        monkeypatch.setattr(storage, "write_meta", fail_meta)
    if failure:
        with pytest.raises(OSError, match="publication failed"):
            await service.initialize("kb", ["doc"], embedding_selection=selection(target_model))
        assert calls == ([True] if failure == "binding" else [])
        assert read_entry(tmp_path)["embedding_selection"] == selection("a")
        assert storage.latest_published_root(tmp_path / "kb") == old
        assert (
            storage.published_root_for_embedding(
                tmp_path / "kb", read_entry(tmp_path)["embedding_signature"]
            )
            == old
        )
        assert not (tmp_path / "kb" / "version-2" / "meta.json").exists()
        assert (old / "meta.json").read_bytes() == old_meta
    else:
        assert await service.initialize("kb", ["doc"], embedding_selection=selection(target_model))
        assert calls == [True]
        assert read_entry(tmp_path)["embedding_selection"] == selection(target_model)
        assert storage.latest_published_root(tmp_path / "kb").name == "version-2"
    with write_ownership(tmp_path / "kb"):
        pass  # Ownership is released on success and failure.


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["initialize", "add_documents"])
async def test_lightrag_rejects_binding_changed_between_resolution_and_write_lock(
    catalog, tmp_path, monkeypatch, operation
):
    from contextlib import contextmanager

    from deeptutor.services.rag.pipelines.lightrag import write_lock
    from deeptutor.services.rag.pipelines.lightrag.pipeline import LightRagPipeline

    write_entry(tmp_path, rag_provider="lightrag")
    service = RAGService(kb_base_dir=str(tmp_path))
    pipeline = LightRagPipeline(str(tmp_path))
    service._pipelines["lightrag"] = pipeline
    original_lock = write_lock.write_ownership

    @contextmanager
    def changed_before_lock(kb_dir):
        # Another worker completed its rebuild after decorator resolution.
        binding.persist_binding(
            tmp_path, "kb", selection("b"), get_embedding_config(selection("b"))
        )
        with original_lock(kb_dir):
            yield

    async def unexpected(*args, **kwargs):
        pytest.fail("Stale binding must be rejected before any index write")

    monkeypatch.setattr(write_lock, "write_ownership", changed_before_lock)
    monkeypatch.setattr(pipeline, "_initialize_owned", unexpected)
    monkeypatch.setattr(pipeline, "_add_documents_owned", unexpected)
    with pytest.raises(ValueError, match="binding changed before indexing started"):
        await getattr(service, operation)("kb", ["doc"])
    assert read_entry(tmp_path)["embedding_selection"] == selection("b")


def test_default_change_and_key_rotation_do_not_invalidate_binding(catalog, tmp_path):
    entry = write_entry(tmp_path)
    catalog["services"]["embedding"]["active_model_id"] = "b"
    catalog["services"]["embedding"]["profiles"][0]["api_key"] = "rotated-key"
    state, config = binding.binding_status(entry)
    assert state == "ready"
    assert config.model == "embed-a"
    assert config.api_key == "rotated-key"
    assert "original-key" not in json.dumps(entry)


@pytest.mark.parametrize("missing_identity", [False, True])
def test_lightrag_reconciliation_checks_bound_index_not_global_default(
    catalog, tmp_path, monkeypatch, missing_identity
):
    from deeptutor.knowledge.manager import _reconcile_embedding_flags
    from deeptutor.services.rag.pipelines.lightrag import engine, storage

    monkeypatch.setattr(engine, "installed_version", lambda: "synthetic-test-version")
    entry = write_entry(tmp_path, rag_provider="lightrag")
    root = tmp_path / "kb" / "version-1"
    root.mkdir()
    (root / "kv_store_doc_status.json").write_text('{"doc":{"status":"processed"}}')
    storage.write_meta(root, embedding_config=get_embedding_config(selection("a")))
    workspace = root / engine.workspace_for(root)
    workspace.mkdir()
    (workspace / "kv_store_doc_status.json").write_text('{"doc":{"status":"processed"}}')
    if missing_identity:
        meta = json.loads((root / "meta.json").read_text())
        meta.pop("embedding_signature")
        (root / "meta.json").write_text(json.dumps(meta))
    catalog["services"]["embedding"]["active_model_id"] = "b"
    _reconcile_embedding_flags({"kb": entry}, tmp_path)
    assert bool(entry.get("embedding_mismatch")) is missing_identity
    assert entry["embedding_selection"] == selection("a")


@pytest.mark.parametrize("drift", [False, True])
def test_lightrag_detail_and_reconciliation_keep_recorded_bound_version(
    catalog, tmp_path, monkeypatch, drift
):
    from deeptutor.knowledge.manager import KnowledgeBaseManager, _reconcile_embedding_flags
    from deeptutor.services.rag.pipelines.lightrag import engine, storage

    monkeypatch.setattr(engine, "installed_version", lambda: "synthetic-test-version")
    entry = write_entry(tmp_path, rag_provider="lightrag")
    for number, model in [(1, "a"), (2, "b")]:
        root = tmp_path / "kb" / f"version-{number}"
        root.mkdir()
        (root / "kv_store_doc_status.json").write_text('{"doc":{"status":"processed"}}')
        storage.write_meta(
            root,
            embedding_config=get_embedding_config(selection(model)),
            indexing_policy={"policy": "pinned", "fingerprint": model * 64},
        )
        workspace = root / engine.workspace_for(root)
        workspace.mkdir()
        (workspace / "kv_store_doc_status.json").write_text('{"doc":{"status":"processed"}}')
    _reconcile_embedding_flags({"kb": entry}, tmp_path)
    assert not entry.get("embedding_mismatch")
    assert entry["embedding_selection"] == selection("a")
    manager = KnowledgeBaseManager(str(tmp_path))
    if drift:
        catalog["services"]["embedding"]["profiles"][0]["models"][0]["model"] = "changed-a"
    _reconcile_embedding_flags(manager.config["knowledge_bases"], tmp_path)
    metadata = manager.get_info("kb")["metadata"]
    assert metadata["indexed_embedding_model"] == "embed-a"
    assert metadata["current_embedding_model"] == ("changed-a" if drift else "embed-a")
    assert metadata["indexing_policy"]["fingerprint"] == "a" * 64
    assert metadata["indexed_version"] == "version-1"


def test_lightrag_append_uses_policy_of_actual_bound_index(catalog, tmp_path, monkeypatch):
    from deeptutor.services.embedding.config import embedding_config_scope
    from deeptutor.services.rag.pipelines.lightrag import engine, indexing_policy, storage
    from deeptutor.services.rag.pipelines.lightrag.pipeline import BatchOutcome, LightRagPipeline

    monkeypatch.setattr(engine, "installed_version", lambda: "synthetic-test-version")
    write_entry(tmp_path, rag_provider="lightrag")
    for number, model in [(1, "a"), (2, "b")]:
        root = tmp_path / "kb" / f"version-{number}"
        root.mkdir()
        workspace = root / engine.workspace_for(root)
        workspace.mkdir()
        (workspace / "kv_store_doc_status.json").write_text('{"doc":{"status":"processed"}}')
        storage.write_meta(
            root,
            embedding_config=get_embedding_config(selection(model)),
            indexing_policy={"policy": "pinned", "label": model},
        )
    newer = tmp_path / "kb" / "version-2" / "meta.json"
    before = newer.read_bytes()
    monkeypatch.setattr(
        indexing_policy,
        "snapshot_from_persisted",
        lambda policy: SimpleNamespace(
            vision_available=False,
            embedding_config=get_embedding_config(selection("a")),
            persisted_policy=lambda: policy,
        ),
    )
    pipeline = LightRagPipeline(str(tmp_path))
    monkeypatch.setattr(pipeline, "_ensure_available", lambda: None)

    async def index(root, files, progress, snapshot, *, embedding_config):
        assert root.name == "version-1"
        assert snapshot.persisted_policy()["label"] == "a"
        assert embedding_config.model == "embed-a"
        return BatchOutcome(
            requested=1,
            accepted=1,
            processed=("new.md",),
            indexing_policy=snapshot.persisted_policy(),
        )

    monkeypatch.setattr(pipeline, "_run_indexing", index)
    with embedding_config_scope(get_embedding_config(selection("a"))):
        assert asyncio.run(pipeline.add_documents("kb", ["new.md"]))
    assert newer.read_bytes() == before
    assert (
        json.loads((tmp_path / "kb" / "version-1" / "meta.json").read_text())["indexing_policy"][
            "label"
        ]
        == "a"
    )


def test_deleted_or_edited_model_does_not_fall_back(catalog, tmp_path):
    entry = write_entry(tmp_path)
    catalog["services"]["embedding"]["profiles"][0]["models"][0]["model"] = "other-space"
    assert binding.binding_status(entry)[0] == "changed"
    catalog["services"]["embedding"]["profiles"][0]["models"].pop(0)
    assert binding.binding_status(entry)[0] == "missing"
    with pytest.raises(ValueError, match="deleted"):
        get_embedding_config(selection())


def test_legacy_binding_follows_index_not_new_default(catalog, tmp_path):
    entry = write_entry(tmp_path)
    entry.pop("embedding_selection")
    entry["embedding_mismatch"] = True
    entry["needs_reindex"] = True
    catalog["services"]["embedding"]["active_model_id"] = "b"
    entries = {"kb": entry}
    binding.reconcile_bindings(entries, tmp_path)
    assert entry["embedding_selection"] == selection()
    assert entry["embedding_status"] == "ready"
    assert not entry["needs_reindex"]


def test_legacy_placeholder_signature_can_migrate_without_reindex(catalog, tmp_path):
    entry = write_entry(tmp_path)
    entry.pop("embedding_selection")
    entry["embedding_signature"] = "legacy"
    catalog["services"]["embedding"]["active_model_id"] = "b"
    assert binding.migrate_binding(entry, tmp_path / "kb")
    assert entry["embedding_selection"] == selection("a")


@pytest.mark.parametrize("provider", ["graphrag", "lightrag"])
def test_graph_reads_keep_bound_version_and_ignore_unpublished_candidates(
    catalog, tmp_path, provider
):
    from deeptutor.services.embedding.config import embedding_config_scope

    config = get_embedding_config(selection("a"))

    def version(number, model, **extra):
        root = tmp_path / f"version-{number}"
        root.mkdir()
        meta = {
            "provider": provider,
            "signature": provider,
            "embedding_signature": signature_from_config(
                get_embedding_config(selection(model))
            ).hash(),
            **extra,
        }
        if provider == "graphrag":
            (root / "output").mkdir()
            (root / "output" / "entities.parquet").touch()
        else:
            meta = {
                "lightrag_adapter_schema": 2,
                "parser_bridge_schema": 1,
                "state": "published",
                **meta,
            }
            (root / "kv_store_doc_status.json").write_text(
                json.dumps({"doc": {"status": "processed"}})
            )
        (root / "meta.json").write_text(json.dumps(meta))
        return root

    old = version(1, "a")
    newer = version(2, "b")
    with embedding_config_scope(config):
        assert binding.bound_graph_storage_root(tmp_path, provider, newer) == old
        if provider == "lightrag":
            version(3, "a", state="building")
            assert binding.bound_graph_storage_root(tmp_path, provider, newer) == old
        (old / "meta.json").write_text(json.dumps({"provider": provider, "signature": provider}))
        assert binding.bound_graph_storage_root(tmp_path, provider, old) == old
        with pytest.raises(ValueError, match="No index version matches"):
            binding.bound_graph_storage_root(tmp_path, provider, newer)


@pytest.mark.asyncio
async def test_service_isolates_concurrent_kbs_and_preserves_failed_rebuild(catalog, tmp_path):
    write_entry(tmp_path, "a", "a")
    write_entry(tmp_path, "b", "b")
    reached = asyncio.Event()
    seen = []

    class Pipeline:
        async def search(self, query, kb_name, **kwargs):
            seen.append(get_embedding_config().model)
            if len(seen) == 2:
                reached.set()
            await reached.wait()
            return {"answer": get_embedding_config().model}

        async def initialize(self, **kwargs):
            assert get_embedding_config().model == "embed-b"
            raise RuntimeError("provider failed")

    service = RAGService(kb_base_dir=str(tmp_path))
    service._pipelines["llamaindex"] = Pipeline()
    results = await asyncio.gather(service.search("query", "a"), service.search("query", "b"))
    assert [row["answer"] for row in results] == ["embed-a", "embed-b"]
    with pytest.raises(RuntimeError, match="provider failed"):
        await service.initialize("a", ["source"], embedding_selection=selection("b"))
    assert read_entry(tmp_path, "a")["embedding_selection"] == selection("a")
    assert get_embedding_config().model == "embed-a"


@pytest.mark.asyncio
async def test_missing_binding_returns_actionable_search_error(catalog, tmp_path):
    write_entry(tmp_path)
    catalog["services"]["embedding"]["profiles"][0]["models"].pop(0)
    result = await RAGService(kb_base_dir=str(tmp_path)).search("question", "kb")
    assert result["error_type"] == "embedding_binding_unavailable"
    assert "deleted" in result["answer"]


@pytest.mark.asyncio
async def test_unidentified_legacy_graph_index_keeps_its_existing_runtime(
    catalog, tmp_path, monkeypatch
):
    from deeptutor.services.rag import index_probe

    monkeypatch.setattr(
        index_probe, "latest_ready_provider_version", lambda *args: {"version": "version-1"}
    )
    from deeptutor.services.embedding.config import scoped_embedding_config

    write_entry(
        tmp_path,
        rag_provider="graphrag",
        embedding_selection=None,
        embedding_signature=None,
        embedding_model=None,
        embedding_dim=None,
    )
    version = tmp_path / "kb" / "version-1"
    version.mkdir()
    (version / "meta.json").write_text(
        json.dumps({"provider": "graphrag", "signature": "graphrag"})
    )
    (version / "settings.yaml").write_text("# legacy model configuration")

    class Pipeline:
        async def search(self, **kwargs):
            assert scoped_embedding_config() is None
            return {"answer": "legacy result"}

        async def add_documents(self, **kwargs):
            assert scoped_embedding_config() is None
            return True

    service = RAGService(kb_base_dir=str(tmp_path))
    service._pipelines["graphrag"] = Pipeline()
    assert (await service.search("question", "kb"))["answer"] == "legacy result"
    assert await service.add_documents("kb", ["source"])
    assert not read_entry(tmp_path).get("embedding_selection")


@pytest.mark.asyncio
async def test_real_llamaindex_create_search_append_and_rebuild_use_bound_model(
    catalog, tmp_path, monkeypatch
):
    from llama_index.core import Document

    from deeptutor.services.embedding import client as clients
    from deeptutor.services.rag.pipelines.llamaindex.pipeline import LlamaIndexPipeline
    from deeptutor.services.rag.pipelines.llamaindex.storage import clear_index_cache

    calls = []

    class Client:
        def __init__(self, config):
            self.config = config

        async def embed(self, texts, **kwargs):
            calls.append((self.config.model, self.config.api_key, kwargs.get("input_type")))
            if callback := kwargs.get("progress_callback"):
                callback(1, 1)
            return [[1.0] + [0.0] * (self.config.dim - 1) for _ in texts]

    class Loader:
        async def load(self, files, **kwargs):
            await asyncio.sleep(0)
            return [Document(text=f"Useful study material from {path}") for path in files]

    monkeypatch.setattr(clients, "EmbeddingClient", Client)
    clients.reset_embedding_client()
    clear_index_cache()

    write_entry(tmp_path)
    service = RAGService(kb_base_dir=str(tmp_path))
    service._pipelines["llamaindex"] = LlamaIndexPipeline(str(tmp_path), document_loader=Loader())
    assert await service.initialize("kb", ["first"])
    original = read_entry(tmp_path)["embedding_signature"]
    catalog["services"]["embedding"]["active_model_id"] = "b"
    catalog["services"]["embedding"]["profiles"][0]["api_key"] = "new-key"
    calls.clear()
    result = await service.search("study", "kb")
    assert result.get("error_type") is None
    assert result["sources"]
    assert await service.add_documents("kb", ["second"])
    assert calls and all(model == "embed-a" and key == "new-key" for model, key, _ in calls)
    assert read_entry(tmp_path)["embedding_signature"] == original
    assert await service.initialize("kb", ["first", "second"], embedding_selection=selection("b"))
    assert read_entry(tmp_path)["embedding_selection"] == selection("b")
    assert len(list((tmp_path / "kb").glob("version-*"))) == 3
    assert (await service.search("study", "kb"))["sources"]
    clients.reset_embedding_client()
    clear_index_cache()


@pytest.mark.asyncio
async def test_reindex_admits_explicit_model_without_changing_old_binding(
    catalog, tmp_path, monkeypatch
):
    from fastapi import BackgroundTasks

    from deeptutor.api.routers import knowledge
    from deeptutor.knowledge.manager import KnowledgeBaseManager

    write_entry(tmp_path)
    (tmp_path / "kb" / "raw" / "note.txt").write_text("study material")
    monkeypatch.setattr(knowledge, "kb_manager", KnowledgeBaseManager(str(tmp_path)))
    tasks = BackgroundTasks()
    result = await knowledge.reindex_knowledge_base(
        "kb", tasks, indexing_llm="", embedding_model=json.dumps(selection("b"))
    )
    assert not result["noop"]
    assert tasks.tasks[0].kwargs["embedding_selection"] == selection("b")
    assert tasks.tasks[0].kwargs["embedding_config"].model == "embed-b"
    assert read_entry(tmp_path)["embedding_selection"] == selection("a")
    assert catalog["services"]["embedding"]["active_model_id"] == "a"


@pytest.mark.asyncio
async def test_empty_kb_can_replace_deleted_model_without_starting_indexing(
    catalog, tmp_path, monkeypatch
):
    from fastapi import BackgroundTasks

    from deeptutor.api.routers import knowledge
    from deeptutor.knowledge.manager import KnowledgeBaseManager

    write_entry(tmp_path)
    catalog["services"]["embedding"]["profiles"][0]["models"].pop(0)
    catalog["services"]["embedding"]["active_model_id"] = "b"
    monkeypatch.setattr(knowledge, "kb_manager", KnowledgeBaseManager(str(tmp_path)))
    tasks = BackgroundTasks()
    result = await knowledge.reindex_knowledge_base(
        "kb", tasks, indexing_llm="", embedding_model=json.dumps(selection("b"))
    )
    assert result["noop"] and not tasks.tasks
    assert binding.binding_status(read_entry(tmp_path))[0] == "ready"
    assert read_entry(tmp_path)["embedding_selection"] == selection("b")


@pytest.mark.asyncio
async def test_old_full_config_updates_preserve_binding(catalog, tmp_path, monkeypatch):
    from fastapi import HTTPException

    from deeptutor.api.routers import knowledge
    from deeptutor.knowledge.manager import KnowledgeBaseManager

    write_entry(tmp_path)
    manager = KnowledgeBaseManager(tmp_path)
    monkeypatch.setattr(knowledge, "kb_manager", manager)
    service = manager.config_service
    payload = {**service.get_kb_config("kb"), "search_mode": "local"}
    assert (await knowledge.update_kb_config("kb", payload))["status"] == "success"
    assert read_entry(tmp_path)["embedding_selection"] == selection("a")
    with pytest.raises(HTTPException) as exc:
        await knowledge.update_kb_config("kb", {**payload, "embedding_selection": selection("b")})
    assert exc.value.status_code == 409


@pytest.mark.asyncio
async def test_usage_includes_legacy_bindings_without_mutating_them(catalog, tmp_path, monkeypatch):
    from deeptutor.api.routers import knowledge
    from deeptutor.knowledge.manager import KnowledgeBaseManager
    from deeptutor.multi_user import paths
    from deeptutor.services import workspace
    from deeptutor.services.path_service import PathService

    write_entry(tmp_path)
    manager = KnowledgeBaseManager(str(tmp_path))
    monkeypatch.setattr(knowledge, "kb_manager", manager)
    monkeypatch.setattr(paths, "get_account_path_service", lambda: PathService(tmp_path))
    monkeypatch.setattr(
        workspace,
        "get_content_workspace_service",
        lambda: SimpleNamespace(
            list_workspaces=lambda: [
                {"workspace_id": "system", "kind": "system", "status": "ready"},
                {"workspace_id": "session", "kind": "session", "status": "ready"},
                {"workspace_id": "missing", "kind": "workspace", "status": "missing"},
            ]
        ),
    )
    payload = json.loads((tmp_path / "kb_config.json").read_text())
    payload["knowledge_bases"]["kb"].pop("embedding_selection")
    (tmp_path / "kb_config.json").write_text(json.dumps(payload))
    before = (tmp_path / "kb_config.json").read_bytes()
    result = await knowledge.get_embedding_usage()
    assert result["knowledge_bases"] == [{"name": "kb", "workspace_name": "", **selection()}]
    assert (tmp_path / "kb_config.json").read_bytes() == before


@pytest.mark.parametrize("explicit", [False, True])
def test_create_binds_selected_or_default_model_and_preserves_global_default(
    catalog, tmp_path, monkeypatch, explicit
):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from deeptutor.api.routers import knowledge
    from deeptutor.knowledge.manager import KnowledgeBaseManager

    monkeypatch.setattr(knowledge, "kb_manager", KnowledgeBaseManager(str(tmp_path)))
    app = FastAPI()
    app.include_router(knowledge.router, prefix="/api")
    data = {"name": "new", "rag_provider": "llamaindex"}
    if explicit:
        data["embedding_model"] = json.dumps(selection("b"))
    with TestClient(app) as client:
        response = client.post("/api/knowledge-bases", data=data)
    assert response.status_code == 200, response.text
    assert read_entry(tmp_path, "new")["embedding_selection"] == selection("b" if explicit else "a")
    assert catalog["services"]["embedding"]["active_model_id"] == "a"


def test_blank_dimension_binding_accepts_only_verified_legacy_index(catalog, tmp_path):
    from deeptutor.services.rag.index_versioning import write_version_meta

    model = catalog["services"]["embedding"]["profiles"][0]["models"][0]
    model["dimension"] = ""
    entry = write_entry(tmp_path)
    config = get_embedding_config(selection())
    version = tmp_path / "kb" / "version-1"
    version.mkdir()
    (version / "docstore.json").write_text("{}")
    (version / "index_store.json").write_text("{}")
    (version / "default__vector_store.json").write_text(
        json.dumps({"embedding_dict": {"a": [1.0, 0.0]}})
    )
    write_version_meta(tmp_path / "kb", signature_from_config(config), storage_dir=version)
    model["dimension"] = "2"
    assert binding.binding_status(entry, catalog=catalog, kb_dir=tmp_path / "kb")[0] == "ready"
    # Reconciliation clears a previous false mismatch and records the corrected
    # binding without modifying an already published version.
    entry.update(embedding_mismatch=True, needs_reindex=True)
    before = (version / "meta.json").read_bytes()
    assert binding.reconcile_bindings({"kb": entry}, tmp_path)
    assert entry["embedding_dim"] == 2
    assert entry["embedding_status"] == "ready"
    assert entry["needs_reindex"] is False
    assert (version / "meta.json").read_bytes() == before
    model["dimension"] = ""
    assert binding.binding_status(entry, catalog=catalog, kb_dir=tmp_path / "kb")[0] == "ready"
    model["dimension"] = "3"
    assert binding.binding_status(entry, catalog=catalog, kb_dir=tmp_path / "kb")[0] == "changed"


@pytest.mark.asyncio
@pytest.mark.parametrize("legacy", [False, True])
async def test_new_index_persists_inferred_dimension_and_remains_queryable(
    catalog, tmp_path, monkeypatch, legacy
):
    from llama_index.core import Document

    from deeptutor.services.embedding import client as clients
    from deeptutor.services.rag.index_versioning import list_kb_versions, write_version_meta
    from deeptutor.services.rag.pipelines.llamaindex.pipeline import LlamaIndexPipeline
    from deeptutor.services.rag.pipelines.llamaindex.storage import clear_index_cache

    models = catalog["services"]["embedding"]["profiles"][0]["models"]
    models[0]["dimension"] = ""

    dimension = 4

    class Client:
        def __init__(self, config):
            self.config = config

        async def embed(self, texts, **kwargs):
            if callback := kwargs.get("progress_callback"):
                callback(1, 1)
            return [[1.0] + [0.0] * (dimension - 1) for _ in texts]

    class Loader:
        async def load(self, files, **kwargs):
            return [Document(text=f"Useful study material from {path}") for path in files]

    monkeypatch.setattr(clients, "EmbeddingClient", Client)
    clients.reset_embedding_client()
    clear_index_cache()
    write_entry(tmp_path)
    graph_entry = write_entry(tmp_path, "graph", rag_provider="graphrag")
    light_entry = write_entry(tmp_path, "light", rag_provider="lightrag")
    service = RAGService(kb_base_dir=str(tmp_path))
    service._pipelines["llamaindex"] = LlamaIndexPipeline(str(tmp_path), document_loader=Loader())
    try:
        if not legacy:
            from deeptutor.services.rag.pipelines.llamaindex import storage

            pipeline = service._pipelines["llamaindex"]
            assert await pipeline.initialize("direct", ["first"])
            direct = list_kb_versions(tmp_path / "direct")[0]
            assert direct["dimension"] == 0 and direct["observed_dimension"] == 4
            assert (await pipeline.search("study", "direct"))["sources"]
            assert await pipeline.add_documents("direct", ["second"])
            assert (await pipeline.search("study", "direct"))["sources"]

            def fail_verify(_path):
                raise ValueError("synthetic publication failure")

            with monkeypatch.context() as patch:
                patch.setattr(storage, "verify_persisted_index", fail_verify)
                with pytest.raises(ValueError, match="synthetic publication failure"):
                    await service.initialize("kb", ["first"])
            assert models[0]["dimension"] == ""
            assert read_entry(tmp_path)["embedding_dim"] == 0
        if not legacy:
            # Unrelated historical versions must not suppress the pending
            # publication marker for the intended zero-width binding.
            historical = tmp_path / "kb" / "version-9"
            if not historical.exists():
                historical.mkdir()
                (historical / "docstore.json").write_text("{}")
                (historical / "index_store.json").write_text("{}")
                write_version_meta(
                    tmp_path / "kb",
                    signature_from_config(get_embedding_config(selection("b"))),
                    historical,
                )

            def fail_first_binding(*_args):
                raise OSError("synthetic initial binding failure")

            with monkeypatch.context() as patch:
                patch.setattr(binding, "persist_binding", fail_first_binding)
                with pytest.raises(OSError, match="synthetic initial binding failure"):
                    await service.initialize("kb", ["first"])
            pending = read_entry(tmp_path)
            assert pending.get("embedding_inference_token")
            assert "first" in (await service.search("study", "kb"))["content"]
        assert await service.initialize("kb", ["first"])
        assert models[0]["dimension"] == ""
        assert models[0]["observed_dimension"] == "4"
        assert models[1]["dimension"] == "3"
        entry = read_entry(tmp_path)
        version = list_kb_versions(tmp_path / "kb")[0]
        assert entry["embedding_dim"] == version["dimension"] == 4
        assert entry["embedding_signature"] == version["signature"]
        assert version["inferred_dimension"] is True
        from deeptutor.learning.lesson_evidence import _bound_lesson_search
        from deeptutor.multi_user import knowledge_access

        with monkeypatch.context() as patch:
            patch.setattr(
                knowledge_access,
                "resolve_kb",
                lambda _ref, **_: SimpleNamespace(base_dir=tmp_path, name="kb"),
            )
            direct = await _bound_lesson_search(
                service._pipelines["llamaindex"], "kb", tmp_path / "kb", "study"
            )
            assert direct["sources"]
        for other in (graph_entry, light_entry):
            state, config = binding.binding_status(other, catalog=catalog)
            assert state == "ready"
            assert config.dim == 0
        if legacy:
            # Recreate the pre-fix metadata over the real persisted vectors.
            models[0]["dimension"] = ""
            write_entry(tmp_path)
            original = get_embedding_config(selection())
            version_dir = tmp_path / "kb" / version["version"]
            write_version_meta(
                tmp_path / "kb", signature_from_config(original), storage_dir=version_dir
            )
            meta_before = (version_dir / "meta.json").read_bytes()
            assert (await service.search("study", "kb"))["sources"]
            models[0]["dimension"] = "4"
            assert (await service.search("study", "kb"))["sources"]
            from deeptutor.knowledge.manager import KnowledgeBaseManager

            info = KnowledgeBaseManager(str(tmp_path)).get_info("kb")
            assert info["statistics"]["active_match"] is True
            active = next(
                row
                for row in info["statistics"]["index_versions"]
                if row["signature"] == info["statistics"]["active_signature"]
            )
            assert active["dimension"] == 4
            assert (version_dir / "meta.json").read_bytes() == meta_before
            models[0]["dimension"] = "8"
            assert (await service.search("study", "kb"))[
                "error_type"
            ] == "embedding_binding_unavailable"
            models[0]["dimension"] = "4"

            # Simulate a restart/failure after version publication but before
            # the KB binding can be persisted. The new append must be selected.
            original_binding = read_entry(tmp_path)["embedding_signature"]

            def fail_binding(*_args):
                raise OSError("synthetic binding publication failure")

            with monkeypatch.context() as patch:
                patch.setattr(binding, "persist_binding", fail_binding)
                with pytest.raises(OSError, match="synthetic binding publication failure"):
                    await service.add_documents("kb", ["interrupted"])
            assert read_entry(tmp_path)["embedding_signature"] == original_binding
            from deeptutor.services.rag.index_versioning import resolve_storage_dir_for_read

            current = read_entry(tmp_path)
            state, config = binding.binding_status(current, catalog=catalog, kb_dir=tmp_path / "kb")
            assert state == "ready"
            latest = list_kb_versions(tmp_path / "kb")[0]
            assert latest["inferred_from_version"] == version["version"]
            assert (
                resolve_storage_dir_for_read(tmp_path / "kb", signature_from_config(config)).name
                == latest["version"]
            )
            assert "interrupted" in (await service.search("study", "kb"))["content"]
        assert (await service.search("study", "kb"))["sources"]
        assert await service.add_documents("kb", ["second"])
        assert read_entry(tmp_path)["embedding_signature"] == entry["embedding_signature"]
        assert list_kb_versions(tmp_path / "kb")[0]["inferred_dimension"] is True
        models[0]["dimension"] = ""
        assert (await service.search("study", "kb"))["sources"]
        assert await service.add_documents("kb", ["third"])
        assert (await service.search("study", "kb"))["sources"]

        # Full rebuild may encounter a provider whose default width changed.
        dimension = 6

        def fail_observation(*_args):
            raise OSError("synthetic catalog write failure")

        with monkeypatch.context() as patch:
            patch.setattr(binding, "persist_inferred_dimension", fail_observation)
            assert await service.initialize("kb", ["rebuilt"])
        assert read_entry(tmp_path)["embedding_dim"] == 6
        assert list_kb_versions(tmp_path / "kb")[0]["dimension"] == 6
        assert models[0]["dimension"] == ""
        assert (await service.search("study", "kb"))["sources"]
    finally:
        clients.reset_embedding_client()
        clear_index_cache()


def test_catalog_backfill_skips_concurrently_changed_model(catalog):
    model = catalog["services"]["embedding"]["profiles"][0]["models"][0]
    model["dimension"] = ""
    original = get_embedding_config(selection())
    model["dimension"] = "8"
    binding.persist_inferred_dimension(selection(), original, 4)
    assert model["dimension"] == "8"
    model["dimension"] = ""
    model["model"] = "replacement"
    binding.persist_inferred_dimension(selection(), original, 4)
    assert model["dimension"] == ""


def test_inferred_dimension_updates_only_selected_catalog_model(catalog, tmp_path, monkeypatch):
    from deeptutor.services import config
    from deeptutor.services.config.model_catalog import ModelCatalogService

    catalog["services"]["embedding"]["profiles"][0]["models"][0]["dimension"] = ""
    service = ModelCatalogService(tmp_path / "model_catalog.json")
    service.save(catalog)
    monkeypatch.setattr(config, "get_model_catalog_service", lambda: service)
    original = get_embedding_config(selection(), catalog=service.load())
    binding.persist_inferred_dimension(selection(), original, 4)
    embedding = service.load()["services"]["embedding"]
    assert embedding["active_model_id"] == "a"
    assert [m["dimension"] for m in embedding["profiles"][0]["models"]] == ["", "3"]
    assert embedding["profiles"][0]["models"][0]["observed_dimension"] == "4"
    service.update(
        lambda c: c["services"]["embedding"]["profiles"][0]["models"][0].update({"dimension": "8"})
    )
    binding.persist_inferred_dimension(selection(), original, 6)
    saved = service.load()["services"]["embedding"]["profiles"][0]["models"][0]
    assert saved["dimension"] == "8"
    assert saved["observed_dimension"] == "4"


def test_corrected_binding_never_selects_unrelated_exact_version(catalog, tmp_path):
    from deeptutor.services.rag.index_versioning import (
        resolve_storage_dir_for_read,
        write_version_meta,
    )

    model = catalog["services"]["embedding"]["profiles"][0]["models"][0]
    model["dimension"] = ""
    entry = write_entry(tmp_path)
    root = tmp_path / "kb"

    def version(name, dim, actual):
        model["dimension"] = str(dim) if dim else ""
        target = root / name
        target.mkdir()
        (target / "docstore.json").write_text("{}")
        (target / "index_store.json").write_text("{}")
        (target / "default__vector_store.json").write_text(
            json.dumps({"embedding_dict": {"a": [1.0] * actual}})
        )
        write_version_meta(root, signature_from_config(get_embedding_config(selection())), target)
        return target

    old = version("version-1", 0, 2)
    version("version-2", 3, 3)
    assert binding.binding_status(entry, catalog=catalog, kb_dir=root)[0] == "changed"
    version("version-3", 2, 2)
    state, config = binding.binding_status(entry, catalog=catalog, kb_dir=root)
    assert state == "ready"
    assert config.dim == 2
    assert resolve_storage_dir_for_read(root, signature_from_config(config)) == old


@pytest.mark.parametrize("recorded_signature", [True, False])
def test_unbound_inferred_version_recovers_its_catalog_selection(
    catalog, tmp_path, recorded_signature
):
    from dataclasses import replace

    from deeptutor.services.rag.index_versioning import write_version_meta

    embedding = catalog["services"]["embedding"]
    embedding["profiles"][0]["models"][0]["dimension"] = ""
    config = get_embedding_config(selection())
    zero = signature_from_config(config)
    root = tmp_path / "kb"
    version = root / "version-1"
    version.mkdir(parents=True)
    (version / "docstore.json").write_text("{}")
    (version / "index_store.json").write_text("{}")
    published = replace(zero, dimension=4)
    write_version_meta(root, published, version, inferred_dimension=True, inference_token="pending")

    entry = {"rag_provider": "llamaindex"}
    if recorded_signature:
        entry["embedding_signature"] = zero.hash()
        entry["embedding_model"] = config.model
    embedding["active_model_id"] = "b"
    assert not binding.migrate_binding(dict(entry), root, catalog)
    entry.update(embedding_inference_token="pending", embedding_inference_selection=selection())
    conflicting = {**entry, "embedding_model": config.model, "embedding_dim": 3}
    assert not binding.migrate_binding(conflicting, root, catalog)
    entry.update(embedding_model=config.model, embedding_dim=4)
    assert binding.migrate_binding(entry, root, catalog)
    assert entry["embedding_selection"] == selection()
    assert entry["embedding_signature"] == published.hash()
    assert entry["embedding_dim"] == 4
    assert binding.binding_status(entry, catalog=catalog, kb_dir=root)[0] == "ready"


def test_missing_bound_zero_version_does_not_select_unrelated_inferred_index(catalog, tmp_path):
    from dataclasses import replace

    from deeptutor.services.rag.index_versioning import (
        resolve_storage_dir_for_read,
        write_version_meta,
    )

    model = catalog["services"]["embedding"]["profiles"][0]["models"][0]
    model["dimension"] = ""
    entry = write_entry(tmp_path)
    zero = signature_from_config(get_embedding_config(selection()))
    root = tmp_path / "kb"
    version = root / "version-2"
    version.mkdir()
    (version / "docstore.json").write_text("{}")
    (version / "index_store.json").write_text("{}")
    write_version_meta(root, replace(zero, dimension=4), version, inferred_dimension=True)
    assert resolve_storage_dir_for_read(root, zero) is None
    assert binding.binding_status(entry, catalog=catalog, kb_dir=root)[0] == "changed"
    model["dimension"] = "4"
    assert binding.binding_status(entry, catalog=catalog, kb_dir=root)[0] == "changed"

    # Only a marker recorded before this particular publication permits recovery.
    model["dimension"] = ""
    write_version_meta(
        root,
        replace(zero, dimension=4),
        version,
        inferred_dimension=True,
        inference_token="pending",
    )
    entry["embedding_inference_token"] = "pending"
    entry["embedding_inference_selection"] = selection()
    state, config = binding.binding_status(entry, catalog=catalog, kb_dir=root)
    assert state == "ready"
    assert signature_from_config(config).dimension == 4
    assert resolve_storage_dir_for_read(root, signature_from_config(config)) == version
    unrelated = root / "version-3"
    unrelated.mkdir()
    (unrelated / "docstore.json").write_text("{}")
    (unrelated / "index_store.json").write_text("{}")
    write_version_meta(root, replace(zero, dimension=4), unrelated, inferred_dimension=True)
    assert resolve_storage_dir_for_read(root, signature_from_config(config)) == version
    model["dimension"] = "4"
    state, config = binding.binding_status(entry, catalog=catalog, kb_dir=root)
    assert state == "ready"
    assert resolve_storage_dir_for_read(root, signature_from_config(config)) == version


def test_lesson_evidence_rejects_changed_binding(catalog, tmp_path, monkeypatch):
    from deeptutor.learning.lesson_evidence import ready_index_storage
    from deeptutor.multi_user import knowledge_access
    from deeptutor.services.rag.index_versioning import write_version_meta

    model = catalog["services"]["embedding"]["profiles"][0]["models"][0]
    model["dimension"] = "2"
    entry = write_entry(tmp_path)
    root = tmp_path / "kb"
    model["dimension"] = ""
    version = root / "version-1"
    version.mkdir()
    (version / "docstore.json").write_text("{}")
    (version / "index_store.json").write_text("{}")
    (version / "default__vector_store.json").write_text(
        json.dumps({"embedding_dict": {"a": [1.0, 0.0]}})
    )
    write_version_meta(root, signature_from_config(get_embedding_config(selection())), version)
    model["dimension"] = "2"
    monkeypatch.setattr(
        knowledge_access,
        "resolve_kb",
        lambda _ref, **_: SimpleNamespace(base_dir=tmp_path, name="kb"),
    )
    assert binding.binding_status(entry, catalog=catalog, kb_dir=root)[0] == "changed"
    assert ready_index_storage("kb", root) is None
