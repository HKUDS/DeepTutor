"""Regression tests for #2859.

The PDF scope keeps its original page boundaries. Mixed preparation can ask
for a separate text scope, while excluded materials stay visible in diagnostics.
"""

from __future__ import annotations

import asyncio
import contextlib
from types import SimpleNamespace

import pytest

from deeptutor.learning import lesson_evidence as lessons
from deeptutor.learning.lesson_evidence import (
    describe_skipped,
    selected_scope,
    validate_evidence,
)
from deeptutor.learning.models import (
    KnowledgePoint,
    LearningModule,
    LearningProgress,
    TopicSource,
    TopicSourceKind,
)
from deeptutor.learning.text_evidence import collect_text_passages, match_text_passages


def _progress() -> LearningProgress:
    return LearningProgress(
        book_id="path",
        modules=[
            LearningModule(
                id="m",
                name="Cells",
                order=0,
                knowledge_points=[
                    KnowledgePoint(
                        id="kp",
                        name="Membranes",
                        type="memory",
                        module_id="m",
                        topic_source_ids=["pdf-kb", "md-kb"],
                    )
                ],
            )
        ],
    )


def _sources() -> list[TopicSource]:
    return [
        TopicSource(
            id="pdf-kb",
            kind=TopicSourceKind.KNOWLEDGE_BASE,
            label="Reference papers",
            source_id="pdf-kb",
        ),
        TopicSource(
            id="md-kb",
            kind=TopicSourceKind.KNOWLEDGE_BASE,
            label="Beginner guide",
            source_id="md-kb",
        ),
    ]


def _topic() -> SimpleNamespace:
    """A topic carrying both sources.

    ``TopicMetadata`` itself has no ``sources`` field — the store keeps the pair
    together — and ``selected_scope`` only reads ``.sources``, so a namespace is
    the honest stand-in here.
    """
    return SimpleNamespace(sources=_sources())


@pytest.fixture
def kbs(tmp_path, monkeypatch):
    """Two KBs on disk: one with a PDF, one Markdown only."""
    pdf_raw = tmp_path / "pdf-kb" / "raw"
    pdf_raw.mkdir(parents=True)
    (pdf_raw / "paper.pdf").write_bytes(b"%PDF-1.4 placeholder")
    md_raw = tmp_path / "md-kb" / "raw"
    md_raw.mkdir(parents=True)
    (md_raw / "guide.md").write_text("# Beginner guide\n细胞膜具有选择透过性。\n", encoding="utf-8")

    def fake_resolve(kb):
        base = tmp_path / kb
        return SimpleNamespace(base_dir=base.parent, name=kb) if base.is_dir() else None

    monkeypatch.setattr("deeptutor.multi_user.knowledge_access.resolve_for_rag", fake_resolve)

    monkeypatch.setattr(
        "deeptutor.multi_user.knowledge_access.resolve_kb_document_root",
        lambda kb: tmp_path / kb / "raw",
    )

    def fake_document(kb, key):
        raw = tmp_path / kb / "raw"
        path = (raw / key).resolve()
        return path if path.is_relative_to(raw.resolve()) and path.is_file() else None

    monkeypatch.setattr(
        "deeptutor.multi_user.knowledge_access.resolve_kb_document_path", fake_document
    )
    monkeypatch.setattr(
        "deeptutor.services.workspace.knowledge.learning_source_access",
        lambda *args, **kwargs: contextlib.nullcontext(),
    )
    return tmp_path


def test_scope_reports_the_markdown_source_it_skips(kbs) -> None:
    """The skipped label is what lets an error message explain itself."""
    skipped: list[str] = []

    scope = selected_scope(_topic(), _progress(), "kp", skipped=skipped)

    # Unchanged behaviour: only the PDF-bearing KB is in scope.
    assert scope == {"pdf-kb": None}
    # New: the exclusion is visible.
    assert skipped == ["Beginner guide"]


def test_scope_stays_silent_when_every_source_has_pdf(kbs) -> None:
    (kbs / "md-kb" / "raw" / "also.pdf").write_bytes(b"%PDF-1.4")
    skipped: list[str] = []

    scope = selected_scope(_topic(), _progress(), "kp", skipped=skipped)

    assert scope == {"pdf-kb": None, "md-kb": None}
    assert skipped == []


def test_skip_reporting_does_not_widen_the_scope(kbs) -> None:
    """Diagnostics must never make an out-of-scope source authorizable."""
    skipped: list[str] = []

    scope = selected_scope(_topic(), _progress(), "kp", skipped=skipped)

    assert skipped, "the fixture must skip something for this test to mean anything"
    assert "md-kb" not in scope


def test_scope_without_the_output_list_still_works(kbs) -> None:
    """The parameter is optional: existing callers keep their signature."""
    assert selected_scope(_topic(), _progress(), "kp") == {"pdf-kb": None}


def test_mixed_scope_routes_markdown_separately(kbs) -> None:
    skipped: list[str] = []
    text_scope = {}

    scope = selected_scope(_topic(), _progress(), "kp", skipped=skipped, text_scope=text_scope)

    assert scope == {"pdf-kb": None}
    assert text_scope == {"md-kb": None}
    assert skipped == []
    candidates = match_text_passages(collect_text_passages(text_scope), "细胞膜透过性")
    assert len(candidates) == 1
    assert candidates[0]["ref"]["document_key"] == "guide.md"
    assert "细胞膜具有选择透过性" in candidates[0]["text"]


def test_whole_external_vault_matches_an_explicitly_selected_note(kbs, monkeypatch):
    from deeptutor.knowledge.manifest import document_root

    vault = kbs / "external-vault"
    (kbs / "md-kb" / "raw").rename(vault)
    kb_dir = kbs / "md-kb"
    entry = {"type": "obsidian", "vault_path": str(vault)}
    monkeypatch.setattr(
        "deeptutor.multi_user.knowledge_access.resolve_kb_document_root",
        lambda kb: document_root(kbs / kb, entry if kb == "md-kb" else {}),
    )
    monkeypatch.setattr(
        "deeptutor.multi_user.knowledge_access.resolve_kb_document_path",
        lambda kb, key: document_root(kb_dir, entry) / key if kb == "md-kb" else None,
    )
    whole_vault = {}
    selected_scope(_topic(), _progress(), "kp", text_scope=whole_vault)
    assert whole_vault == {"md-kb": None}
    whole = collect_text_passages(whole_vault)
    assert whole
    assert whole == collect_text_passages({"md-kb": ["guide.md"]})


def test_validate_evidence_names_the_skipped_material(kbs) -> None:
    """The old message claimed the PDF materials changed; now it explains why."""
    progress = _progress()
    topic = _topic()
    store = SimpleNamespace(
        get_topic=lambda _book, progress=None: topic,
        load=lambda _path: progress,
    )
    evidence = {"status": "ready", "schema_version": lessons.SCHEMA, "sources": []}

    # Remove the only PDF source so the scope comes out empty while selected
    # materials remain — exactly the mixed-topic shape.
    (kbs / "pdf-kb" / "raw" / "paper.pdf").unlink()

    with pytest.raises(lessons.LessonUnavailable) as excinfo:
        validate_evidence(store, progress, "kp", evidence)

    message = str(excinfo.value)
    assert "changed" in message
    assert "Beginner guide" in message
    assert "no PDF pages" in message


def test_validate_evidence_still_passes_without_pdf_scope(kbs) -> None:
    """No PDF material and no evidence is the text-tutoring path, not a failure."""
    progress = _progress()
    store = SimpleNamespace(
        get_topic=lambda _book, progress=None: _topic(),
        load=lambda _path: progress,
    )
    (kbs / "pdf-kb" / "raw" / "paper.pdf").unlink()

    validate_evidence(store, progress, "kp", {})


def test_validate_evidence_fills_the_callers_skipped_list(kbs) -> None:
    """``skipped`` is an output parameter: the caller's list must receive data.

    It was once shadowed by a local list, so ``bind_questions`` collected
    nothing and its failure message silently lost the explanation.
    """
    progress = _progress()
    store = SimpleNamespace(
        get_topic=lambda _book, progress=None: _topic(),
        load=lambda _path: progress,
    )
    skipped: list[str] = []
    evidence = {"status": "ready", "schema_version": lessons.SCHEMA, "sources": []}

    # An unsupported format still populates the caller's diagnostic list.
    (kbs / "md-kb" / "raw" / "guide.md").rename(kbs / "md-kb" / "raw" / "guide.docx")
    with pytest.raises(lessons.LessonUnavailable):
        validate_evidence(store, progress, "kp", evidence, skipped=skipped)

    assert skipped == ["Beginner guide"]


def test_describe_skipped_is_empty_without_skips() -> None:
    """Callers append unconditionally, so no skips must mean no sentence."""
    assert describe_skipped([]) == ""


def test_describe_skipped_lists_labels_and_truncates() -> None:
    single = describe_skipped(["Guide"])
    assert "Guide" in single

    many = describe_skipped(["A", "B", "C", "D"])
    assert "A" in many and "and others" in many
    assert "\u201cD\u201d" not in many, "the fourth label should be truncated away"


def test_describe_skipped_agrees_grammatically() -> None:
    """One material is singular all the way through, not just in the verb.

    The first version reused the plural wording and read "These selected
    materials has no PDF pages" for a single item (#2859 review).
    """
    single = describe_skipped(["One"])
    assert "This selected material has no PDF pages" in single
    assert "it is outside the evidence chain" in single
    assert "materials" not in single

    many = describe_skipped(["One", "Two"])
    assert "These selected materials have no PDF pages" in many
    assert "they are outside the evidence chain" in many


def test_bind_questions_reports_skipped_labels_per_question(kbs, monkeypatch) -> None:
    """A batch spanning two objectives must not cross-report materials.

    ``skipped_labels`` was once shared across the whole call, so a question on
    one knowledge point could name materials that were selected only for
    another (#2859 review). Each question now carries its own diagnostic.
    """
    from deeptutor.learning import lesson_evidence, semantic_assessment
    from deeptutor.learning.models import PendingQuestion

    progress = _progress()
    store = SimpleNamespace(
        get_topic=lambda _book, progress=None: _topic(),
        load=lambda _path: progress,
    )
    packet = {"sources": [{"ref": {}, "text": "alpha and beta are letters"}]}
    progress.lesson_evidence = {"kp-pdf": packet, "kp-md": packet}

    # The scope rule itself is covered by the tests above; here the point is how
    # bind_questions collects its output per question, so the fingerprint
    # bookkeeping is stubbed and only the skip recording is exercised.
    by_kp = {"kp-pdf": "pdf-kb", "kp-md": "md-kb"}
    labels = {"pdf-kb": "Reference papers", "md-kb": "Beginner guide"}

    def validate_filling_skipped(store_, progress_, kp_id, evidence, **kwargs):
        skipped = kwargs.get("skipped")
        selected = by_kp[kp_id]
        if selected == "md-kb" and skipped is not None:
            skipped.append(labels[selected])

    monkeypatch.setattr(lesson_evidence, "validate_evidence", validate_filling_skipped)

    async def fake_request(config, prompt, payload, sources=None):
        return {
            "contracts": [
                {
                    "question_id": item["question"]["question_id"],
                    "supported": False,
                    "citations": [],
                }
                for item in payload["questions"]
            ]
        }

    monkeypatch.setattr(semantic_assessment, "_request", fake_request)

    questions = [
        PendingQuestion(
            question_id="q-pdf",
            knowledge_point_id="kp-pdf",
            module_id="m",
            prompt="Name this.",
            expected_answer="alpha",
        ),
        PendingQuestion(
            question_id="q-md",
            knowledge_point_id="kp-md",
            module_id="m",
            prompt="Name that.",
            expected_answer="beta",
        ),
    ]
    captured: dict[str, str] = {}

    def recording(question, sources, data, skipped_note=""):
        # Record and return a stand-in: the real helper raises on the first
        # unsupported question, which would stop the batch before the second
        # question is ever reached.
        captured[question.question_id] = skipped_note
        return {"contract": {}, "fingerprint": question.question_id}

    monkeypatch.setattr(semantic_assessment, "_support_contract", recording)

    asyncio.run(semantic_assessment.bind_questions(store, progress, questions))

    # The PDF-only objective names nothing; the text-only one names its material
    # and never the other objective's PDF.
    assert captured["q-pdf"] == ""
    assert "Beginner guide" in captured["q-md"]
    assert "Reference papers" not in captured["q-md"]


def test_explicit_notes_after_document_limit_are_reported_across_kbs(kbs):
    raw = kbs / "md-kb" / "raw"
    keys = [f"note-{n}.md" for n in range(129)]
    for key in keys:
        (raw / key).write_text("Background", encoding="utf-8")
    (raw / keys[-1]).write_text("Aquaporins", encoding="utf-8")
    skipped = {}
    passages = collect_text_passages({"md-kb": keys, "pdf-kb": ["next.md"]}, skipped=skipped)
    assert len(passages) == 128
    assert not match_text_passages(passages, "Aquaporins")
    assert skipped["oversized_text_documents"] == [("md-kb", keys[-1]), ("pdf-kb", "next.md")]


@pytest.mark.parametrize("payload", [b"x" * 9, b"\xff" * 8, b"\0" * 8])
def test_failed_text_reads_cannot_exceed_total_budget(kbs, monkeypatch, payload):
    from pathlib import Path

    from deeptutor.learning import text_evidence as text

    monkeypatch.setattr(text, "_MAX_FILE_BYTES", 8)
    monkeypatch.setattr(text, "_MAX_TOTAL_BYTES", 16)
    raw = kbs / "md-kb" / "raw"
    keys = [f"note-{n}.md" for n in range(10)]
    for key in keys:
        (raw / key).write_bytes(payload)
    opened = Path.open
    sizes = []

    @contextlib.contextmanager
    def counted(path, *args, **kwargs):
        with opened(path, *args, **kwargs) as handle:

            def read(size):
                data = handle.read(size)
                sizes.append(len(data))
                return data

            yield SimpleNamespace(read=read)

    monkeypatch.setattr(Path, "open", counted)
    skipped = {}
    assert not collect_text_passages({"md-kb": keys}, skipped=skipped)
    assert sum(sizes) <= text._MAX_TOTAL_BYTES
    assert sorted(key for group in skipped.values() for _, key in group) == sorted(keys)


def test_text_budget_accepts_exact_fit_and_reports_the_next_document(kbs, monkeypatch):
    from deeptutor.learning import text_evidence

    monkeypatch.setattr(text_evidence, "_MAX_TOTAL_BYTES", 8)
    raw = kbs / "md-kb" / "raw"
    (raw / "fits.md").write_bytes(b"membrane")
    skipped = {}
    passages = collect_text_passages({"md-kb": ["fits.md", "guide.md"]}, skipped=skipped)
    assert passages[0][0]["text"] == "membrane"
    assert skipped == {"oversized_text_documents": [("md-kb", "guide.md")]}


@pytest.mark.parametrize(
    ("key", "note", "query"),
    [
        ("zh-latin.md", "使用Python进行数据分析。", "Python"),
        ("zh-latin.md", "使用Python进行数据分析。", "数据分析"),
        ("ja-kana.md", "東京タワーに行く。", "タワー"),
        ("ko-latin.md", "Python을 사용해 데이터를 분석합니다.", "Python"),
        ("ko-latin.md", "Python을 사용해 데이터를 분석합니다.", "사용해"),
    ],
)
def test_text_passages_match_words_next_to_another_script(kbs, key, note, query) -> None:
    # Chinese and Japanese are written without spaces, so a Latin word, a kana
    # word or a Korean particle often touches the next character directly.
    (kbs / "md-kb" / "raw" / key).write_text(f"# Notes\n{note}\n", encoding="utf-8")

    candidates = match_text_passages(collect_text_passages({"md-kb": [key]}), query)

    assert [entry["ref"]["document_key"] for entry in candidates] == [key]
