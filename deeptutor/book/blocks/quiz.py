"""Quiz block – delegates to the existing question generation coordinator."""

from __future__ import annotations

import logging
from typing import Any

from ..models import BlockType, SourceAnchor
from ..source_evidence import (
    evidence_block,
    evidence_to_anchors,
    inline_page_violations,
    verify_citations,
)
from ._llm_writer import llm_json
from ._prompts import get_book_prompt, load_book_prompts
from .base import BlockContext, BlockGenerator, GenerationFailure

logger = logging.getLogger(__name__)

_QUIZ_TYPE_ALIASES = {
    "choice": "choice",
    "multiple_choice": "choice",
    "multiple-choice": "choice",
    "mcq": "choice",
    "concept": "concept",
    "true_false": "concept",
    "true-false": "concept",
    "tf": "concept",
    "judgement": "concept",
    "fill_in_blank": "fill_in_blank",
    "fill-in-the-blank": "fill_in_blank",
    "fill_in_the_blank": "fill_in_blank",
    "cloze": "fill_in_blank",
    "short_answer": "short_answer",
    "short-answer": "short_answer",
    "written": "written",
    "open_ended": "written",
    "essay": "written",
    "coding": "coding",
    "code": "coding",
}


class QuizGenerator(BlockGenerator):
    block_type = BlockType.QUIZ

    async def _generate(
        self, ctx: BlockContext
    ) -> tuple[dict[str, Any], list[SourceAnchor], dict[str, Any]]:
        if getattr(ctx, "has_chapter_evidence", False):
            return await self._generate_grounded(ctx)

        params = ctx.block.params
        chapter_title = params.get("chapter_title", ctx.chapter.title)
        chapter_summary = params.get("chapter_summary", ctx.chapter.summary)
        objectives = params.get("objectives") or ctx.chapter.learning_objectives
        num_questions = max(1, min(8, int(params.get("num_questions") or 3)))
        difficulty = str(params.get("difficulty") or "medium")
        question_type = str(params.get("question_type") or "")

        topic = chapter_title.strip() or ctx.book_id
        # Fold chapter context directly into the topic so the planner sees
        # it without needing a separate "preference" channel.
        extra_context = "; ".join(filter(None, [chapter_summary, *objectives]))
        if extra_context:
            topic = f"{topic}\n\n[Chapter context: {extra_context}]"
        question_types = [question_type] if question_type else []

        # Straight to QuestionPipeline. AgentCoordinator is a documented legacy
        # facade ("New code should prefer ... QuestionPipeline directly") kept
        # for older WebSocket routes, and going through it cost us something
        # real: it builds a throwaway StreamBus, so every progress event from
        # the slowest block in the book was discarded. Publishing to the book's
        # own stream means the reader sees the quiz being written.
        try:
            from deeptutor.agents.question.pipeline import QuestionPipeline
            from deeptutor.core.context import UnifiedContext

            from ..event_hub import get_book_bus

            # Mirrors the facade's `_active_kb_name`: no KB when RAG is off.
            effective_kb = ctx.primary_kb if (ctx.rag_enabled and ctx.primary_kb) else None
            pipeline = QuestionPipeline(language=ctx.language, kb_name=effective_kb)
            result = await pipeline.run(
                context=UnifiedContext(
                    session_id=f"book-{ctx.book_id}",
                    user_message=topic,
                    active_capability="deep_question",
                    knowledge_bases=[effective_kb] if effective_kb else [],
                    language=ctx.language,
                ),
                user_message=topic,
                num_questions=max(1, int(num_questions or 1)),
                difficulty=difficulty,
                question_types=question_types,
                stream=get_book_bus(ctx.book_id),
            )
            summary = dict(result.get("summary") or {})
        except Exception as exc:
            logger.warning(f"QuizGenerator failed: {exc}", exc_info=True)
            raise GenerationFailure(f"quiz generation failed: {exc}") from exc

        questions = self._extract_questions(summary)
        if not questions:
            raise GenerationFailure("no questions generated")

        return (
            {"questions": questions, "topic": topic},
            [],
            {
                "completed": summary.get("completed", 0),
                "failed": summary.get("failed", 0),
                "kb": ctx.primary_kb,
            },
        )

    # ── Grounded quiz: chapter evidence only ───────────────────────────

    async def _generate_grounded(
        self, ctx: BlockContext
    ) -> tuple[dict[str, Any], list[SourceAnchor], dict[str, Any]]:
        """Write a quiz from THIS chapter's evidence and verify each citation.

        The legacy branch above sends a chapter title to the whole-KB
        ``QuestionPipeline``.  That is how chapter 1's quiz ended up asking
        about chapter 4's memory taxonomy and chapter 2's about chapter 4
        figures.  Here the question pool is the page-scoped evidence only, and
        every question must carry a page+quote that verifies on the page.
        """
        params = ctx.block.params
        chapter_title = params.get("chapter_title", ctx.chapter.title)
        objectives = params.get("objectives") or ctx.chapter.learning_objectives
        num_questions = max(1, min(8, int(params.get("num_questions") or 3)))
        difficulty = str(params.get("difficulty") or "medium")
        focus = str(params.get("focus") or "")
        evidence = ctx.chapter_evidence
        none_label = "(无)" if ctx.language == "zh" else "(none)"
        prompts = load_book_prompts("quiz", ctx.language)

        items = ctx.relevant_evidence(
            " ".join(
                part
                for part in (
                    chapter_title,
                    focus,
                    " ".join(str(o) for o in objectives),
                )
                if part
            ),
            limit=8,
        )
        if not items:
            items = evidence.items[:8]
        block = evidence_block(items, max_chars=7000)
        feedback = ""
        last_errors: list[str] = []

        for _attempt in range(2):
            user_prompt = get_book_prompt(prompts, "user").format(
                chapter_title=chapter_title,
                objectives_block="; ".join(str(o) for o in objectives) or none_label,
                difficulty=difficulty,
                num_questions=num_questions,
                evidence_block=block,
                feedback=feedback,
            )
            try:
                data = await llm_json(
                    user_prompt=user_prompt,
                    system_prompt=get_book_prompt(prompts, "system").replace(
                        "{count}", str(num_questions)
                    ),
                    max_tokens=3000,
                    temperature=0.35,
                    language=ctx.language,
                    expected_key="questions",
                    reasoning_effort="none",
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"Grounded quiz generation failed: {exc}")
                raise GenerationFailure(f"grounded quiz generation failed: {exc}") from exc

            questions, errors = self._validate_grounded_questions(
                data.get("questions") if isinstance(data, dict) else None,
                evidence,
                count=num_questions,
            )
            if not errors and questions:
                citations = [
                    q.get("evidence") for q in questions if isinstance(q.get("evidence"), dict)
                ]
                return (
                    {"questions": questions, "topic": chapter_title},
                    evidence_to_anchors(items, kb_name=str(ctx.primary_kb or "")),
                    {
                        "grounded": True,
                        "citation_count": len(citations),
                        "kb": ctx.primary_kb,
                    },
                )
            last_errors = errors or ["no valid questions returned"]
            feedback = (
                "\n上一轮未通过校验 / previous output failed checks:\n"
                + "\n".join(f"- {item}" for item in last_errors[:12])
                + "\n请重写并把每题 evidence 的 page/quote 指向本章证据。\n"
            )

        raise GenerationFailure(
            "Ungrounded quiz: questions failed verification: " + "; ".join(last_errors[:6])
        )

    @staticmethod
    def _validate_grounded_questions(
        raw: Any, evidence: Any, *, count: int
    ) -> tuple[list[dict[str, Any]], list[str]]:
        errors: list[str] = []
        out: list[dict[str, Any]] = []
        if not isinstance(raw, list) or not raw:
            return [], ["questions must be a non-empty list"]
        for index, item in enumerate(raw[:count]):
            if not isinstance(item, dict):
                errors.append(f"question[{index}] is not an object")
                continue
            question = str(item.get("question") or "").strip()
            if not question:
                errors.append(f"question[{index}] has no question text")
                continue
            raw_type = str(item.get("question_type") or "").strip().lower()
            qtype = _QUIZ_TYPE_ALIASES.get(raw_type.replace(" ", "_"), "short_answer")
            options_raw = item.get("options")
            options: dict[str, str] = {}
            if isinstance(options_raw, dict):
                options = {str(k).upper(): str(v) for k, v in options_raw.items() if str(v).strip()}
            answer = str(item.get("correct_answer") or "").strip()
            if qtype == "choice":
                if len(options) < 2:
                    errors.append(f"question[{index}] choice needs at least two options")
                answer = answer.upper()
                if not answer or answer not in options:
                    errors.append(
                        f"question[{index}] correct_answer {answer!r} is not one of the option keys"
                    )
            elif qtype == "concept":
                answer = answer.lower()
                if answer not in {"true", "false"}:
                    errors.append(f"question[{index}] concept answer must be true/false")
            if not answer:
                errors.append(f"question[{index}] has no correct_answer")

            ev = item.get("evidence")
            ev = ev if isinstance(ev, dict) else {}
            errors.extend(
                f"question[{index}]: {message}"
                for message in verify_citations(evidence, [ev] if ev else [])
            )
            explanation = str(item.get("explanation") or "").strip()
            errors.extend(
                f"question[{index}]: {message}"
                for message in inline_page_violations(explanation, evidence)
            )
            out.append(
                {
                    "question_id": str(item.get("question_id") or f"q_{index + 1}"),
                    "question": question,
                    "question_type": qtype,
                    "options": options,
                    "correct_answer": answer,
                    "explanation": explanation,
                    "difficulty": str(item.get("difficulty") or "medium"),
                    "concentration": str(item.get("concentration") or ""),
                    "evidence": ev,
                }
            )
        if len(out) != count:
            errors.append(f"expected {count} questions, got {len(out)}")
        return out, errors

    @staticmethod
    def _extract_questions(summary: dict[str, Any]) -> list[dict[str, Any]]:
        results = summary.get("results") or []
        if not isinstance(results, list):
            return []
        out: list[dict[str, Any]] = []
        for item in results:
            if not isinstance(item, dict):
                continue
            # The legacy facade derived `success` from the absence of an error
            # before handing the summary over; reading the pipeline directly,
            # we apply the same rule here.
            if "success" in item:
                if not item["success"]:
                    continue
            else:
                meta = item.get("metadata") if isinstance(item.get("metadata"), dict) else {}
                if meta.get("error"):
                    continue
            qa = item.get("qa_pair") or {}
            if not isinstance(qa, dict):
                continue
            out.append(
                {
                    "question_id": qa.get("question_id", ""),
                    "question": qa.get("question", ""),
                    "question_type": qa.get("question_type", "written"),
                    "options": qa.get("options") or {},
                    "correct_answer": qa.get("correct_answer", ""),
                    "explanation": qa.get("explanation", ""),
                    "difficulty": qa.get("difficulty", ""),
                    "concentration": qa.get("concentration", ""),
                }
            )
        return out


__all__ = ["QuizGenerator"]
