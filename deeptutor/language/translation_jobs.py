"""Article translation with durable paragraph checkpoints and reconnectable streams.

Each article belongs to one workspace database. Only a live owner may publish a
checkpoint. Losing a browser connection detaches a viewer, not the generation.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import aclosing
import json
import logging
from pathlib import Path
import re
import sqlite3
import time
from uuid import uuid4

from deeptutor.services.llm import stream
from deeptutor.services.llm.utils import clean_thinking_tags
from deeptutor.services.model_selection.tasks import TaskKind, task_llm_scope

from .llm import SOURCE_RULE, interactive_effort, structured
from .models import (
    ArticleTranslationProgress,
    ImmersiveTranslation,
    LanguageArticle,
    TranslatedParagraph,
)
from .storage import LanguageReadingStore

logger = logging.getLogger(__name__)

_TIMEOUT = 150
_tasks: dict[tuple[asyncio.AbstractEventLoop, Path, str, str], asyncio.Task[None]] = {}
_INSTRUCTIONS = """你是英译中的出版编辑。将 paragraphs 逐段译成明晰、准确的现代简体中文，让读者顺畅地读懂原文的论证。
context 是参照，不输出。索引表示原文位置。保持原作者的语气、限定条件、例证和修辞反问，
分清作者本人和转述的观点。人名、地名、历史称谓与专有名词结合语境译出，关键术语前后一致。
用汉语的主谓和逻辑组织句子。英文长句可以译成几句，先交代主干，再安放修饰语。能用动词说明的，
别堆叠抽象名词或一串“的”。如 Lack of a reply is no proof of consent. 可译作“没有答复，不能证明对方同意了。”
核对双重否定、否定前缀和比较对象，保留程度，不颠倒意思。不要概括、加注或漏掉段尾。
只返回 JSON {"paragraphs":[{"index":0,"translation":"中文译文"}]}。严格按请求顺序，每段只输出一个完整条目。
先写该段实际数字索引，再写译文。索引不一定从 0 开始。"""


def _objects(text: str) -> list[dict]:
    """Decode only complete objects inside the answer's array, even mid-stream."""
    cleaned = clean_thinking_tags(text).lstrip()
    match = re.match(r'^(?:\x60{3}(?:json)?\s*)?\{\s*"paragraphs"\s*:\s*\[', cleaned)
    if not match:
        return []
    cursor = match.end()
    decoder = json.JSONDecoder()
    rows = []
    while cursor < len(cleaned):
        while cursor < len(cleaned) and cleaned[cursor] in " \t\r\n,":
            cursor += 1
        if cursor == len(cleaned) or cleaned[cursor] != "{":
            break
        try:
            row, cursor = decoder.raw_decode(cleaned, cursor)
        except json.JSONDecodeError:
            break  # wait for the rest of this paragraph
        rows.append(row)
    return rows


async def _generate(
    article: LanguageArticle, indices: list[int]
) -> AsyncIterator[TranslatedParagraph]:
    source = article.content.split("\n\n")
    pending = dict.fromkeys(indices)

    def inputs() -> dict:
        return {
            "title": article.title,
            # Each source paragraph appears once. Keep prior text for context
            # on resume without asking the model to translate it again.
            "context": [
                {"index": i, "text": text} for i, text in enumerate(source) if i not in pending
            ],
            "paragraphs": [{"index": i, "text": source[i]} for i in pending],
        }

    def validate_missing(data: dict) -> list[TranslatedParagraph]:
        rows = [TranslatedParagraph.model_validate(item) for item in data.get("paragraphs", [])]
        if [row.index for row in rows] != list(pending):
            raise ValueError("Unexpected paragraph indices.")
        return rows

    # Stream one generation per passage. A provider which buffers JSON is also
    # supported. Its finished response crosses the same alignment checks.
    raw = ""
    consumed = 0
    with task_llm_scope(TaskKind.READING_TRANSLATION):
        effort = interactive_effort()
        async for chunk in stream(
            json.dumps(inputs(), ensure_ascii=False),
            system_prompt=_INSTRUCTIONS + "\n" + SOURCE_RULE,
            response_format={"type": "json_object"},
            max_tokens=6500,
            max_retries=0,
            reasoning_effort=effort,
            stream_coalesce_seconds=0,
        ):
            raw += chunk
            if "}" not in chunk:
                continue
            rows = _objects(raw)
            for item in rows[consumed:]:
                consumed += 1
                try:
                    row = TranslatedParagraph.model_validate(item)
                except ValueError:
                    continue
                if row.index not in pending:
                    continue
                del pending[row.index]
                yield row
        if pending:
            # Retry only absent indices. Never overwrite an accepted paragraph.
            for row in await structured(
                _INSTRUCTIONS, inputs(), validate_missing, max_tokens=6500, effort=effort
            ):
                yield row


def _snapshot(
    db: sqlite3.Connection, article: LanguageArticle
) -> ArticleTranslationProgress | None:
    total = article.content.count("\n\n") + 1
    saved = db.execute(
        "SELECT result_json FROM language_reading_immersive_translations WHERE article_id=?",
        (article.article_id,),
    ).fetchone()
    if saved:
        return ArticleTranslationProgress(
            status="done",
            total=total,
            paragraphs=ImmersiveTranslation.model_validate_json(saved[0]).paragraphs,
        )
    row = db.execute(
        "SELECT * FROM language_reading_translation_jobs WHERE article_id=?", (article.article_id,)
    ).fetchone()
    if not row:
        return None
    status = row["status"]
    if status == "running" and row["expires_at"] <= time.time():
        status = "failed"
    return ArticleTranslationProgress(
        status=status,
        total=total,
        job_id=row["job_id"],
        paragraphs=json.loads(row["paragraphs_json"]),
    )


def snapshot(
    store: LanguageReadingStore, article: LanguageArticle
) -> ArticleTranslationProgress | None:
    with store.connection() as db:
        db.execute("BEGIN")
        return _snapshot(db, article)


def _claim(
    store: LanguageReadingStore, article: LanguageArticle
) -> tuple[ArticleTranslationProgress, bool]:
    with store.connection() as db:
        db.execute("BEGIN IMMEDIATE")
        prior = _snapshot(db, article)
        if prior and prior.status in ("running", "done"):
            return prior, False
        job = ArticleTranslationProgress(
            status="running",
            job_id=uuid4().hex,
            total=article.content.count("\n\n") + 1,
            paragraphs=prior.paragraphs if prior else [],
        )
        db.execute(
            """INSERT INTO language_reading_translation_jobs VALUES (?,?,?,?,?)
               ON CONFLICT(article_id) DO UPDATE SET job_id=excluded.job_id,
               status='running', expires_at=excluded.expires_at""",
            (article.article_id, job.job_id, job.status, time.time() + _TIMEOUT + 10, "[]"),
        )
        return job, True


def _checkpoint(
    store: LanguageReadingStore, article_id: str, job: ArticleTranslationProgress
) -> bool:
    with store.connection() as db:
        updated = db.execute(
            """UPDATE language_reading_translation_jobs SET paragraphs_json=?
               WHERE article_id=? AND job_id=? AND status='running'""",
            (
                json.dumps([p.model_dump() for p in job.paragraphs], ensure_ascii=False),
                article_id,
                job.job_id,
            ),
        )
        if not updated.rowcount:
            return False
        if len(job.paragraphs) == job.total:
            full = ImmersiveTranslation(paragraphs=sorted(job.paragraphs, key=lambda p: p.index))
            db.execute(
                """INSERT INTO language_reading_immersive_translations VALUES (?,?)
                   ON CONFLICT(article_id) DO NOTHING""",
                (article_id, full.model_dump_json()),
            )
            db.execute(
                "DELETE FROM language_reading_translation_jobs WHERE article_id=?", (article_id,)
            )
        return True


def _stop(store: LanguageReadingStore, article_id: str, job_id: str, status: str) -> None:
    with store.connection() as db:
        db.execute(
            """UPDATE language_reading_translation_jobs SET status=?
               WHERE article_id=? AND job_id=? AND status='running'""",
            (status, article_id, job_id),
        )


async def _run(
    store: LanguageReadingStore,
    article: LanguageArticle,
    job: ArticleTranslationProgress,
    first: int,
) -> None:
    assert job.job_id is not None
    have = {p.index for p in job.paragraphs}
    order = [*range(first, job.total), *range(first)]
    try:
        async with asyncio.timeout(_TIMEOUT):
            async with aclosing(_generate(article, [i for i in order if i not in have])) as rows:
                async for row in rows:
                    job.paragraphs.append(row)
                    if not await asyncio.to_thread(_checkpoint, store, article.article_id, job):
                        return
    except asyncio.CancelledError:
        await asyncio.to_thread(_stop, store, article.article_id, job.job_id, "cancelled")
        raise
    except Exception as exc:
        logger.warning("Reading translation interrupted (%s)", type(exc).__name__)
        await asyncio.to_thread(_stop, store, article.article_id, job.job_id, "failed")


async def start(
    store: LanguageReadingStore, article: LanguageArticle, first: int
) -> ArticleTranslationProgress:
    if not 0 <= first <= article.content.count("\n\n"):
        raise ValueError("Unknown paragraph.")
    job, claimed = await asyncio.to_thread(_claim, store, article)
    if claimed:
        assert job.job_id is not None
        key = asyncio.get_running_loop(), store.db_path, article.article_id, job.job_id
        task = asyncio.create_task(_run(store, article, job.model_copy(deep=True), first))
        _tasks[key] = task
        task.add_done_callback(lambda _: _tasks.pop(key, None))
    return job


async def cancel(store: LanguageReadingStore, article: LanguageArticle, job_id: str) -> None:
    await asyncio.to_thread(_stop, store, article.article_id, job_id, "cancelled")
    task = _tasks.get((asyncio.get_running_loop(), store.db_path, article.article_id, job_id))
    if task is not None:
        task.cancel()


async def events(
    store: LanguageReadingStore, article: LanguageArticle, initial: ArticleTranslationProgress
) -> AsyncIterator[str]:
    """Stream committed changes. A reconnect may hit another worker."""
    state = initial
    sent: set[int] = set()
    last_job = None
    heartbeat = time.monotonic()
    while True:
        delta = [p for p in state.paragraphs if p.index not in sent]
        if delta or state.status != "running" or state.job_id != last_job:
            payload = state.model_copy(update={"paragraphs": delta})
            yield "data: " + payload.model_dump_json() + "\n\n"
            sent.update(p.index for p in delta)
            heartbeat = time.monotonic()
        elif time.monotonic() - heartbeat >= 10:
            yield ": keep-alive\n\n"
            heartbeat = time.monotonic()
        if state.status != "running":
            return
        last_job = state.job_id
        await asyncio.sleep(0.25)
        next_state = await asyncio.to_thread(snapshot, store, article)
        if next_state is None:
            # The article was deleted while a subscriber was still attached.
            return
        state = next_state
