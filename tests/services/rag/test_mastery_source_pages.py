"""Small proofs of page identity, selected-corpus retrieval and source-gated mastery."""

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

from llama_index.core import VectorStoreIndex
from llama_index.core.embeddings import MockEmbedding
from llama_index.core.schema import TextNode
import pymupdf
import pytest

from deeptutor.learning import lesson_evidence as lessons
from deeptutor.learning.models import (
    KnowledgePoint,
    LearnerProfile,
    LearningModule,
    LearningProgress,
    PendingQuestion,
    TopicMetadata,
    TopicSource,
    TopicSourceKind,
)
from deeptutor.learning.service import LearningService, MasteryInteractionError
from deeptutor.learning.storage import LearningStore
from deeptutor.services.rag.index_versioning import (
    resolve_storage_dir_for_read as real_resolve_storage_dir_for_read,
)
from deeptutor.services.rag.source_pages import (
    SourcePageError,
    SourceRef,
    build_pdf_documents,
    persist_page_catalog,
    render_source_page,
    source_digest,
)
from tests.capabilities.test_mastery_adapted_source_binding import supported_source_decision


@pytest.mark.asyncio
async def test_successful_explicit_preparation_supersedes_same_turn_failure(material, monkeypatch):
    from unittest.mock import AsyncMock

    from deeptutor.capabilities.mastery.pipeline import MasteryLoopPipeline
    from deeptutor.capabilities.mastery.tools import MasteryPrepareLessonTool
    from deeptutor.core.context import UnifiedContext
    from deeptutor.runtime.stream_bus import StreamBus

    _install_preparation(material, monkeypatch)
    actual_prepare = lessons.prepare_lesson
    automatic = AsyncMock(side_effect=lessons.LessonUnavailable("Initial coverage incomplete"))
    monkeypatch.setattr(lessons, "prepare_lesson", automatic)
    monkeypatch.setattr("deeptutor.learning.storage.LearningStore", lambda: material.store)
    monkeypatch.setattr(
        "deeptutor.capabilities.mastery.tools._new_service", lambda: LearningService(material.store)
    )
    monkeypatch.setattr("deeptutor.services.llm.config.get_llm_config", lambda: material.config)
    pipeline = MasteryLoopPipeline(language="en")
    pipeline.llm_config = material.config
    context = UnifiedContext(user_message="Continue teaching", metadata={"mastery_path_id": "path"})
    messages = [{"role": "user", "content": context.user_message}]
    stream = StreamBus()
    assert await pipeline.prepare_model_request(context, stream, messages) == []
    assert "not prepared" in messages[-1]["content"]
    automatic.assert_not_awaited()
    before = material.store.load("path").model_dump()
    with pytest.raises(MasteryInteractionError):
        LearningService(material.store).register_question(
            "path",
            PendingQuestion(
                question_id="unsupported", knowledge_point_id="kp", expected_answer="lipids"
            ),
        )
    assert material.store.load("path").model_dump() == before
    failed = await MasteryPrepareLessonTool().execute(
        knowledge_point_id="kp", _mastery_path_id="path"
    )
    assert not failed.success and "Initial coverage incomplete" in failed.content
    assert await pipeline.prepare_model_request(context, stream, messages) == []
    assert automatic.await_count == 1  # The explicit tool attempt, not the hook.
    monkeypatch.setattr(lessons, "prepare_lesson", actual_prepare)
    prepared = await MasteryPrepareLessonTool().execute(
        knowledge_point_id="kp", _mastery_path_id="path"
    )
    assert prepared.success and "VERIFIED ACTIVE LESSON" in prepared.content
    assert await pipeline.prepare_model_request(context, stream, messages)
    assert automatic.await_count == 1
    assert len([m for m in messages if m.get("_lesson_packet")]) == 1
    assert "VERIFIED ACTIVE LESSON" in messages[-1]["content"]
    assert not material.store.load("path").mastery_levels


@pytest.mark.asyncio
@pytest.mark.parametrize("language, expected", [("en", "Finding sources"), ("zh", "查找资料")])
async def test_explicit_preparation_reports_localized_stages_on_the_owned_stream(
    material, monkeypatch, language, expected
):
    from deeptutor.capabilities.mastery.tools import MasteryPrepareLessonTool
    from deeptutor.runtime.stream_bus import StreamBus, register_bus, unregister_bus

    _install_preparation(material, monkeypatch)
    monkeypatch.setattr(
        "deeptutor.capabilities.mastery.tools._new_service", lambda: LearningService(material.store)
    )
    monkeypatch.setattr("deeptutor.services.llm.config.get_llm_config", lambda: material.config)
    stream = StreamBus()
    register_bus("preparing", stream)
    try:
        result = await MasteryPrepareLessonTool().execute(
            _mastery_path_id="path",
            knowledge_point_id="kp",
            _turn_id="preparing",
            _language=language,
        )
        await stream.close()
        events = [event async for event in stream.subscribe()]
        assert result.success, result.content
        assert any(expected in event.content for event in events)
        assert not any(event.type.value == "content" for event in events)
    finally:
        unregister_bus("preparing")


@pytest.fixture
def material(tmp_path, monkeypatch):
    raw = tmp_path / "kb" / "raw"
    raw.mkdir(parents=True)
    path = raw / "lesson.pdf"
    pdf = pymupdf.open()
    for number in range(72):
        page = pdf.new_page(width=300, height=200)
        page.insert_text(
            (12, 20),
            "Membrane lipids form a bilayer." if number == 70 else f"Unrelated section {number}.",
        )
        if number == 70:
            page.draw_rect(pymupdf.Rect(20, 50, 100, 130), color=(1, 0, 0), fill=(1, 0, 0))
            page.draw_circle(pymupdf.Point(230, 90), 32, color=(0, 0, 1), fill=(0, 0, 1))
    pdf.save(path)
    pdf.close()
    parsed = SimpleNamespace(
        blocks=[],
        markdown="Unlocated parser summary",
        engine="markitdown",
        parser_signature="test-v1",
    )
    documents = build_pdf_documents(path, parsed, raw.parent)
    storage = raw.parent / "version-1"
    storage.mkdir()
    persist_page_catalog(documents, storage)

    def resolve(kb, key):
        target = (raw / key).resolve()
        return (
            target
            if kb == "selected" and target.is_relative_to(raw.resolve()) and target.is_file()
            else None
        )

    monkeypatch.setattr(
        "deeptutor.multi_user.knowledge_access.resolve_kb_document_root",
        lambda kb: raw if kb == "selected" else None,
    )
    monkeypatch.setattr("deeptutor.multi_user.knowledge_access.resolve_kb_document_path", resolve)
    monkeypatch.setattr(
        "deeptutor.multi_user.knowledge_access.resolve_for_rag",
        lambda kb: (
            SimpleNamespace(base_dir=raw.parent.parent, name="kb") if kb == "selected" else None
        ),
    )
    from deeptutor.services.workspace.knowledge import learning_source_kbs

    def resolve_learning_kb(kb, **_):
        if kb == "selected" and kb in learning_source_kbs.get():
            return SimpleNamespace(base_dir=raw.parent.parent, name="kb")
        return None

    monkeypatch.setattr("deeptutor.multi_user.knowledge_access.resolve_kb", resolve_learning_kb)
    monkeypatch.setattr(
        "deeptutor.services.rag.embedding_signature.signature_from_embedding_config", lambda: None
    )
    monkeypatch.setattr(
        "deeptutor.services.rag.index_versioning.resolve_storage_dir_for_read",
        lambda *args: storage,
    )
    monkeypatch.setattr("deeptutor.services.llm.capabilities.supports_vision", lambda *args: True)
    store = LearningStore(tmp_path / "learning")
    progress = LearningProgress(
        book_id="path",
        modules=[
            LearningModule(
                id="m",
                name="Cells",
                order=0,
                knowledge_points=[
                    KnowledgePoint(
                        id="kp",
                        name="Sejthártya szerkezete",
                        type="memory",
                        module_id="m",
                        topic_source_ids=["s"],
                    )
                ],
            )
        ],
    )
    store.save(progress)
    store.put_topic(
        TopicMetadata(path_id="path"),
        [
            TopicSource(
                id="s",
                kind=TopicSourceKind.FILE,
                label="Lesson",
                source_id="lesson.pdf",
                metadata={"kb_name": "selected", "path": "lesson.pdf"},
            )
        ],
    )
    ref = SourceRef(
        kb_ref="selected",
        document_key="lesson.pdf",
        source_digest=source_digest(path),
        page_index=70,
    )
    return SimpleNamespace(
        path=path,
        raw=raw,
        documents=documents,
        storage=storage,
        store=store,
        ref=ref,
        config=SimpleNamespace(model="vision-test", binding="openai"),
    )


def test_source_guard_rejects_recording_unprepared_teaching(material, monkeypatch):
    from deeptutor.capabilities.mastery import tools

    monkeypatch.setattr(tools, "_new_service", lambda: LearningService(material.store))
    before = material.store.load("path").model_dump()
    result = asyncio.run(
        tools.MasteryNoteExplainedTool().execute(
            _mastery_path_id="path", knowledge_point_id="kp", summary="A proposed explanation"
        )
    )
    assert not result.success
    assert material.store.load("path").model_dump() == before


def test_source_guard_records_only_partial_coverage_and_rechecks_access(material, monkeypatch):
    from deeptutor.capabilities.mastery import tools

    _install_preparation(material, monkeypatch, rankings=[_partial_selection()])
    asyncio.run(lessons.prepare_lesson(material.store, "path", "kp", material.config))
    monkeypatch.setattr(tools, "_new_service", lambda: LearningService(material.store))
    from deeptutor.runtime.stream_bus import StreamBus

    explanation = "The membrane's bilayer forms the supported boundary around the cell."
    bus = StreamBus(assign_seq=True)
    asyncio.run(bus.content(explanation, source="mastery_path", stage="responding"))
    teaching = {
        "_session_id": "session",
        "_turn_id": "turn",
        "explanation_quote": explanation,
        "_teaching_delivery": lambda: {
            "path_id": "path",
            "session_id": "session",
            "turn_id": "turn",
            "segments": bus.public_content_snapshot(source="mastery_path", stage="responding"),
        },
    }
    result = asyncio.run(
        tools.MasteryNoteExplainedTool().execute(
            _mastery_path_id="path",
            knowledge_point_id="kp",
            summary="Only the supported bilayer slice",
            **teaching,
        )
    )
    assert result.success, result.content
    progress = material.store.load("path")
    assert progress.explained_objectives["kp"]["coverage"] == "partial"
    assert (
        not progress.mastery_levels
        and not progress.quiz_attempts
        and not progress.learning_evidence
    )
    before = progress.model_dump()
    monkeypatch.setattr("deeptutor.multi_user.knowledge_access.resolve_for_rag", lambda _: None)
    denied = asyncio.run(
        tools.MasteryNoteExplainedTool().execute(
            _mastery_path_id="path",
            knowledge_point_id="kp",
            summary="An unsupported later claim",
            **teaching,
        )
    )
    assert not denied.success
    assert material.store.load("path").model_dump() == before


def test_physical_pages_beyond_64_and_unlocated_text_preserved(material):
    pages = [d for d in material.documents if "page_index" in d.metadata]
    assert len(pages) == 72
    assert pages[70].metadata["page_index"] == 70
    assert pages[70].metadata["page"] == 71
    assert "bilayer" in pages[70].text
    assert material.documents[-1].metadata["page_status"] == "unlocated"
    assert "Unlocated parser summary" in material.documents[-1].text
    pixels = pymupdf.Pixmap(render_source_page(material.ref))
    assert pixels.width <= 2400 and pixels.width * pixels.height < 3_910_000


def test_text_only_objectives_keep_existing_route_and_old_pdf_question_is_rejected(material):
    material.path.unlink()
    (material.raw / "notes.txt").write_text("Text-only lesson", encoding="utf-8")
    progress = material.store.load("path")
    progress.source_grounded = True  # A different objective can have PDF evidence.
    material.store.put_topic(
        TopicMetadata(path_id="path"),
        [TopicSource(id="s", kind="knowledge_base", label="Text", source_id="selected")],
    )
    topic = material.store.get_topic("path")
    assert lessons.selected_scope(topic, progress, "kp") == {}
    lessons.validate_evidence(material.store, progress, "kp", {})
    with pytest.raises(lessons.LessonUnavailable, match="changed"):
        lessons.validate_evidence(material.store, progress, "kp", {"status": "ready"})


def test_every_selected_page_reaches_the_tutor_and_payload_is_bounded(material, monkeypatch):
    sources = [
        {"ref": material.ref.model_copy(update={"page_index": n}).model_dump()}
        for n in (68, 69, 70)
    ]
    message = lessons.image_message(sources)
    assert sum(p.get("type") == "image_url" for p in message["content"]) == 3
    monkeypatch.setattr(lessons, "render_source_page", lambda ref: b"x" * (5 * 1024 * 1024))
    with pytest.raises(lessons.LessonUnavailable, match="budget"):
        lessons.image_message(sources)


@pytest.mark.parametrize("crop", [(0, 0, 0, 1), (-1, 0, 1, 1), (0, 0, float("nan"), 1)])
def test_invalid_crops_rejected(material, crop):
    with pytest.raises(SourcePageError):
        render_source_page(material.ref.model_copy(update={"crop": crop}))


def test_rotated_page_and_safe_path_and_changed_source(material):
    pdf = pymupdf.open(material.path)
    pdf[70].set_rotation(90)
    pdf.saveIncr()
    pdf.close()
    ref = material.ref.model_copy(
        update={"source_digest": source_digest(material.path), "crop": (0, 0, 0.5, 1)}
    )
    assert render_source_page(ref)
    import numpy as np

    top = ref.model_copy(update={"crop": (0, 0, 1, 0.5)})
    pixmap = pymupdf.Pixmap(render_source_page(top))
    assert pixmap.width / pixmap.height == pytest.approx(4 / 3, rel=0.002)
    pixels = np.frombuffer(pixmap.samples, dtype=np.uint8).reshape(
        pixmap.height, pixmap.width, pixmap.n
    )
    red = (pixels[:, :, 0] > 180) & (pixels[:, :, 1] < 80) & (pixels[:, :, 2] < 80)
    blue = (pixels[:, :, 2] > 180) & (pixels[:, :, 0] < 80) & (pixels[:, :, 1] < 80)
    assert red.mean() > 0.02 and blue.mean() < 0.001
    for changed in [
        material.ref,
        ref.model_copy(update={"document_key": "../../outside.pdf"}),
        ref.model_copy(update={"page_index": 500}),
        ref.model_copy(update={"kb_ref": "unselected"}),
    ]:
        with pytest.raises(SourcePageError):
            render_source_page(changed)


@pytest.mark.parametrize("faiss", [False, True])
def test_hybrid_search_is_pre_scoped_without_reembedding(faiss, monkeypatch):
    from deeptutor.services.rag.pipelines.llamaindex.retrievers import (
        _scoped_corpus,
        retrieve_scoped_nodes,
    )
    from deeptutor.services.rag.pipelines.llamaindex.vector_store import (
        faiss_available,
        storage_context_for_nodes,
    )

    if faiss and not faiss_available():
        pytest.skip("Optional FAISS is not installed")
    embed = MockEmbedding(embed_dim=4)
    wanted = TextNode(
        id_="wanted",
        text="Membrane lipids form a bilayer.",
        embedding=[1.0, 0.0, 0.0, 0.0],
        metadata={"document_key": "wanted.pdf", "page_status": "searchable"},
    )
    wrong = TextNode(
        id_="wrong",
        text="Membrane membrane membrane lipids bilayer.",
        embedding=[0.0, 1.0, 0.0, 0.0],
        metadata={"document_key": "wrong.pdf", "page_status": "searchable"},
    )
    nodes = [wanted, wrong]
    index = VectorStoreIndex(
        nodes=nodes,
        embed_model=embed,
        storage_context=storage_context_for_nodes(nodes) if faiss else None,
    )
    # KeyvalDocumentStore.docs deserializes the entire corpus on each access.
    # Inspect the real scoped-index call, not a fake retrieval implementation.
    store_type = type(index.docstore)
    original_docs = store_type.docs
    reads = []

    def counted_docs(store):
        if store is index.docstore:
            reads.append(1)
        return original_docs.__get__(store, store_type)

    monkeypatch.setattr(store_type, "docs", property(counted_docs))
    scoped = _scoped_corpus(index, ("wanted.pdf",), "").index
    assert len(reads) == 1
    assert set(scoped.docstore.docs) == {"wanted"}
    hits = retrieve_scoped_nodes(index, "membrane bilayer", ["wanted.pdf"], top_k=8)
    assert [h.node.node_id for h in hits] == ["wanted"]
    assert retrieve_scoped_nodes(index, "membrane", ["missing.pdf"]) == []


def _install_preparation(
    material, monkeypatch, *, bad_quote=False, vision_responses=None, rankings=None
):
    calls = []
    vision_responses = list(vision_responses or [])
    rankings = list(rankings or [])
    material.search_queries = []

    async def search(self, query, kb_name, **kwargs):
        assert kwargs["document_keys"] == ["lesson.pdf"]
        material.search_queries.append(query)
        doc = material.documents[70]
        return {"sources": [{**doc.metadata, "chunk_id": "n70", "evidence_text": doc.text}]}

    async def ask(config, instruction, payload, images=None):
        calls.append((payload, images))
        if instruction.startswith('Return JSON {"queries"'):
            return {"queries": ["sejthártya", "membrane lipid bilayer"]}
        if "selected" in instruction:
            if rankings:
                return rankings.pop(0)
            return {
                "sufficient": True,
                "selected": [
                    {
                        "id": "c0",
                        "quote": "invented answer" if bad_quote else "lipids form a bilayer",
                        "reason": "Membrane structure",
                        "neighbor": 0,
                    }
                ],
            }
        assert sum(p.get("type") == "image_url" for p in images) == len(payload["sources"])
        assert any(
            p.get("image_url", {})
            .get("url", "")
            .startswith(("data:image/jpeg;base64,", "data:image/png;base64,"))
            for p in images
        )
        if vision_responses:
            return vision_responses.pop(0)
        return {
            "usable": True,
            "observations": "Red square left, blue circle right.",
            "limitations": "Synthetic diagram.",
        }

    monkeypatch.setattr(
        "deeptutor.services.rag.pipelines.llamaindex.pipeline.LlamaIndexPipeline.search", search
    )
    monkeypatch.setattr(lessons, "_ask", ask)
    return calls


def test_auto_lesson_cache_and_server_side_question_snapshot(material, monkeypatch):
    calls = _install_preparation(material, monkeypatch)
    evidence = asyncio.run(lessons.prepare_lesson(material.store, "path", "kp", material.config))
    assert evidence["status"] == "ready" and evidence["sources"][0]["ref"]["page_index"] == 70
    assert len(calls) == 3
    cached = asyncio.run(lessons.prepare_lesson(material.store, "path", "kp", material.config))
    assert cached["id"] == evidence["id"] and len(calls) == 3
    service = LearningService(material.store)
    progress, interaction, _ = service.register_question(
        "path",
        PendingQuestion(
            question_id="q",
            knowledge_point_id="kp",
            module_id="m",
            prompt="What forms a bilayer?",
            expected_answer="lipids",
        ),
    )
    assert interaction.question.source_evidence["id"] == evidence["id"]
    from deeptutor.learning.pending import public_pending_question

    card = json.dumps(public_pending_question(interaction.question).to_dict())
    assert "source_evidence" not in card and "expected_answer" not in card
    assert "base64" not in json.dumps(progress.model_dump())
    graded, _, _ = service.grade_interaction("path", question_id="q", answer="lipids")
    assert len(graded.quiz_attempts) == 1


def test_selector_uses_the_actual_module_learning_purpose(material, monkeypatch):
    from deeptutor.learning.models import LearnerProfile

    calls = _install_preparation(material, monkeypatch)
    progress = material.store.load("path")
    progress.modules[0].objective = "Identify the major components in introductory examples."
    progress.learner_profile = LearnerProfile(
        target_level="Introductory course, not research-level mechanisms"
    )
    material.store.save(progress)
    asyncio.run(lessons.prepare_lesson(material.store, "path", "kp", material.config))
    selector_payload = calls[1][0]
    assert selector_payload["purpose"] == progress.modules[0].objective
    assert selector_payload["module"] == "Cells"
    assert selector_payload["target_level"] == progress.learner_profile.target_level
    assert "course_goal" in selector_payload


@pytest.mark.parametrize("field", ["course_goal", "target_level"])
def test_changed_course_intent_reprepares_without_erasing_answer_evidence(
    material, monkeypatch, field
):
    calls = _install_preparation(material, monkeypatch)
    old = asyncio.run(lessons.prepare_lesson(material.store, "path", "kp", material.config))
    service = LearningService(material.store)
    service.register_question(
        "path", PendingQuestion(question_id="q", knowledge_point_id="kp", expected_answer="lipids")
    )
    if field == "course_goal":
        topic = material.store.get_topic("path")
        topic.metadata.goal = "Explain membrane transport for a graduate course."
        material.store.put_topic(topic.metadata, topic.sources)
    else:
        progress = material.store.load("path")
        progress.learner_profile = LearnerProfile(
            target_level="Graduate mechanisms, not introductory names"
        )
        material.store.save(progress)
    progress = material.store.load("path")
    assert lessons.cached_lesson(material.store, progress, "kp", material.config) is None
    fresh = asyncio.run(lessons.prepare_lesson(material.store, "path", "kp", material.config))
    assert fresh["id"] != old["id"] and len(calls) == 6
    assert calls[4][0][field]
    # Changed teaching intent does not change a previously verified factual key.
    graded, _, _ = service.grade_interaction("path", question_id="q", answer="lipids")
    assert len(graded.quiz_attempts) == 1 and graded.quiz_attempts[0].is_correct


def test_pacing_feedback_keeps_valid_lesson_without_paid_repreparation(material, monkeypatch):
    calls = _install_preparation(material, monkeypatch)
    old = asyncio.run(lessons.prepare_lesson(material.store, "path", "kp", material.config))
    progress = material.store.load("path")
    progress.learner_profile = LearnerProfile(preferences="Give shorter explanations")
    material.store.save(progress)
    current = asyncio.run(lessons.prepare_lesson(material.store, "path", "kp", material.config))
    assert current["id"] == old["id"] and len(calls) == 3


@pytest.mark.parametrize("field", ["course_goal", "target_level"])
def test_course_intent_change_during_preparation_cannot_publish_stale_packet(
    material, monkeypatch, field
):
    _install_preparation(material, monkeypatch)
    ask = lessons._ask

    async def change_during_selection(*args, **kwargs):
        result = await ask(*args, **kwargs)
        if field == "course_goal":
            topic = material.store.get_topic("path")
            topic.metadata.goal = "Changed course requirements"
            material.store.put_topic(topic.metadata, topic.sources)
        else:
            progress = material.store.load("path")
            progress.learner_profile = LearnerProfile(target_level="Changed intended level")
            material.store.save(progress)
        return result

    monkeypatch.setattr(lessons, "_ask", change_during_selection)
    with pytest.raises(lessons.LessonUnavailable, match="changed"):
        asyncio.run(lessons.prepare_lesson(material.store, "path", "kp", material.config))
    assert not material.store.load("path").lesson_evidence


@pytest.mark.asyncio
async def test_cached_lesson_reports_revoked_access_without_repeating_preparation(
    material, monkeypatch
):
    from deeptutor.capabilities.mastery.pipeline import MasteryLoopPipeline
    from deeptutor.core.context import UnifiedContext
    from deeptutor.runtime.stream_bus import StreamBus

    calls = _install_preparation(material, monkeypatch)
    await lessons.prepare_lesson(material.store, "path", "kp", material.config)
    monkeypatch.setattr("deeptutor.learning.storage.LearningStore", lambda: material.store)
    monkeypatch.setattr(
        "deeptutor.multi_user.knowledge_access.resolve_kb_document_path", lambda *_args: None
    )
    pipeline = MasteryLoopPipeline(language="en")
    pipeline.llm_config = material.config
    context = UnifiedContext(user_message="Continue", metadata={"mastery_path_id": "path"})
    messages = [{"role": "user", "content": context.user_message}]
    for _ in range(2):
        assert await pipeline.prepare_model_request(context, StreamBus(), messages) == []
    assert "access was revoked" in messages[-1]["content"]
    assert "not prepared for this request" not in messages[-1]["content"]
    assert pipeline._lesson_pixels is None and len(calls) == 3


@pytest.mark.parametrize("count", [4, 7])
def test_broad_objective_can_use_more_pages_but_remains_bounded(material, monkeypatch, count):
    _install_preparation(material, monkeypatch)

    async def search(self, query, kb_name, **kwargs):
        return {
            "sources": [
                {**d.metadata, "chunk_id": f"n{i}", "evidence_text": d.text}
                for i, d in enumerate(material.documents[10 : 10 + count])
            ]
        }

    batches = []

    async def ask(config, instruction, payload, images=None):
        if instruction.startswith('Return JSON {"queries"'):
            return {"queries": ["cells"]}
        if "selected" in instruction:
            assert "smallest sufficient set" in instruction
            return {
                "sufficient": True,
                "selected": [
                    {
                        "id": f"c{i}",
                        "quote": f"Unrelated section {i + 10}.",
                        "reason": "Part of objective",
                        # The top pick's context-only neighbour goes first over the cap.
                        "neighbor": -1 if i == 0 else 0,
                    }
                    for i in range(count)
                ],
            }
        batches.append(len(payload["sources"]))
        return {"usable": True, "observations": "Verified page", "limitations": ""}

    monkeypatch.setattr(
        "deeptutor.services.rag.pipelines.llamaindex.pipeline.LlamaIndexPipeline.search", search
    )
    monkeypatch.setattr(lessons, "_ask", ask)
    evidence = asyncio.run(lessons.prepare_lesson(material.store, "path", "kp", material.config))
    # An over-long selection keeps the model's top-ranked pages within the cap.
    kept = min(count + 1, lessons.MAX_LESSON_PAGES)
    assert len(evidence["sources"]) == kept
    assert all(source["quote"] for source in evidence["sources"]) == (count >= kept)
    assert batches == [2] * (kept // 2) + [1] * (kept % 2)


@pytest.mark.parametrize("action", ["neighbor", "crop", "search"])
def test_one_targeted_repair_is_verified_and_cached(material, monkeypatch, action):
    repair = {
        "action": action,
        "reason": "Required figure detail needs inspection.",
        "source_index": 0,
        "offset": 1,
        "crop": [0.05, 0.2, 0.5, 0.75],
        "query": "membrane diagram structure detail",
    }
    calls = _install_preparation(
        material,
        monkeypatch,
        vision_responses=[
            {"usable": False, "limitations": "Missing figure detail", "repair": repair}
        ],
    )
    evidence = asyncio.run(lessons.prepare_lesson(material.store, "path", "kp", material.config))
    assert evidence["status"] == "ready" and evidence["repair"]["action"] == action
    assert len(calls) == (5 if action == "search" else 4)
    if action == "search":
        assert material.search_queries[-1] == repair["query"]
        assert calls[-2][0]["previous_gap"] == "Missing figure detail"
    else:
        assert len(evidence["sources"]) == 2
        original, added = evidence["sources"]
        assert original["ref"]["page_index"] == 70 and original["ref"]["crop"] is None
        assert added["ref"]["page_index"] == (71 if action == "neighbor" else 70)
        assert bool(added["ref"]["crop"]) == (action == "crop")
    assert "base64" not in json.dumps(evidence)
    cached = asyncio.run(lessons.prepare_lesson(material.store, "path", "kp", material.config))
    assert cached["id"] == evidence["id"] and len(calls) == (5 if action == "search" else 4)
    assert not material.store.load("path").mastery_levels


def test_text_coverage_gap_gets_one_targeted_search(material, monkeypatch):
    calls = _install_preparation(
        material,
        monkeypatch,
        rankings=[
            {
                "sufficient": False,
                "missing": "A figure explanation is needed.",
                "repair": {
                    "action": "search",
                    "query": "bilayer figure explanation",
                    "reason": "Missing explanatory passage.",
                },
            }
        ],
    )
    evidence = asyncio.run(lessons.prepare_lesson(material.store, "path", "kp", material.config))
    assert evidence["repair"]["action"] == "search" and len(calls) == 4
    assert material.search_queries[-1] == "bilayer figure explanation"


def _partial_selection(*, repair=False):
    ranking = {
        "sufficient": False,
        "missing": "One later mechanism is not covered.",
        "selected": [
            {
                "id": "c0",
                "quote": "lipids form a bilayer",
                "reason": "Bilayer structure",
                "neighbor": 0,
            }
        ],
    }
    if repair:
        ranking["repair"] = {
            "action": "search",
            "query": "later membrane mechanism",
            "reason": "Find the missing mechanism.",
        }
    return ranking


def test_useful_partial_lesson_is_cached_but_not_assessment_permission(material, monkeypatch):
    calls = _install_preparation(material, monkeypatch, rankings=[_partial_selection()])
    evidence = asyncio.run(lessons.prepare_lesson(material.store, "path", "kp", material.config))
    assert evidence["status"] == "ready" and not evidence["coverage"]["complete"]
    assert evidence["coverage"]["scope"] == "objective"
    assert "later mechanism" in evidence["coverage"]["missing"]
    assert evidence["sources"] and evidence["model_observations"]
    progress = material.store.load("path")
    assert (
        lessons.cached_lesson(material.store, progress, "kp", material.config)["id"]
        == evidence["id"]
    )
    lessons.validate_evidence(material.store, progress, "kp", evidence, allow_partial=True)
    with pytest.raises(lessons.LessonUnavailable, match="assessment"):
        lessons.question_snapshot(material.store, progress, "kp")
    cached = asyncio.run(lessons.prepare_lesson(material.store, "path", "kp", material.config))
    assert cached["id"] == evidence["id"] and len(calls) == 3
    assert not progress.mastery_levels and not progress.quiz_attempts


def test_incomplete_objective_packet_does_not_suggest_focusless_repreparation(
    material, monkeypatch
):
    _install_preparation(material, monkeypatch, rankings=[_partial_selection()])
    evidence = asyncio.run(lessons.prepare_lesson(material.store, "path", "kp", material.config))
    assert evidence["coverage"]["scope"] == "objective"
    assert evidence["coverage"]["complete"] is False

    with pytest.raises(lessons.LessonUnavailable, match="assessment") as exc:
        lessons.question_snapshot(material.store, material.store.load("path"), "kp")

    message = str(exc.value)
    assert "without a focus" not in message
    assert "later mechanism" in message


def test_final_repair_gap_preserves_already_inspected_useful_sources(material, monkeypatch):
    calls = _install_preparation(
        material, monkeypatch, rankings=[_partial_selection(repair=True), _partial_selection()]
    )
    evidence = asyncio.run(lessons.prepare_lesson(material.store, "path", "kp", material.config))
    assert evidence["status"] == "ready" and not evidence["coverage"]["complete"]
    assert evidence["repair"]["action"] == "search"
    assert len(material.search_queries) == 3
    assert len(calls) <= 5
    assert evidence["sources"][0]["ref"]["page_index"] == 70


@pytest.mark.parametrize("changed_support", [False, True])
def test_repair_reuses_only_identical_successful_inspection(material, monkeypatch, changed_support):
    repaired = _partial_selection()
    if changed_support:
        repaired["selected"][0]["reason"] = "A different relationship needs inspection"
    calls = _install_preparation(
        material, monkeypatch, rankings=[_partial_selection(repair=True), repaired]
    )
    evidence = asyncio.run(lessons.prepare_lesson(material.store, "path", "kp", material.config))
    pixel_calls = [payload for payload, images in calls if images]
    assert len(pixel_calls) == (2 if changed_support else 1)
    assert evidence["sources"] and evidence["model_observations"]
    assert not evidence["coverage"]["complete"]


def test_focus_and_current_request_reach_preparation_without_extra_cache_calls(
    material, monkeypatch
):
    calls = _install_preparation(material, monkeypatch)
    first = asyncio.run(
        lessons.prepare_lesson(
            material.store,
            "path",
            "kp",
            material.config,
            focus="Show two existing practice items",
            learner_request="Use my question bank first",
        )
    )
    assert all(call[0].get("focus") == "Show two existing practice items" for call in calls)
    assert all(call[0].get("learner_request") == "Use my question bank first" for call in calls)
    assert first["coverage"]["scope"] == "focus" and first["coverage"]["complete"]
    count = len(calls)
    reused = asyncio.run(
        lessons.prepare_lesson(
            material.store,
            "path",
            "kp",
            material.config,
            focus="Show two existing practice items",
            learner_request="Please continue",
        )
    )
    assert reused["id"] == first["id"] and len(calls) == count
    changed = asyncio.run(
        lessons.prepare_lesson(
            material.store, "path", "kp", material.config, focus="Teach bilayer structure"
        )
    )
    assert len(calls) == count + 3 and changed["id"] != first["id"]


@pytest.mark.parametrize(
    "kwargs",
    [
        {"focus": 42},
        {"focus": "x" * 801},
        {"learner_request": []},
        {"learner_request": "x" * 4001},
        {"refresh": "yes"},
    ],
)
def test_preparation_context_is_bounded_and_validated(material, monkeypatch, kwargs):
    calls = _install_preparation(material, monkeypatch)
    with pytest.raises(lessons.LessonUnavailable):
        asyncio.run(lessons.prepare_lesson(material.store, "path", "kp", material.config, **kwargs))
    assert not calls and not material.store.load("path").lesson_evidence


def test_explicit_refresh_changes_identity_when_original_pixels_change(material, monkeypatch):
    _install_preparation(material, monkeypatch)
    first = asyncio.run(lessons.prepare_lesson(material.store, "path", "kp", material.config))
    _install_preparation(
        material,
        monkeypatch,
        rankings=[
            {
                "sufficient": True,
                "selected": [
                    {
                        "id": "c0",
                        "quote": "lipids form a bilayer",
                        "reason": "Neighbor context",
                        "neighbor": -1,
                    }
                ],
            }
        ],
    )
    refreshed = asyncio.run(
        lessons.prepare_lesson(material.store, "path", "kp", material.config, refresh=True)
    )
    assert refreshed["id"] != first["id"]
    assert len(refreshed["sources"]) == 2


def test_partial_fallback_never_accepts_a_fabricated_quote(material, monkeypatch):
    invalid = _partial_selection()
    invalid["selected"][0]["quote"] = "invented scientific fact"
    _install_preparation(material, monkeypatch, rankings=[_partial_selection(repair=True), invalid])
    with pytest.raises(lessons.LessonUnavailable, match="quotation"):
        asyncio.run(lessons.prepare_lesson(material.store, "path", "kp", material.config))
    assert not material.store.load("path").lesson_evidence


def test_unusable_first_batch_does_not_hide_later_readable_page(material, monkeypatch):
    _install_preparation(
        material,
        monkeypatch,
        rankings=[
            {
                "sufficient": True,
                "selected": [
                    {"id": f"c{i}", "quote": quote, "reason": "Located page", "neighbor": 0}
                    for i, quote in enumerate(
                        ["Unrelated section 68", "Unrelated section 69", "lipids form a bilayer"]
                    )
                ],
            }
        ],
        vision_responses=[
            {"usable": False, "limitations": "First pages do not support the requested detail."},
            {"usable": True, "observations": "Lipids form a bilayer.", "limitations": ""},
        ],
    )

    async def search(self, query, kb_name, **kwargs):
        return {
            "sources": [
                {
                    **material.documents[n].metadata,
                    "chunk_id": f"n{n}",
                    "evidence_text": material.documents[n].text,
                }
                for n in (68, 69, 70)
            ]
        }

    monkeypatch.setattr(
        "deeptutor.services.rag.pipelines.llamaindex.pipeline.LlamaIndexPipeline.search", search
    )
    evidence = asyncio.run(lessons.prepare_lesson(material.store, "path", "kp", material.config))
    assert not evidence["coverage"]["complete"]
    assert [entry["ref"]["page_index"] for entry in evidence["sources"]] == [70]
    assert evidence["model_observations"][0]["source_indices"] == [0]
    assert "teach the supported slice now" in lessons.lesson_context(evidence)


def test_page_batches_are_inspected_in_parallel(material, monkeypatch):
    quotes = ["Unrelated section 68", "Unrelated section 69", "lipids form a bilayer"]
    selected = [
        {"id": f"c{i}", "quote": quote, "reason": "Located page", "neighbor": 0}
        for i, quote in enumerate(quotes)
    ]
    _install_preparation(
        material, monkeypatch, rankings=[{"sufficient": True, "selected": selected}]
    )

    async def search(self, query, kb_name, **kwargs):
        return {
            "sources": [
                {
                    **material.documents[n].metadata,
                    "chunk_id": f"n{n}",
                    "evidence_text": material.documents[n].text,
                }
                for n in (68, 69, 70)
            ]
        }

    monkeypatch.setattr(
        "deeptutor.services.rag.pipelines.llamaindex.pipeline.LlamaIndexPipeline.search", search
    )
    answer = lessons._ask
    started = []

    async def ask(config, instruction, payload, images=None):
        if images is None:
            return await answer(config, instruction, payload, images)
        started.append(len(payload["sources"]))
        async with asyncio.timeout(5):
            while len(started) < 2:  # The first batch only returns once the second runs.
                await asyncio.sleep(0)
        return await answer(config, instruction, payload, images)

    monkeypatch.setattr(lessons, "_ask", ask)
    evidence = asyncio.run(lessons.prepare_lesson(material.store, "path", "kp", material.config))
    assert started == [2, 1]
    assert [o["source_indices"] for o in evidence["model_observations"]] == [[0, 1], [2]]


@pytest.mark.parametrize(
    "repair_result", [{"sources": []}, {"error_type": "index_unavailable", "sources": []}]
)
def test_empty_repair_retains_evidence_but_index_error_still_fails(
    material, monkeypatch, repair_result
):
    _install_preparation(material, monkeypatch, rankings=[_partial_selection(repair=True)])

    async def search(self, query, kb_name, **kwargs):
        if query == "later membrane mechanism":
            return repair_result
        doc = material.documents[70]
        return {"sources": [{**doc.metadata, "chunk_id": "n70", "evidence_text": doc.text}]}

    monkeypatch.setattr(
        "deeptutor.services.rag.pipelines.llamaindex.pipeline.LlamaIndexPipeline.search", search
    )
    if repair_result.get("error_type"):
        with pytest.raises(lessons.LessonUnavailable, match="index"):
            asyncio.run(lessons.prepare_lesson(material.store, "path", "kp", material.config))
        assert not material.store.load("path").lesson_evidence
    else:
        evidence = asyncio.run(
            lessons.prepare_lesson(material.store, "path", "kp", material.config)
        )
        assert evidence["status"] == "ready" and not evidence["coverage"]["complete"]
        assert evidence["sources"][0]["ref"]["page_index"] == 70


def test_focused_teaching_packet_cannot_authorize_unrelated_quiz(material, monkeypatch):
    _install_preparation(material, monkeypatch)
    evidence = asyncio.run(
        lessons.prepare_lesson(
            material.store, "path", "kp", material.config, focus="Explain bilayer structure"
        )
    )
    assert evidence["coverage"]["complete"]
    lessons.validate_evidence(
        material.store, material.store.load("path"), "kp", evidence, allow_partial=True
    )
    with pytest.raises(lessons.LessonUnavailable, match="assessment"):
        lessons.question_snapshot(material.store, material.store.load("path"), "kp")


def test_focus_preparation_does_not_invalidate_objective_assessment_packet(material, monkeypatch):
    """A teaching focus must not erase the objective-scoped assessment packet.

    Both packets share the single ``lesson_evidence[kp_id]`` slot, so a later
    focus/teaching preparation used to overwrite the objective-scoped packet
    that CONCEPT/DESIGN assessment needs. ``mastery_assess`` then refused every
    call as an unqualified "teaching slice", and the tutor re-quizzed forever.
    """
    _install_preparation(material, monkeypatch)
    objective = asyncio.run(lessons.prepare_lesson(material.store, "path", "kp", material.config))
    assert objective["coverage"]["scope"] == "objective"
    lessons.question_snapshot(material.store, material.store.load("path"), "kp")

    focused = asyncio.run(
        lessons.prepare_lesson(
            material.store, "path", "kp", material.config, focus="Explain bilayer structure"
        )
    )
    assert focused["coverage"]["scope"] == "focus"
    progress = material.store.load("path")
    assert progress.lesson_evidence["kp"]["coverage"]["scope"] == "focus"

    snapshot = lessons.question_snapshot(material.store, progress, "kp")
    assert snapshot["coverage"]["scope"] == "objective"
    assert snapshot["id"] == objective["id"]
    lessons.validate_evidence(material.store, progress, "kp", snapshot)


def test_mastery_assess_succeeds_after_focus_replaces_the_teaching_packet(material, monkeypatch):
    """The exact #2070 loop: an objective-scoped packet survives a focus prep,
    so ``mastery_assess`` (``assess_qualitative_semantic``) still grades it."""
    from deeptutor.learning import semantic_assessment as semantic

    progress = material.store.load("path")
    progress.modules[0].knowledge_points[0].type = "concept"
    material.store.save(progress)

    _install_preparation(material, monkeypatch)
    asyncio.run(lessons.prepare_lesson(material.store, "path", "kp", material.config))
    focused = asyncio.run(
        lessons.prepare_lesson(
            material.store, "path", "kp", material.config, focus="Explain bilayer structure"
        )
    )
    assert focused["coverage"]["scope"] == "focus"
    assert material.store.load("path").lesson_evidence["kp"]["coverage"]["scope"] == "focus"

    async def judge(_config, items):
        return {
            items[0]["question_id"]: semantic.Verdict(
                result="correct", confidence=0.99, feedback="Clear explanation."
            )
        }

    monkeypatch.setattr(semantic, "judge_answers", judge)
    graded, receipt = asyncio.run(
        LearningService(material.store).assess_qualitative_semantic(
            "path", "kp", learner_answer="Lipids form the bilayer.", config=material.config
        )
    )
    assert receipt["result"] == "correct"
    assert graded.qualitative_mastery["kp"] is True


def test_scope_rejection_names_the_recovery_action(material, monkeypatch):
    """#2848: a focus-scoped packet must tell the tutor how to get gradable evidence.

    Refusing the packet is intended; leaving the tutor to retry the same
    focused preparation forever is not.
    """
    _install_preparation(material, monkeypatch)
    asyncio.run(
        lessons.prepare_lesson(
            material.store, "path", "kp", material.config, focus="Explain bilayer structure"
        )
    )
    with pytest.raises(lessons.LessonUnavailable, match="without a focus") as exc:
        lessons.question_snapshot(material.store, material.store.load("path"), "kp")
    assert "mastery_prepare_lesson" in str(exc.value)


def test_objective_preparation_after_a_refused_assessment_clears_the_gate(material, monkeypatch):
    """The recovery the rejection names is actually available to the tutor."""
    _install_preparation(material, monkeypatch)
    asyncio.run(
        lessons.prepare_lesson(
            material.store, "path", "kp", material.config, focus="Explain bilayer structure"
        )
    )
    with pytest.raises(lessons.LessonUnavailable):
        lessons.question_snapshot(material.store, material.store.load("path"), "kp")

    objective = asyncio.run(lessons.prepare_lesson(material.store, "path", "kp", material.config))
    assert objective["coverage"]["scope"] == "objective"
    snapshot = lessons.question_snapshot(material.store, material.store.load("path"), "kp")
    assert snapshot["id"] == objective["id"]


@pytest.mark.parametrize(
    "repair",
    [
        {"action": "unexpected", "reason": "Missing detail"},
        {"action": "search", "queries": ["x"] * 4, "reason": "Missing detail"},
    ],
)
def test_malformed_repair_does_not_discard_already_verified_material(material, monkeypatch, repair):
    ranking = _partial_selection()
    ranking["repair"] = repair
    _install_preparation(material, monkeypatch, rankings=[ranking])
    evidence = asyncio.run(lessons.prepare_lesson(material.store, "path", "kp", material.config))
    assert evidence["status"] == "ready" and not evidence["coverage"]["complete"]
    assert evidence["sources"]


def test_multiple_missing_facets_use_one_bounded_repair_phase(material, monkeypatch):
    queries = ["glycocalyx functions", "phospholipid synthesis site"]
    calls = _install_preparation(
        material,
        monkeypatch,
        rankings=[
            {
                "sufficient": False,
                "missing": "Two independent details are missing.",
                "repair": {
                    "action": "search",
                    "queries": queries,
                    "reason": "Recover both missing details together.",
                },
            }
        ],
    )
    evidence = asyncio.run(lessons.prepare_lesson(material.store, "path", "kp", material.config))
    assert evidence["status"] == "ready"
    assert material.search_queries[-2:] == queries
    assert len(calls) == 4  # Still one query plan, two selections, one pixel check.


@pytest.mark.parametrize("queries", [[], ["x"] * 4, [123], [" "], ["x" * 401], ["sejthártya"]])
def test_repair_query_budget_is_validated(material, monkeypatch, queries):
    _install_preparation(
        material,
        monkeypatch,
        rankings=[
            {
                "sufficient": False,
                "missing": "A detail is missing.",
                "repair": {"action": "search", "queries": queries, "reason": "Missing detail."},
            }
        ],
    )
    with pytest.raises(lessons.LessonUnavailable, match="bounded retrieval queries"):
        asyncio.run(lessons.prepare_lesson(material.store, "path", "kp", material.config))
    assert not material.store.load("path").lesson_evidence


def test_lesson_selection_keeps_evidence_from_every_generated_query(material, monkeypatch):
    """A broad objective must not lose its third facet before the selector sees it."""
    queries = ["first facet", "second facet", "third facet"]

    async def search(self, query, kb_name, **kwargs):
        start = queries.index(query) * 8
        return {
            "sources": [
                {**doc.metadata, "chunk_id": f"n{i}", "evidence_text": doc.text}
                for i, doc in enumerate(material.documents[start : start + 8], start)
            ]
        }

    async def ask(config, instruction, payload, images=None):
        if instruction.startswith('Return JSON {"queries"'):
            return {"queries": queries}
        if "selected" in instruction:
            by_page = {c["ref"]["page_index"]: c for c in payload["candidates"]}
            assert {0, 8, 16}.issubset(by_page), (
                "Existing third-facet evidence was discarded before verification"
            )
            return {
                "sufficient": True,
                "selected": [
                    {
                        "id": by_page[i]["id"],
                        "quote": f"Unrelated section {i}.",
                        "reason": f"Facet {i}",
                        "neighbor": 0,
                    }
                    for i in (0, 8, 16)
                ],
            }
        return {"usable": True, "observations": "Synthetic evidence", "limitations": ""}

    monkeypatch.setattr(
        "deeptutor.services.rag.pipelines.llamaindex.pipeline.LlamaIndexPipeline.search", search
    )
    monkeypatch.setattr(lessons, "_ask", ask)
    evidence = asyncio.run(lessons.prepare_lesson(material.store, "path", "kp", material.config))
    assert evidence["status"] == "ready"
    assert len(evidence["sources"]) == 3


def test_lesson_selector_reads_page_context_beyond_the_retrieved_chunk(material, monkeypatch):
    _install_preparation(material, monkeypatch)

    async def search(self, query, kb_name, **kwargs):
        doc = material.documents[70]
        return {
            "sources": [{**doc.metadata, "chunk_id": "short", "evidence_text": "Membrane lipids"}]
        }

    monkeypatch.setattr(
        "deeptutor.services.rag.pipelines.llamaindex.pipeline.LlamaIndexPipeline.search", search
    )
    evidence = asyncio.run(lessons.prepare_lesson(material.store, "path", "kp", material.config))
    assert evidence["sources"][0]["quote"] == "lipids form a bilayer"
    assert "Membrane lipids form a bilayer." in evidence["sources"][0]["text"]


def test_page_limit_counts_physical_pages_not_multiple_quotes_from_one_page(material, monkeypatch):
    selected = [
        {"id": "c0", "quote": "lipids form a bilayer", "reason": f"Supported facet {i}"}
        for i in range(7)
    ]
    _install_preparation(
        material, monkeypatch, rankings=[{"sufficient": True, "selected": selected}]
    )
    evidence = asyncio.run(lessons.prepare_lesson(material.store, "path", "kp", material.config))
    assert len(evidence["sources"]) == 1


def test_missing_neighbor_page_is_skipped_not_fatal(material, monkeypatch):
    last = next(d for d in material.documents if d.metadata.get("page_index") == 71)
    _install_preparation(
        material,
        monkeypatch,
        rankings=[
            {
                "sufficient": True,
                "selected": [
                    {
                        "id": "c0",
                        "quote": "Unrelated section 71.",
                        "reason": "Last page",
                        "neighbor": 1,
                    }
                ],
            }
        ],
    )

    async def search(self, query, kb_name, **kwargs):
        return {"sources": [{**last.metadata, "chunk_id": "n71", "evidence_text": last.text}]}

    monkeypatch.setattr(
        "deeptutor.services.rag.pipelines.llamaindex.pipeline.LlamaIndexPipeline.search", search
    )
    evidence = asyncio.run(lessons.prepare_lesson(material.store, "path", "kp", material.config))
    # The document has no page after 71; the chosen page still makes the lesson.
    assert [s["ref"]["page_index"] for s in evidence["sources"]] == [71]


def test_page_enrichment_never_discards_the_hit_near_end_of_a_long_page(material, monkeypatch):
    hit = "Membrane lipids form a bilayer."
    monkeypatch.setattr(
        pymupdf.Page, "get_text", lambda *args, **kwargs: "Unrelated filler. " * 900 + hit
    )
    candidate = {"ref": material.ref.model_dump(), "text": hit}
    enriched = lessons._enrich_pages([candidate])[0]
    assert hit in enriched["text"]
    assert len(enriched["text"]) <= 8000


def test_page_enrichment_retains_long_ocr_text_when_native_text_differs(material, monkeypatch):
    monkeypatch.setattr(pymupdf.Page, "get_text", lambda *args, **kwargs: "Native page text.")
    parsed = "OCR detail. " * 500 + "Important retrieved conclusion."
    candidate = {"ref": material.ref.model_dump(), "text": parsed}
    enriched = lessons._enrich_pages([candidate])[0]
    assert "Important retrieved conclusion." in enriched["text"]
    assert len(enriched["text"]) <= 8000


def test_page_budget_skips_duplicate_chunks_and_preserves_repair_context():
    def candidate(page):
        return {
            "ref": {"kb_ref": "selected", "document_key": "lesson.pdf", "page_index": page},
            "text": f"Page {page}",
        }

    original = [candidate(i) for i in range(12)]
    fresh = [candidate(i) for i in range(20, 28)]
    selected = lessons._balanced_candidates([[original[0]] * 8 + original, fresh])
    assert len(selected) == 12
    assert len({lessons._source_location(c) for c in selected}) == 12
    assert {0, 1, 2, 3, 4, 5, 20, 21, 22, 23, 24, 25} == {c["ref"]["page_index"] for c in selected}
    assert [c["id"] for c in selected] == [f"c{i}" for i in range(12)]


def test_repair_retains_useful_pages_selected_near_end_of_initial_candidates():
    def candidate(page):
        return {
            "id": f"c{page}",
            "ref": {"kb_ref": "selected", "document_key": "lesson.pdf", "page_index": page},
            "text": f"Page {page}",
        }

    original = [candidate(i) for i in range(12)]
    fresh = [candidate(i) for i in range(20, 28)]
    ranking = {"sufficient": False, "selected": [{"id": f"c{i}"} for i in (6, 6, 6, 4, 4, 1, 1, 8)]}
    selected = lessons._repair_candidates(original, fresh, ranking)
    assert len(selected) == 12
    assert {6, 4, 1, 8, 20}.issubset({c["ref"]["page_index"] for c in selected})


@pytest.mark.parametrize(
    "language, message", [("en", "one targeted retry"), ("zh", "一次针对性重试")]
)
def test_repair_never_loops_or_publishes_failed_evidence(material, monkeypatch, language, message):
    failure = {
        "usable": False,
        "limitations": "Still unreadable",
        "repair": {
            "action": "crop",
            "source_index": 0,
            "crop": [0.1, 0.1, 0.7, 0.8],
            "reason": "Small labels",
        },
    }
    calls = _install_preparation(material, monkeypatch, vision_responses=[failure, failure])
    with pytest.raises(lessons.LessonUnavailable, match=message):
        asyncio.run(
            lessons.prepare_lesson(material.store, "path", "kp", material.config, language=language)
        )
    assert len(calls) == 4
    assert not material.store.load("path").lesson_evidence


@pytest.mark.parametrize(
    "repair",
    [
        {"action": "crop", "source_index": 2, "crop": [0.1, 0.1, 0.5, 0.5]},
        {"action": "crop", "source_index": 0, "crop": [-0.1, 0, 0.5, 0.5]},
        {"action": "crop", "source_index": 0, "crop": [0, 0, 1, 1]},
        {"action": "neighbor", "source_index": 0, "offset": 5},
        {"action": "neighbor", "source_index": True, "offset": 1},
    ],
)
def test_page_repair_is_bounded_and_source_anchored(material, repair):
    sources = [{"ref": material.ref.model_dump()}]
    with pytest.raises(lessons.LessonUnavailable):
        lessons._repair_page(sources, 0, repair, {"selected": {"pages": []}})


def test_repair_checks_original_with_detail_even_for_second_source(material):
    refs = [material.ref.model_copy(update={"page_index": n}).model_dump() for n in (69, 70)]
    sources = [{"ref": ref} for ref in refs]
    result = lessons._repair_page(
        sources,
        0,
        {
            "action": "crop",
            "source_index": 1,
            "crop": [0.05, 0.2, 0.5, 0.75],
            "reason": "Small label",
        },
        {},
    )
    assert result[0] is sources[1] and result[1]["ref"]["crop"]
    assert result[2] is sources[0]


def test_selection_id_without_quote_preserves_original_evidence(material, monkeypatch):
    calls = _install_preparation(
        material,
        monkeypatch,
        rankings=[{"sufficient": True, "selected": [{"id": "c0", "reason": "Membrane structure"}]}],
    )
    evidence = asyncio.run(lessons.prepare_lesson(material.store, "path", "kp", material.config))
    source = evidence["sources"][0]
    candidate = calls[1][0]["candidates"][0]
    assert source["text"] == candidate["text"]
    assert source["quote"] == candidate["text"][:300]
    assert calls[2][0]["sources"][0]["text"] == candidate["text"]
    assert calls[2][1] and len(calls) == 3


def test_selection_unknown_id_without_quote_is_rejected(material, monkeypatch):
    _install_preparation(
        material,
        monkeypatch,
        rankings=[
            {
                "sufficient": True,
                "selected": [{"id": "not-retrieved", "reason": "Membrane structure"}],
            }
        ],
    )
    with pytest.raises(lessons.LessonUnavailable, match="source ID"):
        asyncio.run(lessons.prepare_lesson(material.store, "path", "kp", material.config))
    assert not material.store.load("path").lesson_evidence


@pytest.mark.parametrize(
    "original,quote",
    [
        ("prefix lipids\n\tform a\u00a0bilayer suffix", "lipids form a bilayer"),
        ("prefix cafe\u0301 membrane suffix", "caf\u00e9 membrane"),
        ("prefix caf\u00e9 membrane suffix", "cafe\u0301 membrane"),
    ],
)
def test_legacy_selection_quote_normalization_preserves_original(original, quote):
    excerpt = lessons._selection_excerpt(original, {"quote": quote})
    assert excerpt in original
    assert excerpt == original[len("prefix ") : -len(" suffix")]


@pytest.mark.parametrize(
    "quote", ["membranes are made of lipids", "LIPIDS form a bilayer", "", "bilayer"]
)
def test_legacy_selection_quote_never_accepts_paraphrase_or_invalid_length(quote):
    with pytest.raises(lessons.LessonUnavailable, match="quotation"):
        lessons._selection_excerpt("Membrane lipids form a bilayer.", {"quote": quote})


def test_unknown_quote_is_not_ready_and_not_mastery(material, monkeypatch):
    _install_preparation(material, monkeypatch, bad_quote=True)
    with pytest.raises(lessons.LessonUnavailable, match="quotation"):
        asyncio.run(lessons.prepare_lesson(material.store, "path", "kp", material.config))
    progress = material.store.load("path")
    assert not progress.lesson_evidence and not progress.mastery_levels
    with pytest.raises(MasteryInteractionError):
        LearningService(material.store).register_question(
            "path",
            PendingQuestion(question_id="unsafe", knowledge_point_id="kp", expected_answer="x"),
        )


@pytest.mark.parametrize("change", ["objective", "source", "index", "selection"])
def test_stale_source_blocks_grading_without_erasing_history(material, monkeypatch, change):
    _install_preparation(material, monkeypatch)
    asyncio.run(lessons.prepare_lesson(material.store, "path", "kp", material.config))
    service = LearningService(material.store)
    service.register_question(
        "path", PendingQuestion(question_id="q", knowledge_point_id="kp", expected_answer="lipids")
    )
    if change == "objective":
        progress = material.store.load("path")
        progress.modules[0].knowledge_points[0].name = "Unrelated objective"
        material.store.save(progress)
    elif change == "source":
        pdf = pymupdf.open(material.path)
        pdf[70].insert_text((20, 185), "Changed after question registration")
        pdf.saveIncr()
        pdf.close()
    elif change == "index":
        # The re-index no longer publishes the page the question cites.
        catalog = json.loads((material.storage / "source_pages.json").read_text())
        catalog["pages"] = [p for p in catalog["pages"] if p.get("page_index") != 70]
        (material.storage / "source_pages.json").write_text(json.dumps(catalog))
    else:
        material.store.put_topic(TopicMetadata(path_id="path"), [])
    before = material.store.load("path").model_dump()
    with pytest.raises(MasteryInteractionError):
        service.grade_interaction("path", question_id="q", answer="lipids")
    after = material.store.load("path").model_dump()
    assert after == before


def _reindex_with_added_document(material, monkeypatch):
    """Publish a new index version whose catalog also covers another document."""
    catalog = json.loads((material.storage / "source_pages.json").read_text())
    added = {**catalog["pages"][0], "document_key": "week-2.pdf", "source_digest": "f" * 64}
    catalog["pages"].append(added)
    storage = material.storage.parent / "version-2"
    storage.mkdir()
    (storage / "source_pages.json").write_text(json.dumps(catalog))
    monkeypatch.setattr(
        "deeptutor.services.rag.index_versioning.resolve_storage_dir_for_read",
        lambda *args: storage,
    )
    return storage


def _whole_kb_topic(material, *, source_id: str = "selected"):
    material.store.put_topic(
        TopicMetadata(path_id="path"),
        [
            TopicSource(
                id="s",
                kind=TopicSourceKind.KNOWLEDGE_BASE,
                label="Course KB",
                source_id=source_id,
            )
        ],
    )


def test_issued_question_survives_reindex_that_keeps_its_cited_pages(material, monkeypatch):
    # #2650: adding material to the KB re-indexes it; a pending card whose
    # cited pages are unchanged must still be gradable, and the answer kept.
    _whole_kb_topic(material)
    _install_preparation(material, monkeypatch)
    asyncio.run(lessons.prepare_lesson(material.store, "path", "kp", material.config))
    service = LearningService(material.store)
    service.register_question(
        "path", PendingQuestion(question_id="q", knowledge_point_id="kp", expected_answer="lipids")
    )
    _reindex_with_added_document(material, monkeypatch)
    progress = material.store.load("path")
    # The prepared lesson and the issued question cite the same unchanged pages.
    lessons.validate_evidence(material.store, progress, "kp", progress.lesson_evidence["kp"])
    progress, interaction, replayed = service.grade_interaction(
        "path", question_id="q", answer="lipids"
    )
    assert not replayed and interaction.result["is_correct"] is True
    assert [a.user_answer for a in progress.quiz_attempts] == ["lipids"]


def test_issued_question_survives_requalified_source_ref(material, monkeypatch):
    # A topic edit can rewrite the same base from `account:kb:<name>` to its
    # bare name (or back). The pending question cites the old spelling even
    # though the selected page is unchanged, so it must stay gradable.
    from deeptutor.multi_user import knowledge_access
    from deeptutor.services.workspace.knowledge import learning_source_kbs

    resource = SimpleNamespace(base_dir=material.raw.parent.parent, name="kb")
    refs = {"selected", "account:kb:selected"}

    def resolve_for_rag(kb):
        return resource if kb in refs else None

    def resolve_kb(kb, **_):
        return resource if kb in refs and kb in learning_source_kbs.get() else None

    def resolve_document(kb, key):
        target = (material.raw / key).resolve()
        return (
            target
            if kb in refs and target.is_relative_to(material.raw.resolve()) and target.is_file()
            else None
        )

    monkeypatch.setattr(knowledge_access, "resolve_for_rag", resolve_for_rag)
    monkeypatch.setattr(knowledge_access, "resolve_kb", resolve_kb)
    monkeypatch.setattr(knowledge_access, "resolve_kb_document_path", resolve_document)

    _whole_kb_topic(material, source_id="account:kb:selected")
    _install_preparation(material, monkeypatch)
    evidence = asyncio.run(lessons.prepare_lesson(material.store, "path", "kp", material.config))
    assert evidence["sources"][0]["ref"]["kb_ref"] == "account:kb:selected"
    service = LearningService(material.store)
    service.register_question(
        "path", PendingQuestion(question_id="q", knowledge_point_id="kp", expected_answer="lipids")
    )
    _whole_kb_topic(material, source_id="selected")
    progress, interaction, replayed = service.grade_interaction(
        "path", question_id="q", answer="lipids"
    )
    assert not replayed and interaction.result["is_correct"] is True
    assert [a.user_answer for a in progress.quiz_attempts] == ["lipids"]


def test_reindexed_changed_cited_page_names_the_recovery_tool(material, monkeypatch):
    _whole_kb_topic(material)
    _install_preparation(material, monkeypatch)
    asyncio.run(lessons.prepare_lesson(material.store, "path", "kp", material.config))
    service = LearningService(material.store)
    service.register_question(
        "path", PendingQuestion(question_id="q", knowledge_point_id="kp", expected_answer="lipids")
    )
    storage = _reindex_with_added_document(material, monkeypatch)
    catalog = json.loads((storage / "source_pages.json").read_text())
    for page in catalog["pages"]:
        if page.get("page_index") == 70 and page["document_key"] == "lesson.pdf":
            page["source_digest"] = "e" * 64
    (storage / "source_pages.json").write_text(json.dumps(catalog))
    progress = material.store.load("path")
    with pytest.raises(lessons.LessonUnavailable, match="index changed"):
        lessons.validate_evidence(material.store, progress, "kp", progress.lesson_evidence["kp"])
    before = progress.model_dump()
    with pytest.raises(MasteryInteractionError, match="mastery_skip_question"):
        service.grade_interaction("path", question_id="q", answer="lipids")
    assert material.store.load("path").model_dump() == before


def test_outline_reorder_keeps_evidence_identity(material):
    progress = material.store.load("path")
    first = lessons.objective_fingerprint(progress, "kp")
    progress.modules.reverse()
    progress.modules[0].order = 99
    assert lessons.objective_fingerprint(progress, "kp") == first


def test_missing_page_catalog_requires_explicit_reindex(material):
    (material.storage / "source_pages.json").unlink()
    with pytest.raises(lessons.LessonUnavailable, match="preparation"):
        lessons.scope_snapshot(material.store.get_topic("path"), material.store.load("path"), "kp")


def test_legacy_whole_kb_lookup_ignores_pdf_extension_case(material):
    from deeptutor.services.rag.source_pages import legacy_page_index

    key = "notes/chapter.PdF"
    (material.raw / "notes").mkdir()
    material.path.rename(material.raw / key)
    sidecar = legacy_page_index(material.raw.parent, material.storage, [key], build=True)
    assert legacy_page_index(material.raw.parent, material.storage, None) == sidecar


@pytest.mark.parametrize("without_stemming_adapter", [False, True])
def test_legacy_sidecar_needs_no_ocr_no_embeddings_and_preserves_vector_index(
    material, monkeypatch, without_stemming_adapter
):
    from deeptutor.services.rag.pipelines.llamaindex.retrievers import retrieve_legacy_pages
    from deeptutor.services.rag.source_pages import legacy_page_index

    if without_stemming_adapter:
        monkeypatch.setattr(
            "deeptutor.services.rag.pipelines.llamaindex.retrievers._import_bm25_retriever",
            lambda: None,
        )
    (material.storage / "docstore.json").write_text("unchanged legacy vectors")
    sidecar = legacy_page_index(material.raw.parent, material.storage, ["lesson.pdf"], build=True)
    hits = retrieve_legacy_pages(sidecar, "membrane lipid bilayer")
    assert hits[0].node.metadata["page_index"] == 70
    assert (material.storage / "docstore.json").read_text() == "unchanged legacy vectors"
    assert legacy_page_index(material.raw.parent, material.storage, ["lesson.pdf"]) == sidecar


def test_preparation_instructions_travel_in_actual_messages(material, monkeypatch):
    async def complete(**kwargs):
        assert kwargs["messages"][0] == {"role": "system", "content": "Return only JSON"}
        assert kwargs["allow_image_fallback"] is False
        return '{"queries":["membrane"]}'

    monkeypatch.setattr("deeptutor.services.llm.factory.complete_with_config", complete)
    assert asyncio.run(
        lessons._ask(material.config, "Return only JSON", {"objective": "membrane"})
    ) == {"queries": ["membrane"]}


def _make_concept(material):
    progress = material.store.load("path")
    progress.modules[0].knowledge_points[0].type = "concept"
    material.store.save(progress)


def test_incomplete_objective_packet_is_reused_after_a_focus_prep(material, monkeypatch):
    """#2363: an objective request after a focus prep must not rebuild the objective."""
    calls = _install_preparation(material, monkeypatch, rankings=[_partial_selection()])
    objective = asyncio.run(lessons.prepare_lesson(material.store, "path", "kp", material.config))
    assert lessons.covered_scope(objective) == ["Bilayer structure"]
    asyncio.run(
        lessons.prepare_lesson(
            material.store, "path", "kp", material.config, focus="Explain bilayer structure"
        )
    )
    assert material.store.load("path").lesson_evidence["kp"]["coverage"]["scope"] == "focus"
    paid = len(calls)

    for refresh in (False, True):
        again = asyncio.run(
            lessons.prepare_lesson(material.store, "path", "kp", material.config, refresh=refresh)
        )
        assert again["id"] == objective["id"]
    assert len(calls) == paid  # no retrieval, selection or page inspection
    assert "OBJECTIVE COVERAGE GAP" in lessons.lesson_context(again)


def test_changed_objective_still_rebuilds_an_incomplete_packet(material, monkeypatch):
    calls = _install_preparation(material, monkeypatch, rankings=[_partial_selection()])
    first = asyncio.run(lessons.prepare_lesson(material.store, "path", "kp", material.config))
    progress = material.store.load("path")
    progress.modules[0].knowledge_points[0].name = "Membrane bilayer only"
    material.store.save(progress)
    paid = len(calls)
    rebuilt = asyncio.run(lessons.prepare_lesson(material.store, "path", "kp", material.config))
    assert rebuilt["id"] != first["id"] and len(calls) > paid


def test_assess_grades_incomplete_objective_packet_against_covered_facets(material, monkeypatch):
    from deeptutor.learning import semantic_assessment as semantic

    _make_concept(material)
    _install_preparation(material, monkeypatch, rankings=[_partial_selection()])
    asyncio.run(lessons.prepare_lesson(material.store, "path", "kp", material.config))
    seen = []

    async def judge(_config, items):
        seen.append(items[0]["expected_answer"])
        return {
            items[0]["question_id"]: semantic.Verdict(
                result="correct", confidence=0.95, feedback="Covered part explained."
            )
        }

    monkeypatch.setattr(semantic, "judge_answers", judge)
    graded, receipt = asyncio.run(
        LearningService(material.store).assess_qualitative_semantic(
            "path", "kp", learner_answer="Lipids form a bilayer.", config=material.config
        )
    )
    assert "Bilayer structure" in seen[0] and "later mechanism" in seen[0]
    assert receipt["assessment_scope"] == lessons.COVERED_SOURCES
    assert "later mechanism" in receipt["coverage_missing"]
    assert graded.learning_evidence[-1].assessment_scope == lessons.COVERED_SOURCES
    assert graded.qualitative_mastery["kp"] is True
    # The quiz gate is unchanged: a partial packet still cannot key a quiz.
    with pytest.raises(lessons.LessonUnavailable, match="assessment"):
        lessons.question_snapshot(material.store, graded, "kp")


def test_record_without_covered_verdict_keeps_the_complete_objective_gate(material, monkeypatch):
    _make_concept(material)
    _install_preparation(material, monkeypatch, rankings=[_partial_selection()])
    asyncio.run(lessons.prepare_lesson(material.store, "path", "kp", material.config))
    with pytest.raises(MasteryInteractionError, match="cannot authorize an arbitrary assessment"):
        LearningService(material.store).record_qualitative_for_path("path", "kp", passed=True)


@pytest.mark.asyncio
async def test_focus_only_packet_returns_structured_coverage_gap(material, monkeypatch):
    from deeptutor.capabilities.mastery import tools

    _make_concept(material)
    _install_preparation(material, monkeypatch)
    await lessons.prepare_lesson(
        material.store, "path", "kp", material.config, focus="Explain bilayer structure"
    )
    monkeypatch.setattr(tools, "_new_service", lambda: LearningService(material.store))
    outcomes = []
    result = await tools.MasteryAssessTool().execute(
        _mastery_path_id="path",
        knowledge_point_id="kp",
        _learner_message="Lipids form a bilayer.",
        _assessment_outcome=outcomes.append,
    )
    payload = json.loads(result.content)
    assert not result.success
    assert payload["status"] == "coverage_gap" and payload["recorded"] is False
    assert payload["retry_prepare"] is True
    assert "learner" in payload["instruction"]
    assert outcomes == ["coverage_gap"]
    assert not material.store.load("path").learning_evidence


@pytest.mark.asyncio
async def test_incomplete_objective_without_covered_facets_does_not_ask_to_reprepare(
    material, monkeypatch
):
    from deeptutor.capabilities.mastery import tools

    _make_concept(material)
    ranking = _partial_selection()
    ranking["selected"][0]["reason"] = ""
    _install_preparation(material, monkeypatch, rankings=[ranking])
    await lessons.prepare_lesson(material.store, "path", "kp", material.config)
    monkeypatch.setattr(tools, "_new_service", lambda: LearningService(material.store))
    result = await tools.MasteryAssessTool().execute(
        _mastery_path_id="path", knowledge_point_id="kp", _learner_message="Lipids."
    )
    payload = json.loads(result.content)
    assert payload["status"] == "coverage_gap" and payload["retry_prepare"] is False
    assert "Do not call mastery_prepare_lesson again" in payload["instruction"]


def test_verdict_missing_is_advisory_and_bounded():
    from deeptutor.learning.semantic_assessment import Verdict

    partial = Verdict(result="partial", confidence=0.9, feedback="f", missing=" the role ")
    assert partial.receipt()["missing"] == "the role"
    assert "missing" not in Verdict(result="correct", confidence=0.9, feedback="f").receipt()
    assert (
        Verdict.model_validate(
            {"result": "partial", "confidence": 0.9, "feedback": "f", "missing": None}
        ).missing
        == ""
    )
    assert (
        len(Verdict(result="partial", confidence=0.9, feedback="f", missing="x" * 5000).missing)
        == 1000
    )


@pytest.mark.asyncio
async def test_partial_assess_targets_missing_element_and_excludes_sibling_scope(
    material, monkeypatch
):
    """#2364: the judge must not demand a sibling objective; the tutor gets the gap."""
    from deeptutor.capabilities.mastery import tools
    from deeptutor.learning import semantic_assessment as semantic

    progress = material.store.load("path")
    first = progress.modules[0].knowledge_points[0]
    first.type = "concept"
    progress.modules[0].knowledge_points.append(
        first.model_copy(update={"id": "kp2", "name": "Steering behaviour via incentives"})
    )
    material.store.save(progress)
    _install_preparation(material, monkeypatch)
    await lessons.prepare_lesson(material.store, "path", "kp", material.config)
    seen = []

    async def judge(_config, items):
        seen.append(items[0])
        return {
            items[0]["question_id"]: semantic.Verdict(
                result="partial",
                confidence=0.95,
                feedback="The bilayer is right; its role is missing.",
                missing="why the bilayer forms a barrier",
            )
        }

    monkeypatch.setattr(semantic, "judge_answers", judge)
    monkeypatch.setattr(tools, "_new_service", lambda: LearningService(material.store))
    assessment = {
        "_mastery_path_id": "path",
        "_turn_id": "t1",
        "knowledge_point_id": "kp",
        "_learner_message": "Lipids form a bilayer.",
    }
    result = await tools.MasteryAssessTool().execute(**assessment)
    payload = json.loads(result.content)
    assert seen[0]["out_of_scope"] == ["Steering behaviour via incentives"]
    assert payload["result"] == "partial"
    assert payload["missing"] == "why the bilayer forms a barrier"
    assert "exactly this missing element: why the bilayer forms a barrier" in payload["next_step"]
    # The generic "explain it again" move would pull the tutor off the gap.
    assert payload["instruction"] == payload["next_step"]
    replay = json.loads((await tools.MasteryAssessTool().execute(**assessment)).content)
    assert replay["missing"] == payload["missing"]
    assert replay["instruction"] == payload["instruction"]
    assert len(seen) == 1
    assert len(material.store.load("path").learning_evidence) == 1


@pytest.mark.asyncio
async def test_focus_only_complete_packet_names_recovery_and_grades_after_it(material, monkeypatch):
    """#2905: a complete focus packet and no assessment slot must not deadlock the gate.

    Every repeated ``mastery_assess`` used to get the same bare refusal. Each
    one now says how to get gradable evidence, records nothing and calls no
    judge; one objective preparation then lets the retained answer be graded.
    """
    from deeptutor.capabilities.mastery import tools
    from deeptutor.learning import semantic_assessment as semantic

    _make_concept(material)
    _install_preparation(material, monkeypatch)
    focused = await lessons.prepare_lesson(
        material.store, "path", "kp", material.config, focus="Explain bilayer structure"
    )
    assert focused["coverage"]["scope"] == "focus" and focused["coverage"]["complete"] is True
    assert not material.store.load("path").assessment_evidence
    judged = []

    async def judge(_config, items):
        item = items[0]
        turns = [turn["text"] for turn in item.get("learner_turns", [])]
        judged.append("\n\n".join(turns) if turns else item["answer"])
        return {
            items[0]["question_id"]: semantic.Verdict(
                result="correct", confidence=0.95, feedback="Clear explanation."
            )
        }

    monkeypatch.setattr(semantic, "judge_answers", judge)
    monkeypatch.setattr(tools, "_new_service", lambda: LearningService(material.store))
    turn = {"_mastery_path_id": "path", "_session_id": "s1", "_turn_id": "t1"}
    for _ in range(2):
        result = await tools.MasteryAssessTool().execute(
            **turn, knowledge_point_id="kp", _learner_message="Lipids form a bilayer."
        )
        payload = json.loads(result.content)
        assert not result.success and payload["status"] == "coverage_gap"
        assert payload["retry_prepare"] is True
        instruction = payload["instruction"]
        assert "mastery_prepare_lesson once for this objective without a focus" in instruction
    assert not judged and not material.store.load("path").learning_evidence

    objective = await lessons.prepare_lesson(material.store, "path", "kp", material.config)
    assert material.store.load("path").assessment_evidence["kp"]["id"] == objective["id"]
    result = await tools.MasteryAssessTool().execute(
        **{**turn, "_turn_id": "t2"},
        knowledge_point_id="kp",
        _learner_message="They shield the cell.",
    )
    payload = json.loads(result.content)
    assert payload["result"] == "correct" and payload["mastered"] is True
    # The explanation refused for lack of evidence is graded with the reply.
    assert judged == ["Lipids form a bilayer.\n\nThey shield the cell."]


@pytest.mark.asyncio
@pytest.mark.parametrize("session, outcome", [("s1", "needs_clarification"), ("", "not_recorded")])
async def test_unclear_explanation_reports_whether_it_is_kept(
    material, monkeypatch, session, outcome
):
    """A non-final verdict keeps the answer in a session; the notice must say so."""
    from deeptutor.capabilities.mastery import tools
    from deeptutor.learning import semantic_assessment as semantic

    _make_concept(material)
    _install_preparation(material, monkeypatch)
    await lessons.prepare_lesson(material.store, "path", "kp", material.config)

    async def judge(_config, items):
        return {
            items[0]["question_id"]: semantic.Verdict(
                result="ungraded", confidence=0.5, feedback="Which layer do you mean?"
            )
        }

    monkeypatch.setattr(semantic, "judge_answers", judge)
    monkeypatch.setattr(tools, "_new_service", lambda: LearningService(material.store))
    outcomes = []
    result = await tools.MasteryAssessTool().execute(
        _mastery_path_id="path",
        _session_id=session,
        _turn_id="t1" if session else "",
        knowledge_point_id="kp",
        _learner_message="The layer.",
        _assessment_outcome=outcomes.append,
    )
    assert json.loads(result.content)["needs_clarification"] is True
    assert outcomes == [outcome]


@pytest.mark.parametrize("provider", ["pageindex", "lightrag"])
def test_ready_index_of_a_provider_signed_version_is_not_rejected(material, monkeypatch, provider):
    """#2895: PageIndex, GraphRAG and LightRAG versions carry a provider signature,
    never the global embedding signature, so their ready index must be read."""
    monkeypatch.setattr(
        "deeptutor.services.rag.index_versioning.resolve_storage_dir_for_read",
        real_resolve_storage_dir_for_read,
    )
    monkeypatch.setattr(
        "deeptutor.services.rag.embedding_signature.signature_from_embedding_config",
        lambda: SimpleNamespace(hash=lambda: "global-embedding"),
    )
    monkeypatch.setattr(
        "deeptutor.multi_user.knowledge_access.resolve_kb_metadata",
        lambda kb: {"rag_provider": provider} if kb == "selected" else None,
    )
    (material.storage / "meta.json").write_text(
        json.dumps({"version": "version-1", "provider": provider, "signature": provider}),
        encoding="utf-8",
    )
    if provider == "pageindex":
        from deeptutor.services.rag.pipelines.pageindex import storage as pageindex_storage

        manifest = pageindex_storage.read_manifest(material.storage)
        pageindex_storage.upsert_doc(manifest, "lesson.pdf", "doc-1")
        pageindex_storage.write_manifest(material.storage, manifest)
    else:
        (material.storage / "kv_store_doc_status.json").write_text(
            json.dumps({"doc-1": {"status": "processed", "chunks_list": ["chunk-1"]}}),
            encoding="utf-8",
        )

    topic = material.store.get_topic("path")
    progress = material.store.load("path")
    _, snapshots = lessons.scope_snapshot(topic, progress, "kp")

    assert "selected" in snapshots


def _add_selected_note(material):
    path = material.raw / "notes.md"
    path.write_text("# Membranes\n\nAquaporins conduct water across membranes.\n", encoding="utf-8")
    (material.raw / "unselected.txt").write_text("Aquaporins are unrelated here.", encoding="utf-8")
    progress = material.store.load("path")
    progress.modules[0].knowledge_points[0].topic_source_ids.append("note")
    material.store.save(progress)
    topic = material.store.get_topic("path")
    material.store.put_topic(
        topic.metadata,
        [
            *topic.sources,
            TopicSource(
                id="note",
                kind=TopicSourceKind.FILE,
                label="Membrane notes",
                source_id="notes.md",
                metadata={"kb_name": "selected", "path": "notes.md"},
            ),
        ],
    )
    return path


def _install_mixed_preparation(material, monkeypatch, *, text_only=False):
    _install_preparation(material, monkeypatch)
    inspections = []

    async def ask(config, instruction, payload, images=None):
        if instruction.startswith('Return JSON {"queries"'):
            return {"queries": ["membranes aquaporins", "membrane lipids bilayer"]}
        if "candidates" in payload:
            candidates = payload["candidates"]
            assert {row["ref"]["document_key"] for row in candidates} == {"lesson.pdf", "notes.md"}
            return {
                "sufficient": True,
                "selected": [
                    {"id": row["id"], "reason": row["ref"]["document_key"]}
                    for row in candidates
                    if not text_only or row["ref"].get("kind") == "text"
                ],
            }
        inspections.append(images or [])
        return {"usable": True, "observations": "The supplied sources support the lesson."}

    monkeypatch.setattr(lessons, "_ask", ask)
    return inspections


async def _prepare_two_source_objective(material, monkeypatch, *, partial=False):
    from deeptutor.multi_user import knowledge_access
    from deeptutor.services.rag import index_versioning
    from deeptutor.services.rag.pipelines.llamaindex.pipeline import LlamaIndexPipeline
    from deeptutor.services.workspace.knowledge import learning_source_kbs

    _make_concept(material)
    _whole_kb_topic(material)
    topic = material.store.get_topic("path")
    topic.sources.append(
        TopicSource(
            id="second",
            kind=TopicSourceKind.KNOWLEDGE_BASE,
            label="Other course material",
            source_id="second",
        )
    )
    progress = material.store.load("path")
    progress.modules[0].knowledge_points[0].topic_source_ids.append("second")
    material.store.save(progress)
    material.store.put_topic(topic.metadata, topic.sources)

    second = material.raw.parent.parent / "second"
    (second / "raw").mkdir(parents=True)
    second_pdf = second / "raw" / "other.pdf"
    with pymupdf.open() as pdf:
        pdf.new_page().insert_text((20, 30), "Chloroplasts capture light.")
        pdf.save(second_pdf)
    second_storage = second / "version-1"
    second_storage.mkdir()
    parsed = SimpleNamespace(
        blocks=[], markdown="", engine="markitdown", parser_signature="test-v1"
    )
    persist_page_catalog(build_pdf_documents(second_pdf, parsed, second), second_storage)
    resolve = knowledge_access.resolve_for_rag
    resolve_kb = knowledge_access.resolve_kb
    offline = set()

    def resolve_available(kb):
        if kb in offline:
            return None
        if kb == "second":
            return SimpleNamespace(base_dir=second.parent, name=second.name)
        return resolve(kb)

    monkeypatch.setattr(knowledge_access, "resolve_for_rag", resolve_available)
    monkeypatch.setattr(
        knowledge_access,
        "resolve_kb",
        lambda kb, **kwargs: (
            resolve_available(kb)
            if kb == "second" and kb in learning_source_kbs.get()
            else resolve_kb(kb, **kwargs)
        ),
    )
    monkeypatch.setattr(
        index_versioning,
        "resolve_storage_dir_for_read",
        lambda directory, *args: second_storage if Path(directory) == second else material.storage,
    )
    _install_preparation(
        material, monkeypatch, rankings=[_partial_selection()] if partial else None
    )
    search = LlamaIndexPipeline.search

    async def search_each_kb(self, query, kb_name, **kwargs):
        if kb_name == "second":
            assert kwargs["document_keys"] == ["other.pdf"]
            return {"sources": []}
        return await search(self, query, kb_name, **kwargs)

    monkeypatch.setattr(LlamaIndexPipeline, "search", search_each_kb)
    packet = await lessons.prepare_lesson(material.store, "path", "kp", material.config)
    assert packet["coverage"]["scope"] == "objective"
    assert packet["coverage"]["complete"] is (not partial)
    assert [source["ref"]["kb_ref"] for source in packet["sources"]] == ["selected"]
    assert set(packet["retrieval_modes"]) == {"selected", "second"}
    return packet, topic, offline


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("source_change", "failure", "judged"),
    [
        ("none", "", True),
        ("uncited_flagged", "", True),
        ("uncited_offline", "", True),
        ("uncited_missing_index", "", True),
        ("cited_flagged", "unavailable", False),
        ("edited_cited_pdf", "changed", False),
        ("uncited_flagged_partial", "", True),
        ("separate_focus", "", True),
        ("cited_offline", "unavailable", False),
        ("cited_catalog_changed", "sources or their index changed", False),
        ("cited_changed_during_judging", "changed", True),
    ],
)
async def test_qualitative_assessment_uses_prepared_objective_sources(
    material, monkeypatch, source_change, failure, judged
):
    from unittest.mock import AsyncMock

    from deeptutor.capabilities.mastery import tools
    from deeptutor.capabilities.mastery.loop import MasteryLoopCapability
    from deeptutor.capabilities.mastery.pipeline import MasteryLoopPipeline
    from deeptutor.core.context import UnifiedContext
    from deeptutor.learning import semantic_assessment as semantic
    from deeptutor.runtime.stream_bus import StreamBus

    partial = source_change == "uncited_flagged_partial"
    packet, topic, offline = await _prepare_two_source_objective(
        material, monkeypatch, partial=partial
    )
    if source_change in {"uncited_flagged", "uncited_flagged_partial"}:
        topic.sources[-1].available = False
        material.store.put_topic(topic.metadata, topic.sources)
    elif source_change == "uncited_missing_index":
        from deeptutor.services.rag import index_versioning

        resolve = index_versioning.resolve_storage_dir_for_read
        monkeypatch.setattr(
            index_versioning,
            "resolve_storage_dir_for_read",
            lambda directory, *args: (
                None if Path(directory).name == "second" else resolve(directory, *args)
            ),
        )
    elif source_change == "cited_flagged":
        topic.sources[0].available = False
        material.store.put_topic(topic.metadata, topic.sources)
    elif source_change == "edited_cited_pdf":
        topic.sources[-1].available = False
        material.store.put_topic(topic.metadata, topic.sources)
        material.path.write_bytes(material.path.read_bytes() + b"\n")
    elif source_change == "uncited_offline":
        offline.add("second")
    elif source_change == "cited_offline":
        offline.add("selected")
    elif source_change == "cited_catalog_changed":
        catalog = material.storage / "source_pages.json"
        current = json.loads(catalog.read_text(encoding="utf-8"))
        current["pages"] = [page for page in current["pages"] if page["page_index"] != 70]
        catalog.write_text(json.dumps(current), encoding="utf-8")
    elif source_change == "separate_focus":
        focus = await lessons.prepare_lesson(
            material.store, "path", "kp", material.config, focus="Membrane shape"
        )
        assert focus["id"] != packet["id"]

    seen = []

    async def judge(_config, items):
        seen.append(items[0]["source_evidence"])
        if source_change == "cited_changed_during_judging":
            material.path.write_bytes(material.path.read_bytes() + b"\n% changed original\n")
        return {"kp": semantic.Verdict(result="correct", confidence=0.95, feedback="Correct.")}

    monkeypatch.setattr(semantic, "judge_answers", judge)
    monkeypatch.setattr(tools, "_new_service", lambda: LearningService(material.store))
    monkeypatch.setattr(tools, "_sync_qualitative_to_question_bank", AsyncMock())
    context = UnifiedContext(
        user_message="Lipids form a bilayer.",
        session_id="assessment-session",
        metadata={
            "mastery_mode": True,
            "mastery_path_id": "path",
            "turn_id": "assessment-turn",
        },
    )
    monkeypatch.setattr("deeptutor.learning.storage.LearningStore", lambda: material.store)
    pipeline = MasteryLoopPipeline(language="en")
    pipeline.llm_config = material.config
    messages = [{"role": "user", "content": context.user_message}]
    stream = StreamBus()
    await pipeline.prepare_model_request(context, stream, messages)
    notice = messages[-1]["content"]
    if source_change.startswith("uncited_") or source_change == "separate_focus":
        assert "call mastery_assess" in notice
        assert "blocks unsupported teaching or assessment" not in notice
        assert ("limited to the covered facets" in notice) is partial
        if source_change == "separate_focus":
            assert "VERIFIED ACTIVE LESSON" in notice and focus["id"] in notice
    elif source_change in {"cited_offline", "cited_flagged"}:
        assert "unavailable" in notice
        assert "call mastery_assess" not in notice
    assert await pipeline._retrieve_kb_seed_block(context, stream) == ""

    result = await tools.MasteryAssessTool().execute(
        **MasteryLoopCapability().augment_kwargs(
            "mastery_assess", {"knowledge_point_id": "kp"}, context
        )
    )
    saved = material.store.load("path")
    assert result.success is (not failure), result.content
    assert seen == ([packet] if judged else [])
    assert saved.assessment_evidence["kp"] == packet
    if failure:
        assert failure in result.content
        assert not saved.learning_evidence and not saved.qualitative_mastery
    else:
        receipt = json.loads(result.content)
        assert receipt["result"] == "correct"
        assert receipt.get("assessment_scope") == (lessons.COVERED_SOURCES if partial else None)
        assert saved.qualitative_mastery["kp"] is True
        assert len(saved.learning_evidence) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("unavailable", ["removed", "flagged", "note"])
async def test_issued_question_survives_unavailable_uncited_kb(material, monkeypatch, unavailable):
    from deeptutor.learning import semantic_assessment as semantic
    from deeptutor.multi_user import knowledge_access

    _whole_kb_topic(material)
    note = _add_selected_note(material)
    target = material.raw.parent.parent / "notes-kb" / "raw" / note.name
    target.parent.mkdir(parents=True)
    note.rename(target)
    (material.raw / "unselected.txt").unlink()
    topic = material.store.get_topic("path")
    topic.sources[-1].metadata["kb_name"] = "notes-kb"
    material.store.put_topic(topic.metadata, topic.sources)
    resolve = knowledge_access.resolve_kb_document_path
    monkeypatch.setattr(
        knowledge_access,
        "resolve_kb_document_path",
        lambda kb, key: (
            target
            if kb == "notes-kb" and key == target.name and target.is_file()
            else resolve(kb, key)
        ),
    )
    _install_mixed_preparation(material, monkeypatch)
    await lessons.prepare_lesson(material.store, "path", "kp", material.config)
    progress = material.store.load("path")

    cite_pdf = unavailable == "note"
    cited_kb = "selected" if cite_pdf else "notes-kb"
    answer = "Lipids" if cite_pdf else "Aquaporins"

    async def complete(config, *, messages, **kwargs):
        sources = json.loads(messages[1]["content"])["sources"]
        index = next(row["index"] for row in sources if row["ref"]["kb_ref"] == cited_kb)
        return supported_source_decision(
            citations=[
                {
                    "index": index,
                    "quote": "lipids form a bilayer" if cite_pdf else "Aquaporins conduct water",
                }
            ]
        )

    monkeypatch.setattr(lessons, "_complete_json", complete)
    question = PendingQuestion(
        question_id="issued",
        knowledge_point_id="kp",
        module_id="m",
        prompt="What forms a bilayer?" if cite_pdf else "What conducts water?",
        expected_answer=answer,
    )
    await semantic.bind_question(material.store, progress, question, material.config)
    service = LearningService(material.store)
    service.register_question("path", question)
    if unavailable == "removed":
        monkeypatch.setattr(knowledge_access, "resolve_for_rag", lambda kb: None)
    else:
        topic.sources[1 if cite_pdf else 0].available = False
        material.store.put_topic(topic.metadata, topic.sources)
    with pytest.raises(lessons.LessonUnavailable, match="unavailable"):
        lessons.question_snapshot(material.store, progress, "kp")
    graded, _, _ = service.grade_interaction("path", question_id="issued", answer=answer)
    assert graded.quiz_attempts[-1].is_correct
    topic.sources[0 if cite_pdf else 1].available = False
    material.store.put_topic(topic.metadata, topic.sources)
    with pytest.raises(lessons.LessonUnavailable, match="unavailable"):
        semantic.validate_question(material.store, graded, question)


@pytest.mark.asyncio
@pytest.mark.parametrize("with_requirements", [False, True], ids=["legacy", "requirements"])
async def test_saved_pdf_question_grades_with_only_its_citations(
    material, monkeypatch, with_requirements
):
    from deeptutor.learning import semantic_assessment as semantic

    progress = material.store.load("path")
    progress.modules[0].knowledge_points[0].topic_source_ids = []
    topic = material.store.get_topic("path")
    scope, _ = lessons.scope_snapshot(topic, progress, "kp")
    progress.lesson_evidence["kp"] = {
        "schema_version": lessons.SCHEMA,
        "status": "ready",
        "objective_fingerprint": lessons.objective_fingerprint(progress, "kp"),
        "scope_fingerprint": scope,
        "sources": [{"ref": material.ref.model_dump()}],
    }
    material.store.save(progress)
    service = LearningService(material.store)
    service.register_question(
        "path",
        PendingQuestion(
            question_id="saved",
            knowledge_point_id="kp",
            module_id="m",
            prompt="What forms a bilayer?",
            expected_answer="Lipids",
        ),
    )

    def save_old_packet(tx):
        row = tx.get_interaction("saved")
        evidence = row.question.source_evidence
        cited = evidence["sources"][0]
        evidence["sources"] = [
            {**cited, "ref": {**cited["ref"], "kb_ref": "other", "document_key": "other.pdf"}},
            cited,
        ]
        evidence["model_observations"] = [
            {"source_indices": [0, 1], "observations": "Both PDFs"},
            {"source_indices": [1], "observations": "Cited PDF"},
        ]
        citations = [{"index": 1, "quote": "lipids form a bilayer"}]
        binding = {
            "fingerprint": semantic.fingerprint(semantic.question_contract(row.question)),
            "citations": citations,
        }
        if with_requirements:
            binding["requirements"] = supported_source_decision(citations=citations)["requirements"]
        evidence["assessment_contract"] = binding
        tx.put_interaction(row)

    material.store.mutate("path", save_old_packet)
    topic = material.store.get_topic("path")
    topic.sources.append(
        TopicSource(
            id="other",
            kind=TopicSourceKind.KNOWLEDGE_BASE,
            label="Uncited KB",
            source_id="other",
            available=False,
        )
    )
    material.store.put_topic(topic.metadata, topic.sources)

    async def judge(config, items):
        evidence = items[0]["source_evidence"]
        assert [source["ref"]["kb_ref"] for source in evidence["sources"]] == ["selected"]
        binding = evidence["assessment_contract"]
        assert binding["citations"] == [{"index": 0, "quote": "lipids form a bilayer"}]
        if with_requirements:
            support = binding["requirements"]["source_supported_requirement"]
            assert support["citations"] == binding["citations"]
        assert evidence["model_observations"] == [
            {"source_indices": [0], "observations": "Cited PDF"}
        ]
        return {"saved": semantic.Verdict(result="correct", confidence=0.95, feedback="Matches")}

    async def run_inline(function, *args, **kwargs):
        return function(*args, **kwargs)

    monkeypatch.setattr(semantic, "judge_answers", judge)
    monkeypatch.setattr(asyncio, "to_thread", run_inline)
    saved = material.store.get_interaction("path", "saved").question
    broken = saved.model_copy(deep=True)
    broken.source_evidence["assessment_contract"]["citations"][0]["index"] = -1
    with pytest.raises(lessons.LessonUnavailable, match="Invalid question support citation"):
        semantic.validate_question(material.store, material.store.load("path"), broken)
    if with_requirements:
        broken = saved.model_copy(deep=True)
        requirements = broken.source_evidence["assessment_contract"]["requirements"]
        requirements["source_supported_requirement"]["citations"][0]["index"] = 0
        with pytest.raises(lessons.LessonUnavailable, match="Invalid question support citation"):
            semantic.validate_question(material.store, material.store.load("path"), broken)
    topic.sources[0].available = False
    material.store.put_topic(topic.metadata, topic.sources)
    with pytest.raises(lessons.LessonUnavailable, match="unavailable"):
        semantic.validate_question(material.store, material.store.load("path"), saved)
    topic.sources[0].available = True
    material.store.put_topic(topic.metadata, topic.sources)
    progress, interaction, _ = await service.grade_interaction_semantic(
        "path", question_id="saved", answer="A double layer of lipid molecules"
    )
    assert progress.quiz_attempts[-1].is_correct
    assert interaction.question.source_evidence == saved.source_evidence
    assert material.store.get_interaction("path", "saved").question.source_evidence == (
        saved.source_evidence
    )


@pytest.mark.asyncio
async def test_mixed_lesson_registers_and_grades_a_text_question(material, monkeypatch):
    from deeptutor.learning import semantic_assessment as semantic

    _add_selected_note(material)
    inspections = _install_mixed_preparation(material, monkeypatch)
    evidence = await lessons.prepare_lesson(material.store, "path", "kp", material.config)
    assert len(evidence["sources"]) == 2
    assert sum(part["type"] == "image_url" for parts in inspections for part in parts) == 1
    text = next(source for source in evidence["sources"] if source["ref"].get("kind") == "text")
    assert "Aquaporins conduct water" in text["text"]
    assert "page_index" not in text["ref"]
    note_link = next(row for row in lessons.public_sources(evidence) if row["source"] == "notes.md")
    assert note_link["url"].endswith("/files/notes.md") and "preview_url" not in note_link

    async def complete(config, *, messages, **kwargs):
        payload = json.loads(messages[1]["content"])
        assert sum(part["type"] == "image_url" for part in messages[2]["content"]) == 1
        index = next(row["index"] for row in payload["sources"] if row["ref"].get("kind") == "text")
        citation = {"index": index, "quote": "Aquaporins conduct water across membranes."}
        decision = supported_source_decision(citations=[citation])
        decision["requirements"]["asserted_answer_claim"] = {
            "outcome": "supported",
            "citations": [citation],
        }
        return decision

    monkeypatch.setattr(lessons, "_complete_json", complete)
    progress = material.store.load("path")
    question = PendingQuestion(
        question_id="text-question",
        knowledge_point_id="kp",
        module_id="m",
        question_type="short",
        prompt="Which proteins conduct water across the membrane?",
        expected_answer="Aquaporins",
    )
    await semantic.bind_question(material.store, progress, question, material.config)
    assert question.source_evidence["sources"] == [text]
    contract = question.source_evidence["assessment_contract"]
    assert [citation["index"] for citation in contract["citations"]] == [0, 0]
    for field in ("source_supported_requirement", "asserted_answer_claim"):
        assert contract["requirements"][field]["citations"] == [contract["citations"][0]]
    service = LearningService(material.store)
    service.register_question("path", question)
    graded, _, _ = await service.grade_interaction_semantic(
        "path", question_id=question.question_id, answer="Aquaporins", config=material.config
    )
    assert graded.quiz_attempts[-1].is_correct
    # Previously stored questions only have their pinned citations.
    assert graded.current_stage != "review"
    duplicate = PendingQuestion(
        question_id="text-question-again",
        knowledge_point_id="kp",
        module_id="m",
        question_type="short",
        prompt=question.prompt,
        expected_answer=question.expected_answer,
    )
    prior = semantic._prior_correct_questions(material.store, "path")
    prior[0].source_evidence.pop("binding_source_digest", None)
    # The selection rationale can change on re-preparation of the same passage.
    prior[0].source_evidence["sources"][0]["supports"] = "Previous selection rationale"
    monkeypatch.setattr(semantic, "_prior_correct_questions", lambda *_: prior)
    with pytest.raises(semantic.AssessmentUnavailable, match="restates"):
        await semantic.bind_question(material.store, graded, duplicate, material.config)


def _make_note_unusable(note, condition):
    if condition == "missing":
        note.unlink()
    elif condition == "non_utf8":
        note.write_bytes("Café".encode("cp1252"))
    else:
        note.write_bytes(b"A" * (1024 * 1024 + 1))


@pytest.mark.asyncio
@pytest.mark.parametrize("condition", ["oversized", "missing", "non_utf8"])
async def test_pdf_focus_skips_an_unusable_selected_note(material, monkeypatch, condition):
    _make_note_unusable(_add_selected_note(material), condition)
    _install_preparation(material, monkeypatch)
    evidence = await lessons.prepare_lesson(
        material.store, "path", "kp", material.config, focus="Lipid bilayer"
    )
    key = "oversized_text_documents" if condition == "oversized" else "unreadable_text_documents"
    assert evidence[key] == ["notes.md"]
    notice = lessons.skipped_text_notice(evidence)
    reason = "the lesson read limit" if condition == "oversized" else "could not be read"
    assert reason in notice and "notes.md" in notice
    assert {source["ref"]["document_key"] for source in evidence["sources"]} == {"lesson.pdf"}


@pytest.mark.asyncio
@pytest.mark.parametrize("condition", ["missing", "non_utf8", "oversized"])
async def test_objective_retry_rechecks_skipped_notes(material, monkeypatch, condition):
    note = _add_selected_note(material)
    original = note.read_bytes()
    _make_note_unusable(note, condition)

    calls = _install_preparation(material, monkeypatch, rankings=[_partial_selection()])
    args = (material.store, "path", "kp", material.config)
    partial = await lessons.prepare_lesson(*args)
    assert lessons.covered_scope(partial) == ["Bilayer structure"]
    assert "notes.md" in lessons.skipped_text_notice(partial)
    paid = len(calls)
    unchanged = await lessons.prepare_lesson(*args, refresh=True)
    assert unchanged["id"] == partial["id"]
    assert len(calls) == paid

    note.write_bytes(original)
    inspections = _install_mixed_preparation(material, monkeypatch)
    refreshed = await lessons.prepare_lesson(*args, refresh=True)
    assert refreshed["id"] != partial["id"]
    assert inspections and refreshed["coverage"]["complete"]
    assert {s["ref"]["document_key"] for s in refreshed["sources"]} == {"lesson.pdf", "notes.md"}
    assert not lessons.skipped_text_notice(refreshed)
    assert material.store.load("path").assessment_evidence["kp"]["id"] == refreshed["id"]


@pytest.mark.asyncio
@pytest.mark.parametrize("explicit", [False, True])
async def test_objective_retry_finds_a_restored_whole_kb_note(material, monkeypatch, explicit):
    _whole_kb_topic(material)
    note = _add_selected_note(material) if explicit else material.raw / "notes.md"
    note.unlink(missing_ok=True)
    (material.raw / "unselected.txt").write_text("Different topic.", encoding="utf-8")
    calls = _install_preparation(material, monkeypatch, rankings=[_partial_selection()])
    args = (material.store, "path", "kp", material.config)
    partial = await lessons.prepare_lesson(*args)
    paid = len(calls)
    assert (await lessons.prepare_lesson(*args, refresh=True))["id"] == partial["id"]
    assert len(calls) == paid

    note.write_text("Aquaporins conduct water across membranes.", encoding="utf-8")
    inspections = _install_mixed_preparation(material, monkeypatch)
    refreshed = await lessons.prepare_lesson(*args, refresh=True)
    assert inspections and refreshed["id"] != partial["id"]
    assert any(s["ref"]["document_key"] == "notes.md" for s in refreshed["sources"])


@pytest.mark.asyncio
async def test_partial_lesson_allows_retry_after_a_note_is_restored(material, monkeypatch):
    _add_selected_note(material).unlink()
    _install_preparation(material, monkeypatch, rankings=[_partial_selection()])
    partial = await lessons.prepare_lesson(material.store, "path", "kp", material.config)
    context = lessons.lesson_context(partial)
    assert "returns this same packet" not in context
    assert "refresh=true" in context and "without a focus" in context


@pytest.mark.asyncio
async def test_objective_retry_distinguishes_same_named_notes_across_kbs(material, monkeypatch):
    from deeptutor.multi_user import knowledge_access

    note = _add_selected_note(material)
    other = material.raw / "other.md"
    note.rename(other)
    resolve = knowledge_access.resolve_kb_document_path
    monkeypatch.setattr(
        knowledge_access,
        "resolve_kb_document_path",
        lambda kb, key: other if kb == "other" and other.exists() else resolve(kb, key),
    )
    progress = material.store.load("path")
    progress.modules[0].knowledge_points[0].topic_source_ids.append("other-note")
    material.store.save(progress)
    topic = material.store.get_topic("path")
    other_source = topic.sources[-1].model_copy(
        update={"id": "other-note", "metadata": {"kb_name": "other", "path": "notes.md"}}
    )
    material.store.put_topic(topic.metadata, [*topic.sources, other_source])
    _install_preparation(material, monkeypatch, rankings=[_partial_selection()])
    args = (material.store, "path", "kp", material.config)
    partial = await lessons.prepare_lesson(*args)
    assert partial["unreadable_text_documents"] == ["notes.md"]

    # The public skipped name stays the same, but a different original is available.
    other.rename(note)
    _install_mixed_preparation(material, monkeypatch)
    refreshed = await lessons.prepare_lesson(*args, refresh=True)
    assert refreshed["unreadable_text_documents"] == ["notes.md"]
    assert any(
        s["ref"].get("kind") == "text" and s["ref"]["kb_ref"] == "selected"
        for s in refreshed["sources"]
    )


@pytest.mark.asyncio
async def test_text_focus_in_mixed_lesson_does_not_render_pdf(material, monkeypatch):
    from deeptutor.capabilities.mastery.pipeline import MasteryLoopPipeline
    from deeptutor.core.context import UnifiedContext

    _add_selected_note(material)
    inspections = _install_mixed_preparation(material, monkeypatch, text_only=True)
    monkeypatch.setattr("deeptutor.services.llm.capabilities.supports_vision", lambda *args: False)
    evidence = await lessons.prepare_lesson(
        material.store, "path", "kp", material.config, focus="Aquaporins"
    )
    assert all(ref["ref"]["kind"] == "text" for ref in evidence["sources"])
    assert inspections == [[]]

    monkeypatch.setattr("deeptutor.learning.storage.LearningStore", lambda: material.store)
    pipeline = MasteryLoopPipeline(language="en")
    pipeline.llm_config = material.config
    context = UnifiedContext(user_message="Teach aquaporins", metadata={"mastery_path_id": "path"})
    message, images = await pipeline._current_lesson_packet(context)
    assert "Aquaporins conduct water" in message["content"]
    assert images == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("condition", "error"),
    [
        ("edited", "text passage has changed"),
        ("missing", "unavailable"),
        ("non_utf8", "UTF-8"),
        ("pdf_unindexed", "No located PDF pages"),
        ("last_pdf_removed", "selected PDF materials"),
        ("requalified_note", "outside the selected material scope"),
    ],
)
async def test_mixed_questions_pin_only_their_cited_originals(
    material, monkeypatch, condition, error
):
    from deeptutor.learning import semantic_assessment as semantic

    if condition == "last_pdf_removed":
        _whole_kb_topic(material)
        note = material.raw / "notes.md"
        note.write_text("Aquaporins conduct water across membranes.", encoding="utf-8")
    else:
        note = _add_selected_note(material)
    _install_mixed_preparation(material, monkeypatch)
    await lessons.prepare_lesson(material.store, "path", "kp", material.config)
    progress = material.store.load("path")

    async def request(config, instruction, payload, sources=None):
        # Both questions belong to one objective, so its sources travel once.
        shared_sources = payload["questions"][0]["sources"]
        assert payload["questions"][1]["sources"] == {"same_as_question_id": "notes"}
        return {
            "contracts": [
                {
                    "question_id": row["question"]["question_id"],
                    **supported_source_decision(
                        citations=[
                            {"index": source["index"], "quote": quote}
                            for source in shared_sources
                            for quote in ["Aquaporins conduct water", "lipids form a bilayer"]
                            if quote in source["text"]
                            and (row["question"]["question_id"] == "notes")
                            == (source["ref"].get("kind") == "text")
                        ]
                    ),
                }
                for row in payload["questions"]
            ]
        }

    monkeypatch.setattr(semantic, "_request", request)
    questions = [
        PendingQuestion(
            question_id=id_,
            knowledge_point_id="kp",
            module_id="m",
            prompt=prompt,
            expected_answer=answer,
        )
        for id_, prompt, answer in [
            ("notes", "What conducts water?", "Aquaporins"),
            ("pdf", "What forms a bilayer?", "Lipids"),
        ]
    ]
    await semantic.bind_questions(material.store, progress, questions, material.config)
    if condition == "requalified_note":
        topic = material.store.get_topic("path")
        note_source = next(source for source in topic.sources if source.id == "note")
        note_source.metadata["kb_name"] = "account:kb:selected"
        material.store.put_topic(topic.metadata, topic.sources)
        semantic.validate_question(material.store, progress, questions[0])
        note_source.metadata["kb_name"] = "workspace:another:kb:selected"
        material.store.put_topic(topic.metadata, topic.sources)
        with pytest.raises(lessons.LessonUnavailable, match=error):
            semantic.validate_question(material.store, progress, questions[0])
        return
    if condition in {"last_pdf_removed", "pdf_unindexed"}:
        if condition == "last_pdf_removed":
            material.path.unlink()
        else:
            catalog = material.storage / "source_pages.json"
            snapshot = json.loads(catalog.read_text())
            snapshot["pages"] = []
            catalog.write_text(json.dumps(snapshot))
        semantic.validate_question(material.store, progress, questions[0])
        with pytest.raises(lessons.LessonUnavailable, match=error):
            semantic.validate_question(material.store, progress, questions[1])
        with pytest.raises(lessons.LessonUnavailable, match=error):
            lessons.question_snapshot(material.store, progress, "kp")
        note.unlink()
        with pytest.raises(lessons.LessonUnavailable, match="unavailable|outside the selected"):
            semantic.validate_question(material.store, progress, questions[0])
        return
    if condition == "missing":
        note.unlink()
    elif condition == "non_utf8":
        note.write_bytes("Café".encode("cp1252"))
    else:
        note.write_text("The cited notes were edited.", encoding="utf-8")
    with pytest.raises(lessons.LessonUnavailable, match=error):
        semantic.validate_question(material.store, progress, questions[0])
    semantic.validate_question(material.store, progress, questions[1])


@pytest.mark.asyncio
@pytest.mark.parametrize("invalid_citation", ["unverified text", "text presented as a figure"])
async def test_mixed_lesson_refuses_unsupported_question(material, monkeypatch, invalid_citation):
    from deeptutor.learning import semantic_assessment as semantic

    _add_selected_note(material)
    _install_mixed_preparation(material, monkeypatch)
    await lessons.prepare_lesson(material.store, "path", "kp", material.config)

    async def request(config, instruction, payload, sources=None, trailing=None):
        index = next(row["index"] for row in payload["sources"] if row["ref"].get("kind") == "text")
        citation = (
            {"visual_observation": "The figure shows a channel."}
            if invalid_citation == "text presented as a figure"
            else {"quote": "This answer does not appear in the notes."}
        )
        return supported_source_decision(citations=[{"index": index, **citation}])

    monkeypatch.setattr(semantic, "_request", request)
    progress = material.store.load("path")
    question = PendingQuestion(
        question_id="unsupported",
        knowledge_point_id="kp",
        module_id="m",
        prompt="Where is the figure's channel?",
        expected_answer="The left side.",
    )
    with pytest.raises(semantic.AssessmentUnavailable):
        await semantic.bind_question(material.store, progress, question, material.config)
    assert material.store.load("path").pending_question is None


@pytest.mark.asyncio
async def test_explicit_note_in_whole_kb_is_reported_when_capped(material, monkeypatch):
    from deeptutor.learning import text_evidence

    _whole_kb_topic(material)
    _add_selected_note(material)
    monkeypatch.setattr(text_evidence, "_MAX_DOCUMENTS", 0)
    _install_preparation(material, monkeypatch)
    evidence = await lessons.prepare_lesson(material.store, "path", "kp", material.config)
    assert evidence["oversized_text_documents"] == ["notes.md"]
    assert "notes.md" in lessons.skipped_text_notice(evidence)


@pytest.mark.parametrize("remove_uncited_pdf", [False, True])
def test_pinned_pdf_keeps_the_selected_legacy_catalog(material, remove_uncited_pdf):
    from deeptutor.learning import semantic_assessment as semantic
    from deeptutor.services.rag.source_pages import CATALOG_FILENAME

    # Legacy catalogs are keyed by the full PDF selection within each KB.
    (material.storage / CATALOG_FILENAME).unlink()
    other = material.raw / "other.pdf"
    other.write_bytes(material.path.read_bytes())
    topic = material.store.get_topic("path")
    topic.sources.append(
        TopicSource(
            id="other",
            kind=TopicSourceKind.FILE,
            label="Other",
            source_id="other.pdf",
            metadata={"kb_name": "selected", "path": "other.pdf"},
        )
    )
    progress = material.store.load("path")
    progress.modules[0].knowledge_points[0].topic_source_ids.append("other")
    material.store.put_topic(topic.metadata, topic.sources)
    key, indices = lessons.scope_snapshot(topic, progress, "kp", prepare_legacy=True)
    question = PendingQuestion(
        question_id="legacy",
        knowledge_point_id="kp",
        module_id="m",
        prompt="What forms a bilayer?",
        expected_answer="Lipids",
    )
    question.source_evidence = {
        "schema_version": lessons.SCHEMA,
        "status": "ready",
        "objective_fingerprint": lessons.objective_fingerprint(progress, "kp"),
        "scope_fingerprint": key,
        "sources": [{"ref": material.ref.model_dump()}],
        "retrieval_modes": {kb: index["retrieval_mode"] for kb, index in indices.items()},
        "assessment_contract": {
            "citations": [{"index": 0}],
            "fingerprint": semantic.fingerprint(semantic.question_contract(question)),
        },
    }
    if remove_uncited_pdf:
        other.unlink()
    semantic.validate_question(material.store, progress, question)
    if remove_uncited_pdf:
        with pytest.raises(lessons.LessonUnavailable, match="lookup needs preparation"):
            lessons.scope_snapshot(topic, progress, "kp")
        material.path.write_bytes(material.path.read_bytes() + b"\n")
        with pytest.raises(lessons.LessonUnavailable, match="source document has changed"):
            semantic.validate_question(material.store, progress, question)


@pytest.mark.asyncio
async def test_cumulative_explanation_reaches_the_judge_as_ordered_turns(material, monkeypatch):
    """#3539: a correction must be able to supersede an earlier wrong claim.

    The pending explanation used to reach the judge as one flat string, so a
    claim the learner withdrew later looked like an open contradiction in
    every following assessment. Each reply is now a numbered turn, and a
    retried turn rebuilds the list instead of appending itself twice.
    """
    from deeptutor.capabilities.mastery import tools
    from deeptutor.learning import semantic_assessment as semantic

    _make_concept(material)
    _install_preparation(material, monkeypatch)
    await lessons.prepare_lesson(material.store, "path", "kp", material.config)
    judged = []

    async def judge(_config, items):
        judged.append(items[0])
        return {
            items[0]["question_id"]: semantic.Verdict(
                result="partial",
                confidence=0.95,
                feedback="Your statements contradict each other.",
                missing="why the bilayer forms a barrier",
            )
        }

    monkeypatch.setattr(semantic, "judge_answers", judge)
    monkeypatch.setattr(tools, "_new_service", lambda: LearningService(material.store))
    replies = [
        "Lipids form a single layer.\n\nIt keeps water out.",
        "I was wrong earlier: they form a bilayer.",
        "The bilayer shields the cell.",
    ]
    for index, reply in enumerate(replies, start=1):
        await tools.MasteryAssessTool().execute(
            _mastery_path_id="path",
            _session_id="s1",
            _turn_id=f"t{index}",
            knowledge_point_id="kp",
            _learner_message=reply,
        )
    assert judged[0]["answer"] == replies[0]
    assert "learner_turns" not in judged[0]
    expected = [{"turn": i, "text": text} for i, text in enumerate(replies, start=1)]
    assert judged[-1]["learner_turns"] == expected
    assert "answer" not in judged[-1]

    # A retry of the last turn rebuilds from the turns before it, not four.
    for turn_id, count in (("t3", 2), ("t4", 3)):
        _, turns = material.store.mutate(
            "path",
            lambda tx, turn_id=turn_id: tx.pending_explanation_turns(
                "kp", session_id="s1", turn_id=turn_id
            ),
        )
        assert turns == replies[:count]


@pytest.mark.asyncio
async def test_judge_rubric_lets_a_later_turn_supersede_an_earlier_claim(monkeypatch):
    """#3539: the rubric must tell the judge how to read ordered learner turns."""
    from deeptutor.learning import semantic_assessment as semantic

    seen = {}

    async def request(_config, instruction, payload, **_kwargs):
        seen["instruction"] = instruction
        return {
            "verdicts": [
                {
                    "question_id": "kp",
                    "result": "correct",
                    "confidence": 0.95,
                    "feedback": "Corrected.",
                    "reference_answer": "Lipids form a bilayer that shields the cell.",
                }
            ]
        }

    monkeypatch.setattr(semantic, "_request", request)
    await semantic.judge_answers(
        None,
        [
            {
                "question_id": "kp",
                "assessment_type": "qualitative",
                "learner_turns": [
                    {"turn": 1, "text": "A single layer."},
                    {"turn": 2, "text": "I was wrong: a bilayer."},
                ],
            }
        ],
    )
    instruction = seen["instruction"]
    assert "learner_turns" in instruction
    assert "supersedes" in instruction
    assert "never corrected still counts" in instruction


@pytest.mark.asyncio
async def test_unavailable_sibling_does_not_make_focus_only_evidence_gradable(
    material, monkeypatch
):
    from unittest.mock import AsyncMock

    from deeptutor.learning import semantic_assessment as semantic

    _, topic, _ = await _prepare_two_source_objective(material, monkeypatch)
    await lessons.prepare_lesson(
        material.store, "path", "kp", material.config, focus="Membrane shape"
    )
    topic.sources[-1].available = False
    material.store.put_topic(topic.metadata, topic.sources)
    progress = material.store.load("path")
    progress.assessment_evidence.pop("kp", None)
    material.store.save(progress)
    judge = AsyncMock()
    monkeypatch.setattr(semantic, "judge_answers", judge)
    with pytest.raises(MasteryInteractionError):
        await LearningService(material.store).assess_qualitative_semantic(
            "path", "kp", learner_answer="Lipids form a bilayer.", config=material.config
        )
    judge.assert_not_awaited()
