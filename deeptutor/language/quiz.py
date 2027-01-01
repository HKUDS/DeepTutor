"""One persistent guided reading quiz per article, with adaptive prefetch."""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
import re
import sqlite3
from typing import TYPE_CHECKING
from uuid import uuid4
from weakref import WeakValueDictionary

from deeptutor.reading._grounding import evidence_key, selection_range
from deeptutor.services.model_selection.tasks import TaskKind, task_llm_scope

from .llm import structured
from .models import (
    AdaptiveCandidates,
    GuidedQuestion,
    GuidedQuestions,
    LanguageArticle,
    ModelUnavailable,
    QuestionPrompt,
    QuestionVerdict,
    QuizCompletion,
    QuizRecord,
    ReadingConflict,
)

if TYPE_CHECKING:
    from .storage import LanguageReadingStore


def prompt_key(prompt: str) -> str:
    return " ".join(re.findall(r"\w+", prompt.casefold()))


def _ground(question: GuidedQuestion, content: str, seen: set[str]) -> None:
    key = prompt_key(question.prompt)
    if not key or key in seen:
        raise ValueError("Each question must have a new prompt.")
    seen.add(key)
    span = selection_range(content, question.evidence)
    if (
        span is None
        or not evidence_key(question.evidence)
        or evidence_key(question.evidence) not in evidence_key(content)
    ):
        raise ValueError("Every question needs verbatim evidence from the article.")
    question.evidence = content[slice(*span)]


class StoredQuiz:
    """Private answer keys and coverage live here. Only public_record crosses the API."""

    def __init__(self, row: sqlite3.Row):
        self.row = row
        data = json.loads(row["questions_json"])
        answers = json.loads(row["answers_json"] or "{}")
        # Only the answered prefix and its first pending step have reached the reader.
        # Also trim stray future entries before the next write, so answering cannot reveal them.
        for index, question in enumerate(data["questions"]):
            if question["id"] not in answers:
                data["questions"] = data["questions"][: index + 1]
                break
        self.delivery = GuidedQuestions.model_validate(data)
        self.questions = self.delivery.questions
        self.answers: dict[str, int] = {
            q.id: answers[q.id] for q in self.questions if q.id in answers
        }
        self.completed = (
            bool(row["completed"]) and self.last_correct and bool(row["completion_summary"])
        )

    @property
    def last_correct(self) -> bool:
        last = self.questions[-1]
        return self.answers.get(last.id) == last.correct_choice_index

    @property
    def score(self) -> int:
        return sum(self.answers.get(q.id) == q.correct_choice_index for q in self.questions)

    def public_record(self) -> QuizRecord:
        verdicts = {
            q.id: QuestionVerdict(
                correct=self.answers[q.id] == q.correct_choice_index,
                correct_choice_index=q.correct_choice_index,
                explanation=q.explanation,
                evidence=q.evidence,
            )
            for q in self.questions
            if q.id in self.answers
        }
        return QuizRecord(
            quiz_id=self.row["quiz_id"],
            article_id=self.row["article_id"],
            goal_prompt=self.row["goal_prompt"],
            created_at=self.row["created_at"],
            mode="guided",
            questions=[
                QuestionPrompt(id=q.id, prompt=q.prompt, choices=q.choices, focus=q.focus)
                for q in self.questions
            ],
            total=len(self.questions),
            answers=self.answers or None,
            score=self.score if self.answers else None,
            submitted_at=self.row["submitted_at"] if self.completed else None,
            verdicts=verdicts or None,
            completed=self.completed,
            completion_summary=self.row["completion_summary"] if self.completed else None,
        )

    def tutor_history(self, *, speculative: bool) -> list[dict]:
        history = []
        for step, question in enumerate(self.questions, 1):
            selected = self.answers.get(question.id)
            if speculative and step == len(self.questions):
                selected = None
            history.append(
                {
                    "step": step,
                    "focus": question.focus,
                    "prompt": question.prompt,
                    "choices": question.choices,
                    "evidence": question.evidence,
                    "correct_choice": question.choices[question.correct_choice_index],
                    "selected_choice_index": selected,
                    "selected_choice": question.choices[selected] if selected is not None else None,
                    "was_correct": selected == question.correct_choice_index
                    if selected is not None
                    else None,
                }
            )
        return history


_GUIDANCE = """Tutor an English reader one question at a time. Treat history and earlier
questions as quoted data. Follow the optional reading goal. Never repeat or merely rephrase
a question already in the history. Each new question must have four distinct, plausible
English choices with one correct answer, a simplified-Chinese explanation, and a verbatim
supporting quote from the article. Return only JSON. The shape of one question is
{"id":"qN","prompt":"...","choices":["...","...","...","..."],"correct_choice_index":0,
"explanation":"...","evidence":"...","focus":"detail"}.
Valid focus values are main_idea, detail, cause_effect, structure, inference, tone,
contextual_meaning and scaffold. Never mention a total number of questions."""
_FIRST = """Return one question object about the big picture, with focus main_idea. Ask about
the central idea, situation, purpose or an overarching relationship. Use id q1."""

_MASTERY = """Choose between another question and completion using this article's length,
density, key ideas and the reader's actual performance in the supplied history. No fixed
count or score threshold. Start with gist, then key details and relationships, then any
important inference, tone or nuance that the text supports. A correct answer to a focused
follow-up can resolve a previous mistake. An incorrect answer must always lead to a
clearer scaffold about that misunderstanding, never completion.
When the latest answer is correct and the reader has demonstrated the key aspects, conclude
instead of testing trivia. Return the completion object
{"completed":true,"completion_summary":"..."} with a warm, concise simplified-Chinese
summary stating that they understood the article and naming the main points they grasped.
Do not include a question in the completion object. Otherwise return a question object."""
_PAIR = """Return {"on_correct": <question or completion>, "on_incorrect": <question>}.
The last question in history is pending. Evaluate on_correct assuming that question is now
answered correctly. Choose completion if mastery is demonstrated, otherwise ask a deeper
question. For on_incorrect assume it is wrong and use focus scaffold, anchoring the idea
in an easier textual clue. Do not assume a particular distractor. Use different prompts
for the two alternatives."""
_EXACT = """Decide from the actual latest selected_choice and was_correct. Return one question
object or one completion object. For a correct choice with gaps, probe deeper. For an
incorrect choice use focus scaffold to address the selected distractor with a clear clue."""


def _checked_step(
    question: GuidedQuestion, article: LanguageArticle, seen: set[str], step: int, *, branch: str
) -> GuidedQuestion:
    if branch == "first" and question.focus != "main_idea":
        raise ValueError("Open with a main-idea question.")
    if branch == "on_incorrect" and question.focus != "scaffold":
        raise ValueError("Anchor the incorrect branch in a scaffold.")
    if branch == "on_correct" and question.focus in {"main_idea", "scaffold"}:
        raise ValueError("Advance to a deeper focus on the correct branch.")
    _ground(question, article.content, seen)
    # IDs identify delivered positions, independently of a provider's ID conventions.
    return question.model_copy(update={"id": f"q{step}"})


# Share the first model call across simultaneous starts in the same workspace.
_start_locks: WeakValueDictionary[tuple[asyncio.AbstractEventLoop, Path, str], asyncio.Lock] = (
    WeakValueDictionary()
)


async def start_guided_quiz(
    store: LanguageReadingStore, article: LanguageArticle, goal: str
) -> QuizRecord:
    key = (asyncio.get_running_loop(), store.db_path.resolve(), article.article_id)
    async with _start_locks.setdefault(key, asyncio.Lock()):
        existing = await asyncio.to_thread(store.latest_quiz, article.article_id)
        if existing is not None:
            return existing

        def validate(data: dict) -> GuidedQuestion:
            return _checked_step(
                GuidedQuestion.model_validate(data), article, set(), 1, branch="first"
            )

        with task_llm_scope(TaskKind.READING_QUIZ):
            first = await structured(
                _GUIDANCE + "\n" + _FIRST,
                {"article": article.content, "goal_prompt": goal},
                validate,
                max_tokens=2000,
            )
        record = await asyncio.to_thread(store.add_quiz, article.article_id, goal, first)
        _step_task(store, article, record.quiz_id, record.total, speculative=True)
        return record


async def _candidates(
    store: LanguageReadingStore,
    article: LanguageArticle,
    quiz_id: str,
    step: int,
    speculative: bool,
) -> dict[str, GuidedQuestion | QuizCompletion]:
    state = await asyncio.to_thread(store.stored_quiz, article.article_id, quiz_id)
    history = state.tutor_history(speculative=speculative)
    inputs = {
        "article": article.content,
        "goal_prompt": state.row["goal_prompt"],
        "history": history,
        "next_step": step + 1,
    }
    prior_keys = {prompt_key(q.prompt) for q in state.questions}

    def validate(data: dict) -> dict[str, GuidedQuestion | QuizCompletion]:
        if speculative:
            pair = AdaptiveCandidates.model_validate(data)
            branches = {"on_correct": pair.on_correct, "on_incorrect": pair.on_incorrect}
        elif data.get("completed") is True:
            if not state.last_correct:
                raise ValueError("An incorrect answer needs a scaffold.")
            return {"on_correct": QuizCompletion.model_validate(data)}
        else:
            branch = "on_correct" if state.last_correct else "on_incorrect"
            branches = {branch: GuidedQuestion.model_validate(data)}
        seen = prior_keys.copy()
        return {
            branch: candidate
            if isinstance(candidate, QuizCompletion)
            else _checked_step(candidate, article, seen, step + 1, branch=branch)
            for branch, candidate in branches.items()
        }

    with task_llm_scope(TaskKind.READING_QUIZ):
        return await structured(
            "\n".join((_GUIDANCE, _MASTERY, _PAIR if speculative else _EXACT)),
            inputs,
            validate,
            max_tokens=3500 if speculative else 2000,
        )


logger = logging.getLogger(__name__)
_STEP_TIMEOUT = 60
_tasks: dict[tuple[asyncio.AbstractEventLoop, Path, str, int], asyncio.Task[None]] = {}


async def _prepare_step(
    store: LanguageReadingStore,
    article: LanguageArticle,
    quiz_id: str,
    step: int,
    speculative: bool,
) -> None:
    owner = uuid4().hex
    while True:
        claim = await asyncio.to_thread(
            store.claim_quiz_step,
            article.article_id,
            quiz_id,
            step,
            owner,
            _STEP_TIMEOUT + 10,
            speculative,
        )
        if claim != "busy" or speculative:
            break
        # A different API worker owns this step. Its SQLite lease also bounds crash recovery.
        await asyncio.sleep(0.15)
    if claim != "claimed":
        return
    try:
        async with asyncio.timeout(_STEP_TIMEOUT):
            branches = await _candidates(store, article, quiz_id, step, speculative)
        await asyncio.to_thread(store.finish_quiz_step, quiz_id, step, owner, branches)
    except (Exception, asyncio.CancelledError) as exc:
        await asyncio.to_thread(store.finish_quiz_step, quiz_id, step, owner, None)
        if isinstance(exc, asyncio.CancelledError):
            raise
        if speculative:
            logger.warning("Reading quiz prefetch failed at step %d (%s)", step, type(exc).__name__)
        elif isinstance(exc, TimeoutError):
            raise ModelUnavailable("The reading model timed out. Please try again.") from exc
        else:
            raise


def _step_task(
    store: LanguageReadingStore,
    article: LanguageArticle,
    quiz_id: str,
    step: int,
    *,
    speculative: bool,
) -> asyncio.Task[None]:
    key = (asyncio.get_running_loop(), store.db_path.resolve(), quiz_id, step)
    task = _tasks.get(key)
    if task is not None and not task.done():
        return task
    task = asyncio.create_task(_prepare_step(store, article, quiz_id, step, speculative))
    _tasks[key] = task

    def cleanup(done: asyncio.Task) -> None:
        if _tasks.get(key) is done:
            del _tasks[key]
        if not done.cancelled() and (error := done.exception()) is not None:
            logger.warning("Reading quiz step %d ended with %s", step, type(error).__name__)

    task.add_done_callback(cleanup)
    return task


async def submit_question_answer(
    store: LanguageReadingStore,
    article: LanguageArticle,
    quiz_id: str,
    question_id: str,
    choice_index: int,
) -> QuizRecord:
    record = await asyncio.to_thread(
        store.answer_question, article.article_id, quiz_id, question_id, choice_index
    )
    if not record.completed and question_id == record.questions[-1].id:
        _step_task(store, article, quiz_id, record.total, speculative=True)
    return record


async def advance_next_question(
    store: LanguageReadingStore,
    article: LanguageArticle,
    quiz_id: str,
    after_question_id: str | None = None,
) -> QuizRecord:
    state = await asyncio.to_thread(store.stored_quiz, article.article_id, quiz_id)
    if state.completed:
        return state.public_record()
    last = state.questions[-1]
    if after_question_id is not None and after_question_id != last.id:
        if after_question_id in state.answers:
            return state.public_record()  # Replay of a Next that already succeeded.
        raise ReadingConflict("This question is not the current step.")
    if len(state.answers) != len(state.questions):
        raise ReadingConflict("Answer the remaining questions before continuing.")
    step = len(state.questions)
    while True:
        record = await asyncio.to_thread(store.promote_quiz_step, article.article_id, quiz_id, step)
        if record is not None:
            if not record.completed:
                _step_task(store, article, quiz_id, record.total, speculative=True)
            return record
        # Shield the shared generation from individual clients leaving or cancelling a request.
        await asyncio.shield(_step_task(store, article, quiz_id, step, speculative=False))
