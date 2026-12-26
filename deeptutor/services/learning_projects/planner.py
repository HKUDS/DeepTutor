"""Ask the learner's own model for a connected plan and validate it before saving."""

from __future__ import annotations

import asyncio
import json
import re
import secrets
import time
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel

from deeptutor.services.learning_projects.models import (
    Assignment,
    Check,
    Draft,
    LearningProject,
    Milestone,
    ProgressSnapshot,
    ProjectIntent,
    ProjectRequest,
    StoredProject,
    validate_links,
)
from deeptutor.services.learning_projects.progress import build_progress_snapshot, study_focus
from deeptutor.utils.json_parser import parse_json_response


class ModelUnavailable(Exception):
    """No usable completion. A failed model request never counts against the learner."""


class InvalidPlan(Exception):
    """The requested subjects need clarification or the response is incomplete."""


def _resolve_model():
    from deeptutor.multi_user.context import get_current_user
    from deeptutor.multi_user.learning_access import apply_learning_policy
    from deeptutor.multi_user.model_access import allowed_llm_options, apply_allowed_llm_selection
    from deeptutor.services.model_selection.runtime import resolve_llm_config_for_selection

    if get_current_user().is_admin:
        return resolve_llm_config_for_selection(None)
    apply_learning_policy({"capability": "chat"})
    selected = allowed_llm_options().get("active")
    if not selected:
        raise PermissionError("No assigned project model")
    return resolve_llm_config_for_selection(apply_allowed_llm_selection(selected))


async def ask_model(instruction: str, data: dict[str, Any], schema: type[BaseModel]) -> str:
    from deeptutor.services.llm.factory import complete_with_config

    try:
        config = await asyncio.to_thread(_resolve_model)
        # Constrain local generation when the provider supports a grammar. The
        # common client removes JSON mode for providers that only accept text.
        response_format: dict[str, Any] = {"type": "json_object"}
        if config.binding == "ollama":
            shape = schema.model_json_schema()
            for field, source in (("checks", "tasks"), ("solutions", "problems")):
                if field in shape["properties"]:
                    count = len(data[source])
                    shape["properties"][field].update(minItems=count, maxItems=count)
            if schema is Draft:
                names = data["subject_names"]
                shape["properties"]["subjects"].update(minItems=len(names), maxItems=len(names))
                shape["$defs"]["Subject"]["properties"]["name"]["enum"] = names
                shape["$defs"]["Assignment"]["properties"]["subjects"]["items"]["enum"] = names
                if "revision" in data:
                    count = data["revision"]["remaining"]
                    shape["properties"]["milestones"].update(minItems=count, maxItems=count)
                else:
                    shape["properties"]["milestones"].update(minItems=3, maxItems=6)
            response_format = {
                "type": "json_schema",
                "json_schema": {"name": schema.__name__, "schema": shape},
            }
        return await asyncio.wait_for(
            complete_with_config(
                config,
                system_prompt=instruction,
                prompt=json.dumps(data, ensure_ascii=False),
                max_retries=0,
                response_format=response_format,
            ),
            timeout=100,
        )
    except PermissionError:
        raise
    except Exception as exc:
        raise ModelUnavailable from exc


class Solutions(BaseModel):
    solutions: list[Literal["A", "B", "C", "?"]]


class Assessments(BaseModel):
    checks: list[Check]


def _with_check(task: Assignment, check: Check) -> Milestone:
    choices = [check.correct, *check.distractors]
    secrets.SystemRandom().shuffle(choices)
    return Milestone(**task.model_dump(), id=uuid4().hex, question=check.question, choices=choices)


async def _questions(tasks: list[Assignment]) -> list[Check]:
    """Keep the plan, regenerating only questions that fail a blind second check."""
    from deeptutor.services.learning_projects.prompts import QUESTIONS, QUESTIONS_ZH, VERIFY

    confirmed: dict[int, Check] = {}
    for _ in range(3):
        pending = [i for i in range(len(tasks)) if i not in confirmed]
        data = {"tasks": [tasks[i].task for i in pending]}
        count = len(pending)
        chinese = any(re.search(r"[\u3400-\u9fff]", task) for task in data["tasks"])
        question_prompt = (
            QUESTIONS_ZH + f"共有 {count} 个阶段，必须按顺序返回 {count} 道题。"
            if chinese
            else QUESTIONS + f" Return exactly {count} checks, one per task."
        )
        raw = await ask_model(question_prompt, data, Assessments)
        try:
            checks = Assessments.model_validate(parse_json_response(raw, fallback=None)).checks
            if len(checks) != len(pending):
                continue
            problems = []
            for index, check in zip(pending, checks, strict=True):
                step = _with_check(tasks[index], check)
                problems.append(
                    {
                        "question": check.question,
                        "choices": dict(zip("ABC", step.choices, strict=True)),
                    }
                )
            raw = await ask_model(
                VERIFY + f" Return exactly {count} letters.", {"problems": problems}, Solutions
            )
            answers = Solutions.model_validate(parse_json_response(raw, fallback=None)).solutions
        except ValueError:
            continue
        if len(answers) != len(pending):
            continue
        for i, check, problem, answer in zip(pending, checks, problems, answers, strict=True):
            if answer != "?" and problem["choices"][answer] == check.correct:
                confirmed[i] = check
        if len(confirmed) == len(tasks):
            return [confirmed[i] for i in range(len(tasks))]
    raise InvalidPlan


def _assemble(
    request: ProjectRequest,
    draft: Draft,
    checks: list[Check],
    snapshot: ProgressSnapshot,
    previous: StoredProject | None,
    update: str,
) -> StoredProject:
    current = previous.project if previous else None
    locked = current.milestones[: current.completed] if current else []
    if current and (
        len(draft.milestones) != len(current.milestones) - len(locked)
        or {s.name for s in draft.subjects} != {s.name for s in current.subjects}
    ):
        raise ValueError("Invalid revision")
    steps = [_with_check(task, check) for task, check in zip(draft.milestones, checks, strict=True)]
    if not request.example:
        chinese = bool(re.search(r"[\u3400-\u9fff]", request.prompt))
        for subject in draft.subjects:
            focus = study_focus(snapshot, subject.name, chinese=chinese)
            if focus:
                subject.starting_point = focus
    keys = {step.id: previous.answer_keys[step.id] for step in locked} if previous else {}
    keys.update({step.id: check.correct for step, check in zip(steps, checks, strict=True)})
    now = time.time()
    project = LearningProject(
        id=current.id if current else uuid4().hex,
        prompt=request.prompt,
        example=request.example,
        use_progress=request.use_progress,
        snapshot=snapshot,
        created_at=current.created_at if current else now,
        updated_at=now,
        update=update,
        title=current.title if current else draft.title,
        outcome=current.outcome if current else draft.outcome,
        subjects=draft.subjects,
        milestones=locked + steps,
        attempts=current.attempts if current else [],
    )
    return StoredProject(project=project, answer_keys=keys)


async def plan_project(
    request: ProjectRequest, previous: StoredProject | None = None, update: str = ""
) -> StoredProject:
    from deeptutor.services.learning_projects.prompts import DISCOVER, DISCOVER_ZH, PLAN_EN, PLAN_ZH
    from deeptutor.services.settings.interface_settings import get_response_language

    current = previous.project if previous else None
    chinese = bool(re.search(r"[\u3400-\u9fff]", request.prompt))
    names: list[str] = []
    product = ""
    if current:
        names = [s.name for s in current.subjects]
        product = current.outcome
    elif not request.example:
        # Discover disciplines before looking up progress. A goal can imply
        # statistics without containing the word "statistics" itself.
        raw = await ask_model(
            DISCOVER_ZH if chinese else DISCOVER, {"goal": request.prompt}, ProjectIntent
        )
        try:
            intent = ProjectIntent.model_validate(parse_json_response(raw, fallback=None))
        except ValueError as exc:
            raise InvalidPlan from exc
        names = list(dict.fromkeys(intent.subjects))
        product = intent.product
        if len({name.casefold() for name in names}) < 2:
            raise InvalidPlan
    query = [request.prompt, update, *names]
    snapshot = (
        await asyncio.to_thread(build_progress_snapshot, " ".join(query))
        if request.use_progress
        else ProgressSnapshot()
    )
    if request.example:
        from deeptutor.services.learning_projects.example import attention_example

        draft, checks = attention_example(snapshot, request.prompt, current)
        return _assemble(request, draft, checks, snapshot, previous, update)

    # Board titles and notes stay local. Only the open workload count is sent.
    data: dict[str, Any] = {
        "goal": request.prompt,
        "subject_names": names,
        "suggested_product": product,
        "reply_language": "zh" if chinese else get_response_language(),
        "progress": snapshot.model_dump(
            exclude={"topics": {"__all__": {"path_id"}}, "tasks": True}
        ),
        "open_tasks": sum(not item.endswith("(done)") for item in snapshot.tasks),
    }
    if current:
        data["revision"] = {
            "title": current.title,
            "outcome": current.outcome,
            "subject_names": [subject.name for subject in current.subjects],
            "remaining": len(current.milestones) - current.completed,
            "accepted": [step.title for step in current.milestones[: current.completed]],
            "previous_tasks": [step.title for step in current.milestones[current.completed :]],
            "latest_feedback": current.attempts[-1].feedback if current.attempts else "",
            "update": update,
        }

    instruction = (
        PLAN_ZH
        + "\n请逐字保留 subject_names 列出的全部学科名。明确说明应该先练什么，不能推测已有能力。"
        if chinese
        else PLAN_EN + "\nUse all and only the exact subject_names provided."
    )
    for attempt in range(3):
        raw = await ask_model(instruction, data, Draft)
        try:
            parsed = parse_json_response(raw, fallback=None)
            if isinstance(parsed, dict) and parsed.get("clarify") is True:
                raise InvalidPlan
            draft = Draft.model_validate(parsed)
            if {s.name for s in draft.subjects} != set(names):
                raise ValueError("The plan lost one of the requested subjects")
            locked = current.milestones[: current.completed] if current else []
            if current and len(draft.milestones) != len(current.milestones) - len(locked):
                raise ValueError("Invalid number of remaining steps")
            validate_links(draft.subjects, [*locked, *draft.milestones])
        except ValueError as exc:
            if attempt == 2:
                raise InvalidPlan from exc
            data["retry"] = (
                "上一稿不合格。最后一步必须综合使用所有列出的学科，"
                "逐字使用学科名。每个任务至少关联两门学科。"
                "修订时严格遵守 remaining 指定的数量。"
                if chinese
                else "Rebuild the plan. Use unique subject names and milestone titles. "
                "Every task needs two different exact subject names, and a measurable acceptance check. "
                "Integrate ALL subjects in the final step. Check all required fields and counts. "
                "Use simple independent cases, not experimental results."
            )
            continue
        checks = await _questions(draft.milestones)
        return _assemble(request, draft, checks, snapshot, previous, update)
    raise InvalidPlan
