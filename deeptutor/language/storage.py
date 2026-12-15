"""Transactional English reading storage, rooted in the request's content workspace."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from contextlib import closing, contextmanager
import json
from pathlib import Path
import shutil
import sqlite3
import time
from uuid import uuid4

from deeptutor.services.path_service import get_path_service

from .models import (
    ArticleSummary,
    ChatMessage,
    GuidedQuestion,
    GuidedQuestions,
    ImmersiveTranslation,
    ImportMethod,
    LanguageArticle,
    LanguageDocument,
    MissingRecord,
    QuizCompletion,
    QuizRecord,
    ReadingConflict,
    ReadingPosition,
    SentenceAnalysis,
    TranslationResult,
)
from .quiz import StoredQuiz, prompt_key
from .seed import ensure_example

_SCHEMA = """
CREATE TABLE IF NOT EXISTS language_reading_documents (
    document_id TEXT PRIMARY KEY, title TEXT NOT NULL, filename TEXT NOT NULL,
    source_type TEXT NOT NULL CHECK(source_type IN ('upload','example')),
    goal_prompt TEXT NOT NULL, created_at REAL NOT NULL, updated_at REAL NOT NULL,
    source_bytes BLOB
);
CREATE TABLE IF NOT EXISTS language_reading_articles (
    article_id TEXT PRIMARY KEY, document_id TEXT NOT NULL REFERENCES language_reading_documents ON DELETE CASCADE,
    article_index INTEGER NOT NULL, title TEXT NOT NULL, content TEXT NOT NULL,
    word_count INTEGER NOT NULL, created_at REAL NOT NULL, UNIQUE(document_id, article_index)
);
CREATE TABLE IF NOT EXISTS language_reading_translations (
    article_id TEXT NOT NULL REFERENCES language_reading_articles ON DELETE CASCADE,
    selection_key TEXT NOT NULL, selection TEXT NOT NULL, kind TEXT NOT NULL,
    result_json TEXT NOT NULL, created_at REAL NOT NULL, PRIMARY KEY(article_id, selection_key)
);
CREATE TABLE IF NOT EXISTS language_reading_quizzes (
    quiz_id TEXT PRIMARY KEY, article_id TEXT NOT NULL REFERENCES language_reading_articles ON DELETE CASCADE,
    goal_prompt TEXT NOT NULL, questions_json TEXT NOT NULL, answers_json TEXT, score INTEGER,
    total INTEGER NOT NULL, submitted_at REAL, created_at REAL NOT NULL,
    completed INTEGER NOT NULL DEFAULT 0, completion_summary TEXT
);
CREATE INDEX IF NOT EXISTS language_quiz_article ON language_reading_quizzes(article_id, created_at DESC);
CREATE TABLE IF NOT EXISTS language_reading_quiz_prefetch (
    quiz_id TEXT NOT NULL REFERENCES language_reading_quizzes ON DELETE CASCADE,
    after_step_index INTEGER NOT NULL, prefetch_json TEXT, owner TEXT, lease_until REAL,
    PRIMARY KEY(quiz_id, after_step_index)
);
CREATE TABLE IF NOT EXISTS language_reading_chat_messages (
    message_id TEXT PRIMARY KEY, article_id TEXT NOT NULL REFERENCES language_reading_articles ON DELETE CASCADE,
    role TEXT NOT NULL CHECK(role IN ('user','assistant')), content TEXT NOT NULL, quoted_text TEXT, created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS language_chat_article ON language_reading_chat_messages(article_id);
CREATE TABLE IF NOT EXISTS language_reading_import_sources (
    document_id TEXT PRIMARY KEY REFERENCES language_reading_documents ON DELETE CASCADE,
    method TEXT NOT NULL CHECK(method IN ('url','text','library')), reference TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS language_reading_immersive_translations (
    article_id TEXT PRIMARY KEY REFERENCES language_reading_articles ON DELETE CASCADE,
    result_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS language_reading_positions (
    article_id TEXT PRIMARY KEY REFERENCES language_reading_articles ON DELETE CASCADE,
    position_json TEXT NOT NULL, updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS language_reading_sentence_analyses (
    article_id TEXT NOT NULL REFERENCES language_reading_articles ON DELETE CASCADE,
    start_offset INTEGER NOT NULL, sentence TEXT NOT NULL, result_json TEXT NOT NULL,
    PRIMARY KEY(article_id, start_offset, sentence)
);
CREATE TABLE IF NOT EXISTS language_reading_translation_jobs (
    article_id TEXT PRIMARY KEY REFERENCES language_reading_articles ON DELETE CASCADE,
    job_id TEXT NOT NULL, status TEXT NOT NULL, expires_at REAL NOT NULL, paragraphs_json TEXT NOT NULL
);
"""
_DOC_COLUMNS = "document_id, title, filename, source_type, goal_prompt, created_at, updated_at"
_ARTICLE_COLUMNS = "article_id, document_id, article_index, title, word_count, created_at"
# Old databases can contain several records for one article, including timestamp ties.
_GUIDED_ROW = """SELECT rowid FROM language_reading_quizzes WHERE article_id={article}
                  AND CASE WHEN json_valid(questions_json)
                      THEN json_extract(questions_json, '$.mode') END = 'guided'
                  ORDER BY created_at DESC, rowid DESC LIMIT 1"""
_LATEST_QUIZ = (
    f"SELECT * FROM language_reading_quizzes WHERE rowid=({_GUIDED_ROW.format(article='?')})"
)


def _ensure_quiz_columns(db: sqlite3.Connection) -> None:
    def columns() -> set[str]:
        return {row["name"] for row in db.execute("PRAGMA table_info(language_reading_quizzes)")}

    if {"completed", "completion_summary"} <= columns():
        return
    # Another process may have migrated this workspace while we waited for the write lock.
    db.execute("BEGIN IMMEDIATE")
    existing = columns()
    if "completed" not in existing:
        db.execute(
            "ALTER TABLE language_reading_quizzes ADD COLUMN completed INTEGER NOT NULL DEFAULT 0"
        )
    if "completion_summary" not in existing:
        db.execute("ALTER TABLE language_reading_quizzes ADD COLUMN completion_summary TEXT")


def _root() -> Path:
    return get_path_service().get_workspace_dir() / "learning" / "language" / "reading"


def _read_documents(
    db: sqlite3.Connection, document_id: str | None, *, include_quiz: bool
) -> list[LanguageDocument]:
    """One snapshot for the library, reader and sidebar. Never load source blobs or answers."""
    where = "" if document_id is None else " WHERE document_id=?"
    args = () if document_id is None else (document_id,)
    db.execute("BEGIN")
    documents = db.execute(
        """SELECT document_id, title, filename, COALESCE(s.method, d.source_type) AS source_type,
                  goal_prompt, created_at, updated_at FROM language_reading_documents d
           LEFT JOIN language_reading_import_sources s USING (document_id)"""
        + where
        + " ORDER BY d.source_type, created_at DESC",
        args,
    ).fetchall()
    # The read-only dashboard can see a workspace before its first reader migration.
    has_positions = db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='language_reading_positions'"
    ).fetchone()
    position = (
        "p.position_json, p.updated_at AS read_at"
        if has_positions
        else "NULL AS position_json, NULL AS read_at"
    )
    join = (
        "LEFT JOIN language_reading_positions p ON p.article_id=a.article_id"
        if has_positions
        else ""
    )
    quiz = "NULL AS quiz_status, NULL AS quiz_time"
    if include_quiz and any(
        c["name"] == "completed" for c in db.execute("PRAGMA table_info(language_reading_quizzes)")
    ):
        latest = _GUIDED_ROW.format(article="a.article_id")
        join += f" LEFT JOIN language_reading_quizzes q ON q.rowid=({latest})"
        quiz = """CASE WHEN q.completed=1 AND q.completion_summary<>'' THEN 'mastered'
                       WHEN q.quiz_id IS NOT NULL THEN 'in_progress' END AS quiz_status,
                  COALESCE(q.submitted_at, q.created_at) AS quiz_time"""
    articles: dict[str, list[ArticleSummary]] = {}
    rows = db.execute(
        f"""SELECT a.*, {position}, {quiz},
            (SELECT created_at FROM language_reading_chat_messages c
             WHERE c.article_id=a.article_id ORDER BY c.rowid DESC LIMIT 1) AS chat_time
            FROM (SELECT {_ARTICLE_COLUMNS} FROM language_reading_articles{where}) a
            {join} ORDER BY a.document_id, a.article_index""",
        args,
    )
    for row in rows:
        last = max(row["read_at"] or 0, row["quiz_time"] or 0, row["chat_time"] or 0)
        summary = ArticleSummary(
            **row,
            position=ReadingPosition.model_validate_json(row["position_json"])
            if row["position_json"]
            else None,
            last_read_at=last or None,
        )
        articles.setdefault(summary.document_id, []).append(summary)
    result = []
    for row in documents:
        children = articles.get(row["document_id"], [])
        current = max(children, key=lambda a: a.last_read_at or 0, default=None)
        result.append(
            LanguageDocument(
                **row,
                articles=children,
                resume_article_id=current.article_id if current and current.last_read_at else None,
                mastered_count=sum(a.quiz_status == "mastered" for a in children),
            )
        )
    return result


def navigation_documents(*, include_quiz: bool) -> list[tuple[LanguageDocument, str | None]]:
    """Do not create or migrate a Reading database just by opening Learning."""
    path = _root() / "reading.sqlite3"
    if not path.is_file():
        return []
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        documents = _read_documents(db, None, include_quiz=include_quiz)
        sources = dict(
            db.execute(
                "SELECT document_id, reference FROM language_reading_import_sources WHERE method='library'"
            )
        )
        return [(doc, sources.get(doc.document_id)) for doc in documents]


class LanguageReadingStore:
    def __init__(self, root: Path | None = None, *, include_quiz: bool = True):
        root = root or _root()
        self.include_quiz = include_quiz
        root.mkdir(parents=True, exist_ok=True)
        self.db_path = root / "reading.sqlite3"
        with self.connection() as db:
            db.executescript(_SCHEMA)
            _ensure_quiz_columns(db)
        ensure_example(self)

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.db_path, timeout=15)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys = ON")
            try:
                yield db
            except sqlite3.IntegrityError as exc:
                if exc.sqlite_errorcode == sqlite3.SQLITE_CONSTRAINT_FOREIGNKEY:
                    raise MissingRecord("This material is no longer available.") from exc
                raise

    def insert_document(
        self,
        *,
        document_id: str,
        title: str,
        filename: str,
        passages: Sequence[tuple[str, str]],
        goal_prompt: str = "",
        source_path: Path | None = None,
        example: bool = False,
        import_method: ImportMethod | None = None,
        source_reference: str = "",
    ) -> None:
        if not passages:
            raise ValueError("The material needs at least one readable passage.")
        now = time.time()
        with self.connection() as db:
            if (
                example
                and db.execute(
                    "SELECT 1 FROM language_reading_documents WHERE document_id=?", (document_id,)
                ).fetchone()
            ):
                return
            size = source_path.stat().st_size if source_path else 0
            cursor = db.execute(
                f"""INSERT INTO language_reading_documents ({_DOC_COLUMNS}, source_bytes)
                    VALUES (?,?,?,?,?,?,?,zeroblob(?)) ON CONFLICT(document_id) DO NOTHING""",
                (
                    document_id,
                    title,
                    filename,
                    "example" if example else "upload",
                    goal_prompt,
                    now,
                    now,
                    size,
                ),
            )
            if cursor.rowcount == 0:
                if example:
                    return
                raise ReadingConflict("This document already exists.")
            # The original document table holds large file blobs. An additive origin
            # record keeps these and existing quiz attempts intact on upgrade.
            if import_method:
                db.execute(
                    "INSERT INTO language_reading_import_sources VALUES (?,?,?)",
                    (document_id, import_method, source_reference),
                )
            if source_path:
                with (
                    source_path.open("rb") as src,
                    db.blobopen(
                        "language_reading_documents", "source_bytes", cursor.lastrowid
                    ) as blob,
                ):
                    shutil.copyfileobj(src, blob, length=1024 * 1024)
            db.executemany(
                """INSERT INTO language_reading_articles
                   (article_id, document_id, article_index, title, content, word_count, created_at)
                   VALUES (?,?,?,?,?,?,?)""",
                [
                    (
                        f"{document_id}-{i + 1}",
                        document_id,
                        i,
                        name,
                        content,
                        len(content.split()),
                        now,
                    )
                    for i, (name, content) in enumerate(passages)
                ],
            )

    def _documents(self, document_id: str | None = None) -> list[LanguageDocument]:
        with self.connection() as db:
            return _read_documents(db, document_id, include_quiz=self.include_quiz)

    def save_position(self, article: LanguageArticle, position: ReadingPosition) -> None:
        if (
            position.paragraph_index is not None
            and position.paragraph_index > article.content.count("\n\n")
        ):
            raise ValueError("Reading position is outside this article.")
        with self.connection() as db:
            db.execute(
                """INSERT INTO language_reading_positions VALUES (?,?,?)
                   ON CONFLICT(article_id) DO UPDATE SET
                   position_json=excluded.position_json, updated_at=excluded.updated_at""",
                (article.article_id, position.model_dump_json(), time.time()),
            )

    def sentence_analysis(
        self, article_id: str, start: int, sentence: str
    ) -> SentenceAnalysis | None:
        with self.connection() as db:
            row = db.execute(
                """SELECT result_json FROM language_reading_sentence_analyses
                   WHERE article_id=? AND start_offset=? AND sentence=?""",
                (article_id, start, sentence),
            ).fetchone()
        return SentenceAnalysis.model_validate_json(row[0]) if row else None

    def save_sentence_analysis(
        self, article_id: str, start: int, sentence: str, analysis: SentenceAnalysis
    ) -> None:
        with self.connection() as db:
            db.execute(
                """INSERT INTO language_reading_sentence_analyses VALUES (?,?,?,?)
                   ON CONFLICT(article_id,start_offset,sentence) DO UPDATE SET result_json=excluded.result_json""",
                (article_id, start, sentence, analysis.model_dump_json()),
            )

    def documents(self) -> list[LanguageDocument]:
        return self._documents()

    def library_source_id(self, document_id: str) -> str | None:
        with self.connection() as db:
            row = db.execute(
                "SELECT reference FROM language_reading_import_sources WHERE document_id=? AND method='library'",
                (document_id,),
            ).fetchone()
        return row[0] if row else None

    def document(self, document_id: str) -> LanguageDocument:
        documents = self._documents(document_id)
        if not documents:
            raise MissingRecord("Material not found.")
        return documents[0]

    def update_goal(self, document_id: str, goal: str) -> LanguageDocument:
        with self.connection() as db:
            db.execute(
                "UPDATE language_reading_documents SET goal_prompt=?, updated_at=? WHERE document_id=?",
                (goal, time.time(), document_id),
            )
        return self.document(document_id)

    def delete_document(self, document_id: str) -> None:
        with self.connection() as db:
            deleted = db.execute(
                "DELETE FROM language_reading_documents WHERE document_id=? AND source_type='upload'",
                (document_id,),
            ).rowcount
            if not deleted:
                if db.execute(
                    "SELECT 1 FROM language_reading_documents WHERE document_id=?", (document_id,)
                ).fetchone():
                    raise ReadingConflict("The built-in example is part of the library.")
                raise MissingRecord("Material not found.")

    def article(self, article_id: str) -> LanguageArticle:
        with self.connection() as db:
            row = db.execute(
                "SELECT * FROM language_reading_articles WHERE article_id=?", (article_id,)
            ).fetchone()
        if row is None:
            raise MissingRecord("Article not found.")
        return LanguageArticle(**row)

    def translation(self, article_id: str, key: str) -> TranslationResult | None:
        with self.connection() as db:
            row = db.execute(
                "SELECT result_json FROM language_reading_translations WHERE article_id=? AND selection_key=?",
                (article_id, key),
            ).fetchone()
        return TranslationResult.model_validate_json(row[0]) if row else None

    def cache_translation(
        self, article_id: str, key: str, selection: str, result: TranslationResult
    ) -> TranslationResult:
        with self.connection() as db:
            db.execute(
                """INSERT INTO language_reading_translations VALUES (?,?,?,?,?,?)
                   ON CONFLICT(article_id, selection_key) DO NOTHING""",
                (article_id, key, selection, result.kind, result.model_dump_json(), time.time()),
            )
            row = db.execute(
                "SELECT result_json FROM language_reading_translations WHERE article_id=? AND selection_key=?",
                (article_id, key),
            ).fetchone()
            return TranslationResult.model_validate_json(row[0])

    def immersive_translation(self, article_id: str) -> ImmersiveTranslation | None:
        with self.connection() as db:
            row = db.execute(
                "SELECT result_json FROM language_reading_immersive_translations WHERE article_id=?",
                (article_id,),
            ).fetchone()
        return ImmersiveTranslation.model_validate_json(row[0]) if row else None

    def save_immersive_translation(
        self, article_id: str, result: ImmersiveTranslation
    ) -> ImmersiveTranslation:
        with self.connection() as db:
            db.execute(
                "INSERT INTO language_reading_immersive_translations VALUES (?,?) ON CONFLICT(article_id) DO NOTHING",
                (article_id, result.model_dump_json()),
            )
            row = db.execute(
                "SELECT result_json FROM language_reading_immersive_translations WHERE article_id=?",
                (article_id,),
            ).fetchone()
            return ImmersiveTranslation.model_validate_json(row[0])

    def latest_quiz(self, article_id: str) -> QuizRecord | None:
        with self.connection() as db:
            row = db.execute(_LATEST_QUIZ, (article_id,)).fetchone()
        return StoredQuiz(row).public_record() if row else None

    @staticmethod
    def _active_quiz(db: sqlite3.Connection, article_id: str, quiz_id: str) -> StoredQuiz:
        row = db.execute(_LATEST_QUIZ, (article_id,)).fetchone()
        if row is None or row["quiz_id"] != quiz_id:
            raise MissingRecord("Quiz not found in this article.")
        return StoredQuiz(row)

    def stored_quiz(self, article_id: str, quiz_id: str) -> StoredQuiz:
        with self.connection() as db:
            return self._active_quiz(db, article_id, quiz_id)

    def add_quiz(self, article_id: str, goal: str, first: GuidedQuestion) -> QuizRecord:
        with self.connection() as db:
            # Generation happens outside SQLite. The first writer wins even across API workers.
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute(_LATEST_QUIZ, (article_id,)).fetchone()
            if existing is not None:
                return StoredQuiz(existing).public_record()
            quiz_id = uuid4().hex
            db.execute(
                """INSERT INTO language_reading_quizzes (quiz_id, article_id, goal_prompt, questions_json, total, created_at)
                   VALUES (?,?,?,?,?,?)""",
                (
                    quiz_id,
                    article_id,
                    goal,
                    GuidedQuestions(mode="guided", questions=[first]).model_dump_json(),
                    1,
                    time.time(),
                ),
            )
            return self._active_quiz(db, article_id, quiz_id).public_record()

    def answer_question(
        self, article_id: str, quiz_id: str, question_id: str, choice: int
    ) -> QuizRecord:
        if type(choice) is not int or choice not in range(4):
            raise ValueError("Select one of the four choices.")
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            state = self._active_quiz(db, article_id, quiz_id)
            if question_id in state.answers:
                if state.answers[question_id] != choice:
                    raise ReadingConflict("This question already has a submitted answer.")
                return state.public_record()
            if state.completed or state.questions[-1].id != question_id:
                raise MissingRecord("Question not found in this quiz.")
            state.answers[question_id] = choice
            db.execute(
                """UPDATE language_reading_quizzes SET questions_json=?, total=?, answers_json=?,
                   score=?, submitted_at=NULL WHERE quiz_id=?""",
                (
                    state.delivery.model_dump_json(),
                    len(state.questions),
                    json.dumps(state.answers),
                    state.score,
                    quiz_id,
                ),
            )
            # A ready mastery decision can be returned with the explanation. A question
            # stays private until the reader explicitly requests the next step.
            if state.last_correct:
                self._consume_prefetch(db, state, advance=False)
            return self._active_quiz(db, article_id, quiz_id).public_record()

    def claim_quiz_step(
        self,
        article_id: str,
        quiz_id: str,
        step: int,
        owner: str,
        lease_seconds: float,
        speculative: bool,
    ) -> str:
        """Reserve one provider call across workers. An empty, unowned row records a failure."""
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            latest = db.execute(_LATEST_QUIZ, (article_id,)).fetchone()
            if (
                latest is None
                or latest["completed"]
                or latest["quiz_id"] != quiz_id
                or latest["total"] != step
            ):
                return "advanced"
            row = db.execute(
                "SELECT * FROM language_reading_quiz_prefetch WHERE quiz_id=? AND after_step_index=?",
                (quiz_id, step),
            ).fetchone()
            now = time.time()
            if row:
                if row["prefetch_json"] is not None:
                    return "ready"
                if row["owner"] and row["lease_until"] > now:
                    return "busy"
                if speculative:
                    return "failed"
            db.execute(
                """INSERT INTO language_reading_quiz_prefetch (quiz_id, after_step_index, owner, lease_until)
                   VALUES (?,?,?,?) ON CONFLICT(quiz_id,after_step_index) DO UPDATE SET
                   owner=excluded.owner, lease_until=excluded.lease_until""",
                (quiz_id, step, owner, now + lease_seconds),
            )
            return "claimed"

    def finish_quiz_step(
        self,
        quiz_id: str,
        step: int,
        owner: str,
        branches: dict[str, GuidedQuestion | QuizCompletion] | None,
    ) -> None:
        payload = (
            json.dumps({key: q.model_dump() for key, q in branches.items()}) if branches else None
        )
        with self.connection() as db:
            db.execute(
                """UPDATE language_reading_quiz_prefetch SET prefetch_json=?, owner=NULL, lease_until=NULL
                   WHERE quiz_id=? AND after_step_index=? AND owner=?""",
                (payload, quiz_id, step, owner),
            )

    @staticmethod
    def _consume_prefetch(db: sqlite3.Connection, state: StoredQuiz, *, advance: bool) -> bool:
        """Resolve one saved branch inside the same transaction as the answer or advance."""
        quiz_id = state.row["quiz_id"]
        step = len(state.questions)
        cache = db.execute(
            "SELECT prefetch_json FROM language_reading_quiz_prefetch WHERE quiz_id=? AND after_step_index=?",
            (quiz_id, step),
        ).fetchone()
        if not cache or not cache[0]:
            return False
        branch = "on_correct" if state.last_correct else "on_incorrect"
        try:
            candidate = json.loads(cache[0])[branch]
            if candidate.get("completed") is True:
                if not state.last_correct:
                    raise ValueError("An incorrect answer cannot complete the quiz.")
                completion = QuizCompletion.model_validate(candidate)
                db.execute(
                    """UPDATE language_reading_quizzes SET completed=1, completion_summary=?,
                       submitted_at=? WHERE quiz_id=?""",
                    (completion.completion_summary, time.time(), quiz_id),
                )
            elif advance:
                question = GuidedQuestion.model_validate(candidate)
                if prompt_key(question.prompt) in {prompt_key(q.prompt) for q in state.questions}:
                    raise ValueError("This question has already been delivered.")
                delivery = GuidedQuestions(mode="guided", questions=[*state.questions, question])
                db.execute(
                    "UPDATE language_reading_quizzes SET questions_json=?, total=?, submitted_at=NULL WHERE quiz_id=?",
                    (delivery.model_dump_json(), step + 1, quiz_id),
                )
            else:
                return False
        except (ValueError, KeyError, TypeError, AttributeError):
            # A stale or malformed candidate must not block the on-demand decision.
            db.execute(
                "UPDATE language_reading_quiz_prefetch SET prefetch_json=NULL WHERE quiz_id=? AND after_step_index=?",
                (quiz_id, step),
            )
            return False

        db.execute(
            "DELETE FROM language_reading_quiz_prefetch WHERE quiz_id=? AND after_step_index=?",
            (quiz_id, step),
        )
        return True

    def promote_quiz_step(self, article_id: str, quiz_id: str, step: int) -> QuizRecord | None:
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            state = self._active_quiz(db, article_id, quiz_id)
            if state.completed or len(state.questions) != step:
                return state.public_record()
            if len(state.answers) != step:
                raise ReadingConflict("Answer the current question before continuing.")
            if not self._consume_prefetch(db, state, advance=True):
                return None
            return self._active_quiz(db, article_id, quiz_id).public_record()

    def chat_history(self, article_id: str) -> list[ChatMessage]:
        with self.connection() as db:
            rows = db.execute(
                "SELECT * FROM language_reading_chat_messages WHERE article_id=? ORDER BY rowid",
                (article_id,),
            )
            return [ChatMessage(**row) for row in rows]

    def append_exchange(
        self,
        article_id: str,
        question: str,
        quote: str | None,
        reply: str,
        *,
        after: str | None,
    ) -> list[ChatMessage]:
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            latest = db.execute(
                "SELECT message_id FROM language_reading_chat_messages WHERE article_id=? ORDER BY rowid DESC LIMIT 1",
                (article_id,),
            ).fetchone()
            if (latest[0] if latest else None) != after:
                raise ReadingConflict(
                    "This conversation changed. Refresh the article and try again."
                )
            messages = [
                ChatMessage(
                    message_id=uuid4().hex,
                    article_id=article_id,
                    role=role,
                    content=content,
                    quoted_text=quoted,
                    created_at=time.time(),
                )
                for role, content, quoted in (("user", question, quote), ("assistant", reply, None))
            ]
            db.executemany(
                """INSERT INTO language_reading_chat_messages (message_id, article_id, role, content, quoted_text, created_at)
                   VALUES (:message_id,:article_id,:role,:content,:quoted_text,:created_at)""",
                [m.model_dump() for m in messages],
            )
            return messages
