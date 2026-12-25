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
    PendingQuestion,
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
    preview = topic_reference.preview_references(service.store, [path_id], "Apply fundamentals")
    return preview.candidates[0].reference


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
    saved = service.store.load("new").prior_learning_references
    assert [item.model_copy(update={"objective_fingerprint": ""}) for item in saved] == [reference]
    # The server records what was confirmed even when the caller sent no fingerprint.
    assert saved[0].objective_fingerprint
    assert service.store.load("legacy").version == 1


def named_topic(service, path_id, names, module_name="优化"):
    return service.create_topic(
        path_id,
        name=path_id,
        modules=[
            LearningModule(
                id="m",
                name=module_name,
                order=0,
                knowledge_points=[
                    KnowledgePoint(id=f"p{index}", name=name, type="memory", module_id="m")
                    for index, name in enumerate(names)
                ],
            )
        ],
        metadata=TopicMetadata(path_id=path_id, goal="old goal"),
        sources=[],
    )


@pytest.mark.parametrize(
    "goal, name, matches",
    [
        ("我想学会用梯度下降训练模型", "梯度下降法", True),
        ("学习梯度下降法", "随机梯度下降", True),
        ("矩阵乘法", "矩阵的秩", True),
        ("学习线性代数", "学习率", False),
        ("掌握概率论基础", "化学基础", False),
        ("微分積分を学ぶ", "積分の計算", True),
        ("用 Python 做数据分析", "Python装饰器", True),
        ("Learn derivatives", "Derivative rules", True),
        ("Modern C++ templates", "C++ basics", True),
        ("How to cook the rice", "The chain rule", False),
    ],
)
def test_goal_wording_matches_without_word_separators(service, goal, name, matches):
    named_topic(service, "old", [name], module_name="M")
    preview = topic_reference.preview_references(service.store, ["old"], goal)
    assert preview.candidates[0].goal_match is matches


def test_preview_ranks_chinese_matches_first_and_pages_through_every_point(client, service):
    others = [f"编译原理{index}" for index in range(8)]
    named_topic(service, "old", [*others, "随机梯度下降", "梯度下降法"], module_name="杂项")
    body = {"path_ids": ["old"], "goal": "我想学会用梯度下降训练模型"}
    url = f"{BASE}/topics/reference-preview"
    first = client.post(url, json=body).json()
    names = [row["knowledge_point_name"] for row in first["candidates"]]
    assert set(names[:2]) == {"随机梯度下降", "梯度下降法"}
    assert len(names) == topic_reference.PREVIEW_PAGE_SIZE and first["remaining"] == 2
    second = client.post(url, json={**body, "offset": len(names)}).json()
    names += [row["knowledge_point_name"] for row in second["candidates"]]
    assert second["remaining"] == 0
    assert sorted(names) == sorted([*others, "随机梯度下降", "梯度下降法"])


def test_saved_reference_survives_continued_study_in_its_topic(service):
    named_topic(service, "old", ["梯度下降法", "学习率"])
    preview = topic_reference.preview_references(service.store, ["old"], "梯度下降")
    make_topic(service, "new", references=[preview.candidates[0].reference])
    saved = service.store.load("new").prior_learning_references

    def summary():
        return topic_reference.planning_references(service.store, saved, "梯度下降")[0]

    def ask(question_id, point_id):
        question = PendingQuestion(
            question_id=question_id,
            knowledge_point_id=point_id,
            module_id="m",
            question_type="short",
            prompt=f"Question {question_id}",
            expected_answer="42",
        )
        service.register_question("old", question, session_id="s")

    assert summary()["independent_correct_count"] == 0
    ask("other", "p1")
    assert service.store.load("old").version > saved[0].expected_revision
    assert "status" not in summary()
    service.grade_interaction("old", question_id="other", answer="42", session_id="s")
    assert summary()["independent_correct_count"] == 0
    ask("same", "p0")
    service.grade_interaction("old", question_id="same", answer="42", session_id="s")
    # A newer result on the confirmed point is what the outline should plan from.
    assert summary()["independent_correct_count"] == 1
    assert service.store.load("new").quiz_attempts == []


@pytest.mark.parametrize("change", ["redefine", "remove", "delete"])
def test_saved_reference_is_excluded_once_its_objective_is_gone(service, change):
    named_topic(service, "old", ["梯度下降法", "学习率"])
    preview = topic_reference.preview_references(service.store, ["old"], "梯度下降")
    make_topic(service, "new", references=[preview.candidates[0].reference])
    saved = service.store.load("new").prior_learning_references

    def edit(tx):
        points = tx.progress.modules[0].knowledge_points
        if change == "redefine":
            points[0].name = "牛顿法"
        else:
            points.pop(0)
        tx.touch()

    if change == "delete":
        service.store.delete("old")
    else:
        service.store.mutate("old", edit)
    row = topic_reference.planning_references(service.store, saved, "梯度下降")[0]
    assert row["status"] == "unavailable_or_changed"
