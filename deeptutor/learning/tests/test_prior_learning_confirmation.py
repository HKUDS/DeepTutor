"""Confirm historical references at topic creation's native commit boundary."""

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from deeptutor.api.routers import mastery_path
from deeptutor.learning import topic_reference
from deeptutor.learning.models import (
    KnowledgePoint,
    LearningModule,
    LearningProgress,
    PriorLearningReference,
    TopicMetadata,
    TopicSource,
)
from deeptutor.learning.service import LearningService
from deeptutor.learning.storage import LearningStore

BASE = "/api/mastery-paths"


def modules():
    return [
        LearningModule(
            id="m",
            name="Fundamentals",
            order=0,
            knowledge_points=[
                KnowledgePoint(id="p", name="First topic", type="memory", module_id="m")
            ],
        )
    ]


def make_topic(service, path_id, *, references=None, sources=None):
    return service.create_topic(
        path_id,
        name=path_id,
        modules=[] if references else modules(),
        metadata=TopicMetadata(path_id=path_id, goal="Apply fundamentals"),
        sources=sources or [],
        prior_learning_references=references,
    )


@pytest.fixture
def service(tmp_path):
    return LearningService(LearningStore(root=tmp_path))


@pytest.fixture
def client(service, monkeypatch):
    monkeypatch.setattr(mastery_path, "LearningStore", lambda: service.store)
    app = FastAPI()
    app.include_router(mastery_path.router, prefix=BASE)
    return TestClient(app)


def reference_for(service, path_id):
    return topic_reference.preview_references(service.store, [path_id], "Apply fundamentals")[
        0
    ].reference


@pytest.mark.parametrize("change", ["rename", "delete", "folder"])
def test_confirm_reference_after_automatic_naming(client, service, monkeypatch, change):
    make_topic(service, "old")
    reference = reference_for(service, "old")
    folder = service.store.create_topic_folder("Applications")

    async def suggest_name(*args, **kwargs):
        if change == "rename":
            service.rename_path("old", "Updated")
        elif change == "delete":
            service.store.delete("old")
        else:
            service.store.move_topic_to_folder("old", folder.folder_id)
        return "New topic"

    monkeypatch.setattr("deeptutor.learning.topic_naming.suggest_topic_name", suggest_name)
    response = client.post(
        f"{BASE}/topics",
        json={
            "goal": "Apply fundamentals",
            "folder_id": folder.folder_id,
            "prior_learning_references": [reference.model_dump()],
        },
    )
    if change != "folder":
        assert response.status_code == 409, response.text
        assert len(service.store.list_topic_snapshots()) == (1 if change == "rename" else 0)
        return
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["folder_name"] == "Applications"
    assert result["prior_learning_references"][0]["reference"] == reference.model_dump()
    assert service.store.load("old").version == reference.expected_revision
    created = service.store.load(result["path_id"])
    assert created.prior_learning_references == [reference]
    assert created.quiz_attempts == created.learning_evidence == created.review_queue == []


def test_confirm_reference_rechecks_material_deleted_during_naming(
    client, service, tmp_path, monkeypatch
):
    from deeptutor.services.notebook.service import NotebookManager

    notebooks = NotebookManager(base_dir=str(tmp_path / "notebooks"))
    monkeypatch.setattr("deeptutor.services.notebook.get_notebook_manager", lambda: notebooks)
    notebook = notebooks.create_notebook("Notes")["id"]
    notebooks.add_record([notebook], "chat", "Record", "Question?", "Useful historical content.")
    make_topic(
        service,
        "old",
        sources=[TopicSource(id="notes", kind="notebook", source_id=notebook, label="Notes")],
    )
    reference = reference_for(service, "old")

    async def suggest_name(*args, **kwargs):
        assert notebooks.delete_notebook(notebook)
        return "Derived name"

    monkeypatch.setattr("deeptutor.learning.topic_naming.suggest_topic_name", suggest_name)
    response = client.post(
        f"{BASE}/topics",
        json={"goal": "Apply fundamentals", "prior_learning_references": [reference.model_dump()]},
    )
    assert response.status_code == 409, response.text
    assert len(service.store.list_topic_snapshots()) == 1


@pytest.mark.parametrize("change", ["rename", "delete"])
def test_direct_creation_fences_every_reference_inside_transaction(service, monkeypatch, change):
    make_topic(service, "first")
    make_topic(service, "second")
    references = [reference_for(service, path_id) for path_id in ("first", "second")]
    resolve = topic_reference.resolve_reference

    def resolve_and_change_first(store, reference, *args, **kwargs):
        candidate = resolve(store, reference, *args, **kwargs)
        if reference.path_id == "second":
            # A competing write completes after the first reference was read
            # and before the create callback acquires its SQLite writer lock.
            if change == "rename":
                service.rename_path("first", "Changed")
            else:
                store.delete("first")
        return candidate

    monkeypatch.setattr(topic_reference, "resolve_reference", resolve_and_change_first)
    with pytest.raises(topic_reference.PriorLearningReferenceError):
        make_topic(service, "new", references=references)
    assert not service.store.exists("new")
    assert service.store.get_topic("new") is None
    assert service.store.list_events("new") == []
    assert {progress.book_id for progress, *_ in service.store.list_topic_snapshots()} == (
        {"first", "second"} if change == "rename" else {"second"}
    )


def test_direct_creation_selection_and_legacy_path(service, tmp_path):
    legacy = LearningProgress(book_id="legacy", name="Old data", modules=modules(), version=1)
    (tmp_path / "legacy.json").write_text(legacy.model_dump_json(), encoding="utf-8")
    # Legacy JSON imports may acquire their own writer lock. The source resolver
    # must load it before entering the new topic's creation transaction.
    reference = PriorLearningReference(
        path_id="legacy", knowledge_point_id="p", expected_revision=1
    )
    with pytest.raises(topic_reference.PriorLearningSelectionError, match="Duplicate"):
        make_topic(service, "duplicate", references=[reference, reference])
    assert not service.store.exists("duplicate")

    make_topic(service, "new", references=[reference])
    assert service.store.load("new").prior_learning_references == [reference]
    assert service.store.load("legacy").version == 1
