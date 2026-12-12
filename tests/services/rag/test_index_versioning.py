from __future__ import annotations

import hashlib
import json
import logging
from pathlib import Path

from deeptutor.services.rag.index_versioning import (
    EmbeddingSignature,
    find_matching_version,
    list_kb_versions,
    resolve_storage_dir_for_read,
    resolve_storage_dir_for_rebuild,
    resolve_storage_dir_for_write,
    write_version_meta,
)


def _signature(model: str = "embed-a", dim: int = 1024) -> EmbeddingSignature:
    return EmbeddingSignature(
        binding="openai",
        model=model,
        dimension=dim,
        base_url="https://example.test/v1",
        api_version="",
    )


def test_legacy_role_naive_signature_hash_is_stable() -> None:
    fields = {
        "api_version": "",
        "base_url": "https://api.openai.com/v1/embeddings",
        "binding": "openai",
        "dimension": 1536,
        "model": "text-embedding-3-small",
    }
    signature = EmbeddingSignature(
        binding=fields["binding"],
        model=fields["model"],
        dimension=fields["dimension"],
        base_url=fields["base_url"],
        api_version="",
    )
    expected_hash = hashlib.sha256(
        json.dumps(fields, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()[:16]

    assert signature.hash() == expected_hash
    assert signature.role_semantics == ""


def test_jina_role_semantics_changes_signature() -> None:
    from types import SimpleNamespace

    from deeptutor.services.rag.embedding_signature import signature_from_config

    config = SimpleNamespace(
        binding="jina",
        model="jina-embeddings-v3",
        dim=1024,
        base_url="https://api.jina.ai/v1/embeddings",
        effective_url="https://api.jina.ai/v1/embeddings",
        api_version="",
    )
    legacy_signature = EmbeddingSignature(
        binding="jina",
        model="jina-embeddings-v3",
        dimension=1024,
        base_url="https://api.jina.ai/v1/embeddings",
        api_version="",
    )
    active_signature = signature_from_config(config)

    assert active_signature.role_semantics == "jina-task"
    assert active_signature.hash() != legacy_signature.hash()


def test_resolve_storage_dir_for_write_allocates_flat_version_dirs(tmp_path: Path) -> None:
    kb_dir = tmp_path / "kb"
    sig = _signature()

    storage_dir = resolve_storage_dir_for_write(kb_dir, sig)
    (storage_dir / "docstore.json").write_text("{}", encoding="utf-8")
    write_version_meta(kb_dir, sig, storage_dir=storage_dir)

    assert storage_dir == kb_dir / "version-1"
    assert (storage_dir / "meta.json").exists()
    assert not (kb_dir / "index_versions").exists()
    assert not (kb_dir / "llamaindex_storage").exists()


def test_resolve_storage_dir_for_write_reuses_matching_flat_version(tmp_path: Path) -> None:
    kb_dir = tmp_path / "kb"
    sig = _signature()
    version_dir = kb_dir / "version-3"
    version_dir.mkdir(parents=True)
    (version_dir / "docstore.json").write_text("{}", encoding="utf-8")
    (version_dir / "meta.json").write_text(
        json.dumps({"signature": sig.hash(), "version": "version-3"}),
        encoding="utf-8",
    )

    assert resolve_storage_dir_for_write(kb_dir, sig) == version_dir


def test_resolve_storage_dir_for_rebuild_allocates_fresh_version(tmp_path: Path) -> None:
    kb_dir = tmp_path / "kb"
    sig = _signature()
    version_dir = kb_dir / "version-1"
    version_dir.mkdir(parents=True)
    (version_dir / "docstore.json").write_text("{}", encoding="utf-8")
    (version_dir / "meta.json").write_text(
        json.dumps({"signature": sig.hash(), "version": "version-1"}),
        encoding="utf-8",
    )

    assert resolve_storage_dir_for_rebuild(kb_dir, sig) == kb_dir / "version-2"


def test_resolve_storage_dir_for_write_without_signature_still_uses_flat_layout(
    tmp_path: Path,
) -> None:
    kb_dir = tmp_path / "kb"

    storage_dir = resolve_storage_dir_for_write(kb_dir, None)

    assert storage_dir == kb_dir / "version-1"
    assert not (kb_dir / "llamaindex_storage").exists()
    assert not (kb_dir / "index_versions").exists()


def test_resolve_storage_dir_for_read_without_signature_prefers_latest_flat_version(
    tmp_path: Path,
) -> None:
    kb_dir = tmp_path / "kb"
    for version in ("version-1", "version-2"):
        version_dir = kb_dir / version
        version_dir.mkdir(parents=True, exist_ok=True)
        (version_dir / "docstore.json").write_text("{}", encoding="utf-8")

    assert resolve_storage_dir_for_read(kb_dir, None) == kb_dir / "version-2"


def test_read_prefers_flat_version_over_legacy_nested_with_same_signature(
    tmp_path: Path,
) -> None:
    kb_dir = tmp_path / "kb"
    sig = _signature()
    flat = kb_dir / "version-1"
    flat.mkdir(parents=True)
    (flat / "docstore.json").write_text("{}", encoding="utf-8")
    (flat / "meta.json").write_text(
        json.dumps({"signature": sig.hash(), "version": "version-1"}),
        encoding="utf-8",
    )
    legacy = kb_dir / "index_versions" / sig.hash()
    legacy_storage = legacy / "llamaindex_storage"
    legacy_storage.mkdir(parents=True)
    (legacy_storage / "docstore.json").write_text("{}", encoding="utf-8")
    (legacy / "meta.json").write_text(
        json.dumps({"signature": sig.hash()}),
        encoding="utf-8",
    )

    assert resolve_storage_dir_for_read(kb_dir, sig) == flat
    assert find_matching_version(kb_dir, sig)["layout"] == "flat"


def test_list_kb_versions_includes_legacy_nested_and_root_layouts(tmp_path: Path) -> None:
    kb_dir = tmp_path / "kb"
    sig = _signature()
    nested = kb_dir / "index_versions" / sig.hash()
    nested_storage = nested / "llamaindex_storage"
    nested_storage.mkdir(parents=True)
    (nested_storage / "docstore.json").write_text("{}", encoding="utf-8")
    (nested / "meta.json").write_text(json.dumps({"signature": sig.hash()}), encoding="utf-8")
    root_storage = kb_dir / "llamaindex_storage"
    root_storage.mkdir(parents=True)
    (root_storage / "docstore.json").write_text("{}", encoding="utf-8")

    layouts = {entry["layout"] for entry in list_kb_versions(kb_dir)}

    assert {"nested_legacy", "root_legacy"} <= layouts


def test_read_json_treats_unreadable_meta_as_absent(tmp_path: Path, monkeypatch, caplog) -> None:
    """EACCES from ``Path.exists()`` must not escape metadata probing."""
    from deeptutor.services.rag import index_versioning

    meta_path = tmp_path / "version-1" / "meta.json"
    real_open = open

    def deny(path, *args, **kwargs):
        if Path(path) == meta_path:
            raise PermissionError(13, "Permission denied", str(path))
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr("builtins.open", deny)
    with caplog.at_level(logging.WARNING):
        assert index_versioning._read_json(meta_path) is None
    assert "Failed to read version meta" in caplog.text


def test_unreadable_flat_version_is_skipped(tmp_path: Path, monkeypatch) -> None:
    """One unreadable version must not abort discovery of its siblings."""
    from deeptutor.services.rag import index_versioning

    kb_dir = tmp_path / "kb"
    for version in ("version-1", "version-2"):
        version_dir = kb_dir / version
        version_dir.mkdir(parents=True)
        (version_dir / "docstore.json").write_text("{}", encoding="utf-8")

    original = index_versioning._entry_from_flat_version

    def entry(version_dir: Path):
        if version_dir.name == "version-2":
            raise PermissionError(13, "Permission denied", str(version_dir / "meta.json"))
        return original(version_dir)

    monkeypatch.setattr(index_versioning, "_entry_from_flat_version", entry)

    assert [row["version"] for row in list_kb_versions(kb_dir)] == ["version-1"]


def test_unreadable_storage_is_not_ready(tmp_path: Path, monkeypatch) -> None:
    from deeptutor.services.rag import index_versioning

    storage = tmp_path / "version-1"
    storage.mkdir()
    real_iterdir = Path.iterdir

    def deny(path: Path):
        if path == storage:
            raise PermissionError(13, "Permission denied", str(path))
        return real_iterdir(path)

    monkeypatch.setattr(Path, "iterdir", deny)

    assert index_versioning._is_storage_ready(storage) is False


def test_unknown_dimension_version_matches_only_its_actual_vector_width(tmp_path: Path) -> None:
    import numpy as np
    import pytest

    from deeptutor.services.rag.pipelines.llamaindex import vector_store

    faiss = pytest.importorskip("faiss")
    kb = tmp_path / "kb"
    version = resolve_storage_dir_for_rebuild(kb, _signature(dim=0), publication_guard=True)
    index = faiss.IndexFlatIP(4)
    index.add(np.ones((1, 4), dtype="float32"))
    vector_store.faiss_write_index(index, str(version / vector_store.DEFAULT_VECTOR_STORE_FILENAME))
    (version / "docstore.json").write_text("{}")
    (version / "index_store.json").write_text("{}")
    write_version_meta(kb, _signature(dim=0), storage_dir=version)

    assert resolve_storage_dir_for_read(kb, _signature(dim=4)) == version
    assert resolve_storage_dir_for_read(kb, _signature(dim=8)) is None
    assert resolve_storage_dir_for_read(kb, _signature(model="different", dim=4)) is None

    from dataclasses import replace

    assert (
        resolve_storage_dir_for_read(
            kb, replace(_signature(dim=4), base_url="https://another.example.test/v1")
        )
        is None
    )
    (version / vector_store.DEFAULT_VECTOR_STORE_FILENAME).unlink()
    assert resolve_storage_dir_for_read(kb, _signature(dim=4)) is None


def test_legacy_dimension_probe_respects_size_budget(tmp_path, monkeypatch):
    from deeptutor.services.rag.pipelines.llamaindex import vector_store

    path = tmp_path / vector_store.DEFAULT_VECTOR_STORE_FILENAME
    path.write_text(json.dumps({"embedding_dict": {"node": [1.0, 2.0, 3.0]}}))
    monkeypatch.setattr(vector_store, "_LEGACY_SIMPLE_PROBE_LIMIT", 8)
    assert vector_store.persisted_embedding_dimension(tmp_path) is None


def test_flat_dimension_probe_does_not_deserialize_native_indexes(tmp_path, monkeypatch):
    import numpy as np
    import pytest

    from deeptutor.services.rag.pipelines.llamaindex import vector_store

    faiss = pytest.importorskip("faiss")
    path = tmp_path / vector_store.DEFAULT_VECTOR_STORE_FILENAME

    def forbidden(*_args):
        pytest.fail("metadata probing must not deserialize native indexes")

    monkeypatch.setattr(faiss, "deserialize_index", forbidden)
    for index_type in (faiss.IndexFlatIP, faiss.IndexFlatL2):
        index = index_type(4)
        index.add(np.ones((3, 4), dtype="float32"))
        vector_store.faiss_write_index(index, str(path))
        assert vector_store.persisted_embedding_dimension(tmp_path) == 4

    index = faiss.IndexHNSWFlat(4, 8)
    index.add(np.ones((3, 4), dtype="float32"))
    vector_store.faiss_write_index(index, str(path))
    assert vector_store.persisted_embedding_dimension(tmp_path) is None


def test_unsupported_provider_metadata_does_not_break_dimension_matching(tmp_path):
    from dataclasses import replace

    root = tmp_path / "kb"
    version = resolve_storage_dir_for_rebuild(root, _signature(dim=0))
    (version / "docstore.json").write_text("{}")
    (version / "index_store.json").write_text("{}")
    (version / "default__vector_store.json").write_text(
        json.dumps({"embedding_dict": {"a": [1.0, 0.0]}})
    )
    write_version_meta(root, _signature(dim=0), version)
    meta = json.loads((version / "meta.json").read_text())
    meta["provider"] = ["not-a-provider"]
    (version / "meta.json").write_text(json.dumps(meta))
    assert find_matching_version(root, replace(_signature(dim=0), dimension=2)) is None
