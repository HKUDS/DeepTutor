"""Which paper a Mimic turn really reads, from the browser's request to the quiz.

The turn runtime, attachment store, document extraction, quiz capability, folder
loading and pipeline control flow are the real ones. Replaced: the document
parser, the model call that lists a paper's questions, and the pipeline's three
model phases. Everything is stored under ``tmp_path``, every paper is synthetic
and says who it is in its own content, and any connection attempt fails the test.

The requests come from ``tests/fixtures/mimic_source_contract.json``, which
``web/tests/quiz/mimic-source-wire.spec.tsx`` holds the composer to.

The refusal and replay cases state the wanted behaviour. They are not marked
xfail: a failure here is a finding.

Importing the project already fixes where it keeps its data, and the shared
conftest tidies those folders around every test, so no fixture can make this
safe afterwards. The process has to start with an empty ``HOME``,
``DEEPTUTOR_HOME`` and ``XDG_CACHE_HOME``, its own ``TMPDIR`` and next to no
environment; started any other way, every case is skipped before a fixture runs.
"""

from __future__ import annotations

import asyncio
import base64
from collections import Counter
from collections.abc import Awaitable
from dataclasses import dataclass, field
import json
import multiprocessing.process
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
from types import SimpleNamespace
from typing import Any

import pytest

_PRIVATE = ("HOME", "DEEPTUTOR_HOME", "XDG_CACHE_HOME", "TMPDIR")
_HARMLESS = {
    *_PRIVATE,
    "PATH",
    "LANG",
    "TZ",
    "TERM",
    "PWD",
    "SHLVL",
    "_",
    "__CF_USER_TEXT_ENCODING",
    "PYTHONDONTWRITEBYTECODE",
    "PYTHONNOUSERSITE",
    "PYTHONUNBUFFERED",
}


def _unsafe_start() -> str:
    """Why this process must not run these cases; empty when it may."""
    if os.name != "posix":
        return "the isolation is only defined for POSIX"
    import pwd

    unset = [name for name in _PRIVATE if not os.environ.get(name)]
    if unset:
        return f"not set before Python started: {', '.join(unset)}"
    # Names only: a value could be a secret.
    extra = sorted(
        name
        for name in os.environ
        if name not in _HARMLESS and not name.startswith(("LC_", "PYTEST_"))
    )
    if extra:
        return f"unexpected environment variables: {', '.join(extra)}"
    if not sys.dont_write_bytecode:
        return "PYTHONDONTWRITEBYTECODE is not set"
    folders = {name: Path(os.environ[name]).resolve() for name in _PRIVATE}
    if len(set(folders.values())) != len(folders):
        return "the private folders must be different folders"
    real = (Path(pwd.getpwuid(os.getuid()).pw_dir).resolve(), Path(__file__).resolve().parents[3])
    for name, folder in folders.items():
        if not folder.is_dir():
            return f"{name} is not a folder"
        if any(folder.is_relative_to(root) or root.is_relative_to(folder) for root in real):
            return f"{name} overlaps the real home or the checkout"
        if name != "TMPDIR" and any(folder.iterdir()):
            return f"{name} is not empty; start again with a new one"
    return ""


if _reason := _unsafe_start():
    pytest.skip(f"not isolated, nothing was run: {_reason}", allow_module_level=True)

from deeptutor.services.session.sqlite_store import SQLiteSessionStore
from deeptutor.services.session.turn_runtime import TurnRuntimeManager
from deeptutor.services.storage.attachment_store import LocalDiskAttachmentStore

CONTRACT = json.loads(
    (Path(__file__).parents[2] / "fixtures" / "mimic_source_contract.json").read_text("utf-8")
)
LIMIT = CONTRACT["max_questions"]
PAPER = re.compile(r"PAPER-[A-Z]+")
#: A refusal has to be about the source. Setup faults do not use these words.
SOURCE = re.compile(r"\b(paper|exam|pdf|document|attachment|folder|source|question)s?\b", re.I)
#: Everything the capability reads from its settings; the marker proves which file it read.
EXPLORE_LIMIT = 3
MAIN_YAML = f"capabilities: {{deep_question: {{exploring: {{max_iterations: {EXPLORE_LIMIT}}}}}}}\n"
TURN_SECONDS = 20


def _pdf(text: str) -> bytes:
    """A valid one-page PDF whose uncompressed text is ``text``."""
    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R"
        b" /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = b"%PDF-1.4\n"
    offsets = []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    xref = len(out)
    out += b"xref\n0 6\n0000000000 65535 f \n"
    out += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    return out + b"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % xref


def _wire(item: dict[str, str], kind: str | None = None) -> dict[str, str]:
    """One attachment as the composer sends it, with real bytes for its content."""
    is_pdf = item["mime_type"] == "application/pdf"
    data = _pdf(item["content"]) if is_pdf else item["content"].encode()
    return {
        "type": kind or item["type"],
        "filename": item["filename"],
        "mime_type": item["mime_type"],
        "base64": base64.b64encode(data).decode(),
    }


def _attached(name: str, content: str) -> dict[str, str]:
    return _wire(
        {"type": "file", "filename": name, "mime_type": "application/pdf", "content": content}
    )


class _Store(LocalDiskAttachmentStore):
    """The real store, except that it cannot save the named files."""

    refuses: set[str] = set()

    async def put(self, *, filename: str, **kwargs: Any) -> str:
        if filename in self.refuses:
            raise OSError(f"no space left for {filename}")
        return await super().put(filename=filename, **kwargs)


@dataclass
class _Result:
    session_id: str
    events: list[dict[str, Any]]

    @property
    def errors(self) -> list[str]:
        return [str(e.get("content") or "") for e in self.events if e["type"] == "error"]


@dataclass
class _Lab:
    runtime: TurnRuntimeManager
    sessions: SQLiteSessionStore
    files: _Store
    folder: Path
    tmp_path: Path
    #: Papers whose questions were listed, in order.
    listed: list[str] = field(default_factory=list)
    #: Reference text of every question handed to the quiz step.
    quizzed: list[str] = field(default_factory=list)
    #: One entry each time the pipeline planned a quiz of its own.
    invented: list[str] = field(default_factory=list)
    #: What the question lister answers; None lists three real questions.
    questions: list[dict[str, str]] | None = None
    #: Raised once, in place of parsing the next uploaded paper.
    parser_error: Exception | None = None
    #: What the quiz capability raised, before it was turned into text.
    raised: list[Exception] = field(default_factory=list)
    #: The explore limit each pipeline was built with.
    limits: list[int] = field(default_factory=list)
    #: The words of every new message.
    sent: list[str] = field(default_factory=list)

    def forget(self) -> None:
        self.listed.clear()
        self.quizzed.clear()
        self.invented.clear()
        self.raised.clear()

    @property
    def sources(self) -> set[str]:
        return {marker for text in self.quizzed for marker in PAPER.findall(text)}

    async def finish(self, starting: Awaitable[tuple[dict[str, Any], dict[str, Any]]]) -> _Result:
        async with asyncio.timeout(TURN_SECONDS):
            session, turn = await starting
            events = [event async for event in self.runtime.subscribe_turn(turn["id"], after_seq=0)]
            await self.settle()
        assert set(self.limits) <= {EXPLORE_LIMIT}, "the quiz read other settings"
        return _Result(session["id"], events)

    async def settle(self) -> None:
        """Wait for what a turn leaves running; nothing may outlive its test."""
        from deeptutor.events.event_bus import get_event_bus
        from deeptutor.runtime.memory_reclaim import cancel_idle_reclaim

        await get_event_bus().stop()
        while others := asyncio.all_tasks() - {asyncio.current_task()}:
            await asyncio.wait(others)
        cancel_idle_reclaim()

    async def assert_healthy(self) -> None:
        """A good PDF and a good folder both work, so a later refusal is about the source."""
        folder = self.tmp_path / "control-exam"
        folder.mkdir()
        (folder / "paper.md").write_text("PAPER-CONTROL", "utf-8")
        self.assert_used(
            "PAPER-CONTROL", await self.send([_attached("control.pdf", "PAPER-CONTROL")])
        )
        self.forget()
        self.assert_used("PAPER-CONTROL", await self.send([], paper_path=str(folder)))
        self.forget()

    async def send(
        self,
        attachments: list[dict[str, Any]],
        *,
        folder: bool = False,
        content: str = "More like these",
        paper_path: str = "",
        **extra: Any,
    ) -> _Result:
        self.sent.append(content)
        return await self.finish(
            self.runtime.start_turn(
                {
                    "type": "start_turn",
                    "content": content,
                    "session_id": None,
                    "capability": "deep_question",
                    "tools": [],
                    "knowledge_bases": [],
                    "attachments": attachments,
                    "language": "en",
                    "config": {
                        "mode": "mimic",
                        "paper_path": str(self.folder) if folder else paper_path,
                        "max_questions": LIMIT,
                    },
                    **extra,
                }
            )
        )

    async def repeat(self, session_id: str, **overrides: Any) -> _Result:
        """What the browser's Regenerate and Resend buttons ask for."""
        return await self.finish(
            self.runtime.regenerate_last_turn(session_id, overrides={"language": "en", **overrides})
        )

    def assert_used(self, paper: str, result: _Result) -> None:
        assert result.errors == []
        assert self.invented == [], "the quiz was planned from scratch, not from the paper"
        assert self.sources == {paper}
        assert len(self.quizzed) == LIMIT, "the question limit was not kept"

    def assert_refused(self, result: _Result) -> None:
        """Said so, and made no quiz: neither from another source nor its own."""
        assert self.sources == set(), "the quiz silently switched to another source"
        assert self.invented == [], "Mimic silently became a custom quiz"
        assert self.quizzed == []
        # A missing setting or a broken stand-in also ends a turn with an error.
        faults = [
            error
            for error in self.raised
            if not isinstance(error, (RuntimeError, ValueError))
            or isinstance(error, (NotImplementedError, RecursionError))
        ]
        assert faults == [], "the turn failed for a reason of its own"
        # The temporary path holds this test's name, which must not count.
        said = [error.replace(str(self.tmp_path), "") for error in result.errors]
        assert any(SOURCE.search(error) for error in said), (
            f"nothing told the learner about the source: {said}"
        )


@pytest.fixture(autouse=True)
def _contained(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    """No connection and no child process from Python, and nothing left in the homes.

    A write elsewhere, or a native library's own connection, is not seen from
    in here; that takes a sandbox around the process.
    """
    # Recorded as well as raised: a caller that swallows the error still fails.
    attempts: list[str] = []

    def forbid(owner: Any, name: str) -> None:
        def refuse(*_args: Any, **_kwargs: Any) -> None:
            attempts.append(f"{getattr(owner, '__name__', owner)}.{name}")
            raise OSError("this test may not reach outside its own process")

        monkeypatch.setattr(owner, name, refuse)

    for name in ("connect", "connect_ex", "sendto", "sendmsg"):
        forbid(socket.socket, name)
    forbid(socket, "getaddrinfo")
    # The method, not the class: other modules subclass and annotate with it.
    forbid(subprocess.Popen, "__init__")
    forbid(multiprocessing.process.BaseProcess, "start")
    for name in ("fork", "forkpty", "posix_spawn", "posix_spawnp", "system"):
        forbid(os, name)

    assert tmp_path.resolve().is_relative_to(Path(os.environ["TMPDIR"]).resolve())
    private = [Path(os.environ[name]) for name in _PRIVATE if name != "TMPDIR"]
    yield
    assert attempts == []
    assert [str(path) for folder in private for path in folder.iterdir()] == []
    known = ("home", "history.db", "usage.sqlite3", "files", "parsed", "control-exam")
    assert [p.name for p in tmp_path.iterdir() if not p.name.startswith(known)] == []


@pytest.fixture(autouse=True)
def _own_home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Settings, history and workspaces come from an empty home, never the real one."""
    from deeptutor.multi_user import paths
    from deeptutor.services.config import loader
    from deeptutor.services.config.model_catalog import ModelCatalogService
    from deeptutor.services.config.runtime_settings import RuntimeSettingsService
    from deeptutor.services.path_service import PathService, get_path_service

    home = tmp_path / "home"
    settings = home / "data" / "user" / "settings"
    settings.mkdir(parents=True)
    (settings / "main.yaml").write_text(MAIN_YAML, "utf-8")
    monkeypatch.setenv("DEEPTUTOR_HOME", str(home))
    monkeypatch.setattr(PathService, "_instance", None)
    monkeypatch.setattr(RuntimeSettingsService, "_instances", {})
    monkeypatch.setattr(ModelCatalogService, "_instances", {})
    # Copied from the environment when it was imported, so it has to follow.
    monkeypatch.setattr(loader, "PROJECT_ROOT", home)
    monkeypatch.setattr(paths, "PROJECT_ROOT", home)
    monkeypatch.setattr(paths, "ADMIN_WORKSPACE_ROOT", home / "data")
    monkeypatch.setattr(paths, "USERS_ROOT", home / "data" / "users")
    monkeypatch.setattr(paths, "SYSTEM_ROOT", home / "data" / "system")
    # Left alone, the first path lookup could move a real legacy tree in here.
    monkeypatch.setattr(paths, "LEGACY_MULTI_USER_ROOT", home / "multi-user")
    monkeypatch.setattr(paths, "_path_services", {})
    assert get_path_service().workspace_root.is_relative_to(tmp_path.resolve())
    assert loader.resolve_config_path("main.yaml")[0] == settings / "main.yaml"


@pytest.fixture
def lab(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    from deeptutor.agents.question.capability import DeepQuestionCapability
    import deeptutor.agents.question.mimic_source as mimic_source
    import deeptutor.agents.question.pipeline as question_pipeline
    from deeptutor.events.event_bus import EventBus
    from deeptutor.runtime.turn_engine import TurnEngine
    import deeptutor.tools.question.question_extractor as question_extractor

    folder = tmp_path / CONTRACT["folder"]
    folder.mkdir()
    (folder / "paper.md").write_text(CONTRACT["folder_content"], "utf-8")

    class Capability(DeepQuestionCapability):
        async def run(self, context: Any, stream: Any) -> None:
            try:
                await super().run(context, stream)
            except Exception as exc:
                lab.raised.append(exc)
                raise

    # The bus is one per process and keeps the queue of the loop it started on.
    EventBus.reset()
    capabilities = SimpleNamespace(
        get=lambda name: Capability() if name == "deep_question" else None,
        list_capabilities=lambda: ["deep_question"],
    )
    sessions = SQLiteSessionStore(tmp_path / "history.db")
    files = _Store(root=tmp_path / "files")
    files.refuses = set()
    lab = _Lab(
        runtime=TurnRuntimeManager(
            sessions, turn_engine=TurnEngine(capability_registry=capabilities)
        ),
        sessions=sessions,
        files=files,
        folder=folder,
        tmp_path=tmp_path,
    )
    monkeypatch.setattr("deeptutor.services.storage.get_attachment_store", lambda: files)

    class Parser:
        """Hands back the text found in the bytes it was given."""

        def __init__(self, name: str) -> None:
            self.name = name

        def active_engine(self) -> str:
            return "synthetic"

        def parse(self, path: str | Path, **_kwargs: Any) -> SimpleNamespace:
            if self.name == "exam" and lab.parser_error is not None:
                error, lab.parser_error = lab.parser_error, None
                raise error
            found = PAPER.search(Path(path).read_bytes().decode("latin-1"))
            text = found.group() if found else ""
            workdir = tmp_path / "parsed" / self.name / (text or "blank")
            workdir.mkdir(parents=True, exist_ok=True)
            (workdir / "paper.md").write_text(text, "utf-8")
            return SimpleNamespace(workdir=workdir, markdown=text)

    # The chat turn parses every PDF for context; only "exam" reads the paper.
    monkeypatch.setattr("deeptutor.services.parsing.get_parse_service", lambda: Parser("chat"))
    monkeypatch.setattr(mimic_source, "get_parse_service", lambda: Parser("exam"))

    def list_questions(markdown_content: str, **_kwargs: Any) -> list[dict[str, str]]:
        lab.listed.append(markdown_content)
        if lab.questions is not None:
            return lab.questions
        return [
            {"question_text": f"{markdown_content} question {n}", "question_type": "written"}
            for n in range(1, LIMIT + 2)
        ]

    monkeypatch.setattr(question_extractor, "extract_questions_with_llm", list_questions)

    class Pipeline(question_pipeline.QuestionPipeline):
        def __init__(self, **kwargs: Any) -> None:
            super().__init__(**kwargs)
            lab.limits.append(self.max_explore_iterations)

        async def _explore(self, *, user_message: str, **_kwargs: Any) -> tuple[str, str]:
            lab.invented.append(user_message)
            return "", ""

        async def _plan(self, **_kwargs: Any) -> question_pipeline.QuizPlan:
            return question_pipeline.QuizPlan(
                analysis="",
                templates=[question_pipeline.QuizTemplate("q_1", "invented", "written", "medium")],
            )

        async def _quiz_one(
            self, *, template: question_pipeline.QuizTemplate, **_kwargs: Any
        ) -> question_pipeline.QuizPair:
            if template.reference_question:
                lab.quizzed.append(template.reference_question)
            return question_pipeline.QuizPair(
                question_id=template.question_id,
                question="Synthetic question",
                question_type="written",
                correct_answer="Synthetic answer",
                explanation="",
            )

    monkeypatch.setattr(question_pipeline, "QuestionPipeline", Pipeline)

    async def extract_here(_path: str, records: list[dict], *, kwargs: dict, **_options: Any):
        from deeptutor.utils.document_extractor import extract_documents_from_records

        return extract_documents_from_records(records, **kwargs)

    # The same extraction, without its child process.
    monkeypatch.setattr("deeptutor.runtime.isolated_worker.run_in_isolated_process", extract_here)

    class History:
        def __init__(self, *_args: Any, **_kwargs: Any) -> None:
            pass

        async def build(self, **_kwargs: Any) -> SimpleNamespace:
            return SimpleNamespace(
                conversation_history=[],
                conversation_summary="",
                context_text="",
                token_count=0,
                budget=0,
            )

    async def no_title(*_args: Any, **_kwargs: Any) -> None:
        return None

    monkeypatch.setattr("deeptutor.services.session.context_builder.ContextBuilder", History)
    monkeypatch.setattr(TurnRuntimeManager, "_maybe_generate_session_title", no_title)
    yield lab
    EventBus.reset()

    # Beside the reply, a turn notes the question in memory: once, and in here.
    noted = Counter(
        json.loads(line)["payload"]["query"]
        for trace in (tmp_path / "home").rglob("trace/chat/*.jsonl")
        for line in trace.read_text("utf-8").splitlines()
    )
    assert noted <= Counter(lab.sent)
    # An extracted question list is kept with the folder it came from.
    left = [p.name for p in folder.iterdir() if not p.name.endswith("_questions.json")]
    assert left == ["paper.md"]


@pytest.mark.asyncio
@pytest.mark.parametrize("case", CONTRACT["cases"], ids=lambda case: case["id"])
async def test_the_paper_shown_is_the_paper_used(lab: _Lab, case: dict[str, Any]) -> None:
    """A2-A6 and the server half of C3."""
    attachments = [_wire(item) for item in case["message"]]
    if case["panel"]:
        attachments.insert(0, _wire(case["panel"], "pdf"))

    result = await lab.send(attachments, folder=bool(case["paper_path"]))

    lab.assert_used(case["source"], result)
    assert lab.listed == [case["source"]], "another source was read as an exam paper"


@pytest.mark.asyncio
@pytest.mark.parametrize("folder", [False, True], ids=["text only", "folder"])
@pytest.mark.parametrize("second", [False, True], ids=["one PDF", "second PDF"])
async def test_a_paper_that_could_not_be_stored_is_not_replaced(
    lab: _Lab, folder: bool, second: bool
) -> None:
    """B1 and R3."""
    await lab.assert_healthy()
    lab.files.refuses = {"exam.pdf"}
    attachments = [_attached("exam.pdf", "PAPER-CHOSEN")]
    if second:
        attachments.append(_attached("other.pdf", "PAPER-OTHER"))

    result = await lab.send(attachments, folder=folder)

    # The bytes did arrive, so using the chosen paper after all is fine too.
    if lab.sources == {"PAPER-CHOSEN"}:
        lab.assert_used("PAPER-CHOSEN", result)
    else:
        lab.assert_refused(result)


@pytest.mark.asyncio
async def test_a_paper_whose_stored_file_is_gone_is_not_replaced(lab: _Lab) -> None:
    """B1, when only the reference is left."""
    await lab.assert_healthy()
    gone = {
        "type": "file",
        "id": "gone",
        "filename": "exam.pdf",
        "mime_type": "application/pdf",
        "url": "/files/attachments/none/gone/exam.pdf",
    }
    result = await lab.send([gone, _attached("other.pdf", "PAPER-OTHER")], folder=True)
    lab.assert_refused(result)


@pytest.mark.asyncio
@pytest.mark.parametrize("folder", [False, True], ids=["PDF", "folder"])
@pytest.mark.parametrize(
    "questions", [[], [{"question_text": "  "}]], ids=["no questions", "blank questions"]
)
async def test_a_paper_without_questions_does_not_become_a_custom_quiz(
    lab: _Lab, folder: bool, questions: list[dict[str, str]]
) -> None:
    """B2 and R4."""
    await lab.assert_healthy()
    lab.questions = questions
    attachments = [] if folder else [_attached("exam.pdf", "PAPER-EMPTY")]
    lab.assert_refused(await lab.send(attachments, folder=folder))


@pytest.mark.asyncio
async def test_an_empty_saved_question_list_does_not_become_a_custom_quiz(lab: _Lab) -> None:
    """R4, from a folder that was parsed before."""
    await lab.assert_healthy()
    (lab.folder / "old_questions.json").write_text('{"questions": []}', "utf-8")
    lab.assert_refused(await lab.send([], folder=True))


@pytest.mark.asyncio
async def test_a_paper_the_parser_rejects_is_not_replaced(lab: _Lab) -> None:
    await lab.assert_healthy()
    lab.parser_error = RuntimeError("the paper could not be parsed")
    result = await lab.send(
        [_attached("exam.pdf", "PAPER-CHOSEN"), _attached("other.pdf", "PAPER-OTHER")],
        folder=True,
    )
    lab.assert_refused(result)


@pytest.mark.asyncio
async def test_an_unreadable_document_is_not_a_source(lab: _Lab) -> None:
    """R5: the note saying a file could not be read is not its content."""
    await lab.assert_healthy()
    broken = {
        "type": "file",
        "filename": "exam.docx",
        "mime_type": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "base64": base64.b64encode(b"not a document").decode(),
    }
    lab.assert_refused(await lab.send([broken]))


@pytest.mark.asyncio
@pytest.mark.parametrize("folder", [False, True], ids=["PDF", "folder"])
async def test_regenerate_keeps_the_mode_the_paper_and_the_limit(lab: _Lab, folder: bool) -> None:
    """B5 and R1."""
    attachments = [] if folder else [_attached("exam.pdf", "PAPER-CHOSEN")]
    paper = CONTRACT["folder_content"] if folder else "PAPER-CHOSEN"
    first = await lab.send(attachments, folder=folder)
    lab.assert_used(paper, first)
    lab.forget()

    lab.assert_used(paper, await lab.repeat(first.session_id))


@pytest.mark.asyncio
async def test_resending_a_failed_turn_keeps_the_paper(lab: _Lab) -> None:
    """B6, unedited. The first attempt is not retried on its own."""
    await lab.assert_healthy()
    lab.parser_error = RuntimeError("the paper parser is down")
    first = await lab.send([_attached("exam.pdf", "PAPER-CHOSEN")], folder=True)
    lab.assert_refused(first)
    assert lab.listed == []
    lab.forget()

    again = await lab.repeat(first.session_id, replay_snapshot=True)
    lab.assert_used("PAPER-CHOSEN", again)


async def _saved(lab: _Lab, session_id: str) -> dict[str, Any]:
    message = await lab.sessions.get_last_message(session_id, role="user")
    assert message is not None
    return message


@pytest.mark.asyncio
@pytest.mark.parametrize("with_id", [True, False], ids=["with its id", "without its id"])
async def test_editing_only_the_words_never_switches_the_paper(lab: _Lab, with_id: bool) -> None:
    """B6 and R2. The browser resends stored files by reference, without bytes."""
    first = await lab.send([_attached("exam.pdf", "PAPER-CHOSEN")], folder=True)
    lab.assert_used("PAPER-CHOSEN", first)
    lab.forget()

    saved = await _saved(lab, first.session_id)
    fields = ("type", "filename", "mime_type", "url", *(("id",) if with_id else ()))
    edited = await lab.send(
        [{key: item[key] for key in fields} for item in saved["attachments"]],
        folder=True,
        content="Harder ones, please",
        session_id=first.session_id,
        parent_message_id=None,
    )

    # Without the id the server may not find the file. Saying so is acceptable;
    # reading the folder instead is not.
    if with_id or lab.sources:
        lab.assert_used("PAPER-CHOSEN", edited)
    else:
        lab.assert_refused(edited)
    assert (await _saved(lab, first.session_id))["content"] == "Harder ones, please"


@pytest.mark.asyncio
async def test_an_edit_that_replaces_the_paper_uses_the_new_one(lab: _Lab) -> None:
    """B6: an explicit change is followed, even under the same file name."""
    first = await lab.send([_attached("exam.pdf", "PAPER-OLD")])
    lab.assert_used("PAPER-OLD", first)
    lab.forget()

    edited = await lab.send(
        [_attached("exam.pdf", "PAPER-NEW")],
        session_id=first.session_id,
        parent_message_id=None,
    )
    lab.assert_used("PAPER-NEW", edited)
