"""Optional module checks, backed by existing mastery assessment receipts."""

from __future__ import annotations

import uuid

from deeptutor.learning.evidence_projection import (
    attempt_result,
    latest_question_attempts_by_objective,
)
from deeptutor.learning.lesson_evidence import objective_fingerprint
from deeptutor.learning.models import (
    InteractionStatus,
    LearningProgress,
    MasteryInteraction,
    ModuleCheckCriterion,
    ModuleCheckRun,
)
from deeptutor.learning.policy import QUALITATIVE_TYPES, is_mastered


class ModuleCheckError(ValueError):
    pass


def current_status(progress: LearningProgress, run: ModuleCheckRun) -> str:
    if run.status in {"stale", "cancelled"}:
        return run.status
    module = next((item for item in progress.modules if item.id == run.module_id), None)
    if module is None:
        return "stale"
    point_ids = {point.id for point in module.knowledge_points}
    selected_ids = {criterion.knowledge_point_id for criterion in run.criteria}
    if not selected_ids <= point_ids or (run.full_scope and selected_ids != point_ids):
        return "stale"
    if any(
        objective_fingerprint(progress, criterion.knowledge_point_id)
        != criterion.objective_fingerprint
        for criterion in run.criteria
    ):
        return "stale"
    return run.status


def run_for_session(progress: LearningProgress, session_id: str) -> ModuleCheckRun | None:
    if not session_id:
        return None
    return next((run for run in progress.module_checks if run.session_id == session_id), None)


def open_run_for_session(progress: LearningProgress, session_id: str) -> ModuleCheckRun | None:
    """The check this conversation is still reserved for, in progress or paused.

    A finished, cancelled or stale check cannot be resumed. Its results stay as
    history, and the conversation continues as an ordinary one.
    """
    run = run_for_session(progress, session_id)
    if run is None or current_status(progress, run) not in {"in_progress", "paused"}:
        return None
    return run


def session_has_open_check(store, session_id: str) -> bool:
    """Whether the path this conversation follows still reserves it for a check."""
    path_id = store.path_id_for_session(session_id)
    progress = store.load(path_id) if path_id else None
    return progress is not None and open_run_for_session(progress, session_id) is not None


def pending_belongs_to(run: ModuleCheckRun, pending) -> bool:
    if pending is None:
        return False
    ids = {question.question_id for question in pending.questions or [pending]}
    return any(ids.intersection(criterion.question_ids) for criterion in run.criteria)


def criterion_result(
    progress: LearningProgress, criterion: ModuleCheckCriterion, *, session_id: str
) -> dict:
    """Read actual native receipts. Never infer a result from a mastery gate."""
    if criterion.kind == "qualitative":
        evidence = next(
            (
                item
                for item in reversed(progress.learning_evidence)
                if item.evidence_id in criterion.evidence_ids
                and item.knowledge_point_id == criterion.knowledge_point_id
                and item.assessment_type == "qualitative"
                and item.session_id == session_id
            ),
            None,
        )
        if evidence is not None:
            result = (
                "partial_coverage"
                if evidence.assessment_scope == "covered_sources"
                else "qualitative_correct"
                if evidence.result == "correct"
                else evidence.result
            )
            return {
                "result": result,
                "feedback": evidence.feedback,
                "receipt_id": evidence.evidence_id,
            }
        if criterion.evidence_ids:
            return {"result": "invalidated"}
        return {"result": "unchecked"}

    attempts = [
        item
        for item in latest_question_attempts_by_objective(progress).get(
            criterion.knowledge_point_id, []
        )
        if item.question_id in criterion.question_ids
    ]
    attempt = next((item for item in reversed(attempts) if not item.voided), None)
    if attempt is None:
        return {"result": "invalidated" if attempts else "unchecked"}
    evidence = next(
        (
            item
            for item in reversed(progress.learning_evidence)
            if item.question_id == attempt.question_id
            and item.knowledge_point_id == criterion.knowledge_point_id
            and item.assessment_type in {"quiz", "review"}
        ),
        None,
    )
    if evidence is None or evidence.session_id != session_id:
        return {"result": "invalidated"}
    independent = (
        attempt.independent
        and not attempt.assistance_used
        and not attempt.completes_question_id
        and not attempt.visual_context.get("hints_used")
        and not evidence.hints_used
    )
    if attempt_result(attempt) == "correct":
        if criterion.kind == "visual" and (
            evidence.visual_context.get("task") != criterion.visual_task
            or evidence.visual_context.get("key_status") != "verified"
        ):
            result = "unverified"
        else:
            result = "independent_correct" if independent else "assisted_correct"
    else:
        result = attempt_result(attempt)
    return {
        "result": result,
        "feedback": evidence.feedback,
        "receipt_id": attempt.question_id,
    }


def project_check(progress: LearningProgress, run: ModuleCheckRun, *, detail: bool = True) -> dict:
    criteria = [
        {
            "criterion_id": criterion.criterion_id,
            "knowledge_point_id": criterion.knowledge_point_id,
            "name": criterion.name,
            "kind": criterion.kind,
            "visual_task": criterion.visual_task,
            **criterion_result(progress, criterion, session_id=run.session_id),
            "question_ids": criterion.question_ids,
            "evidence_ids": criterion.evidence_ids,
        }
        for criterion in run.criteria
    ]
    unchecked = {"unchecked", "invalidated", "unverified", "partial_coverage"}
    payload = {
        "run_id": run.run_id,
        "module_id": run.module_id,
        "module_name": run.module_name,
        "session_id": run.session_id,
        "status": current_status(progress, run),
        "full_scope": run.full_scope,
        "start_revision": run.start_revision,
        "path_revision": progress.version,
        "created_at": run.created_at,
        "total": len(criteria),
        "checked": sum(row["result"] not in unchecked for row in criteria),
        "independent_correct": sum(row["result"] == "independent_correct" for row in criteria),
        "qualitative_correct": sum(row["result"] == "qualitative_correct" for row in criteria),
        "has_pending_question": pending_belongs_to(run, progress.pending_question),
    }
    if detail:
        payload["criteria"] = criteria
    return payload


def latest_checks(progress: LearningProgress) -> list[dict]:
    latest: dict[str, ModuleCheckRun] = {}
    for run in reversed(progress.module_checks):
        if run.module_id not in latest or current_status(progress, run) == "in_progress":
            latest[run.module_id] = run
    return [project_check(progress, run, detail=False) for run in latest.values()]


def start_check(store, path_id: str, module_id: str, request_id: str, objective_ids: list[str]):
    def start(tx):
        progress = tx.progress
        for run in progress.module_checks:
            if run.request_id != request_id:
                continue
            prior_ids = {criterion.knowledge_point_id for criterion in run.criteria}
            same_scope = set(objective_ids) == prior_ids if objective_ids else run.full_scope
            if run.module_id != module_id or not same_scope:
                raise ModuleCheckError("The request belongs to a different check.")
            return run
        module = next((item for item in progress.modules if item.id == module_id), None)
        if module is None or not module.knowledge_points:
            raise ModuleCheckError("The module is no longer available.")
        all_ids = {point.id for point in module.knowledge_points}
        selected = set(objective_ids) or all_ids
        if not selected <= all_ids:
            raise ModuleCheckError("A check can only cover knowledge points of its module.")
        for run in progress.module_checks:
            if current_status(progress, run) == "in_progress":
                raise ModuleCheckError("Pause or finish the current module check first.")
        if progress.pending_question is not None or tx.active_interaction() is not None:
            raise ModuleCheckError(
                "Answer or skip the current question before starting a module check."
            )
        if not all(is_mastered(progress, point) for point in module.knowledge_points):
            raise ModuleCheckError("Finish learning this module before starting a module check.")
        run_id = uuid.uuid4().hex
        criteria = []
        for point in module.knowledge_points:
            if point.id not in selected:
                continue
            kind = "qualitative" if point.type in QUALITATIVE_TYPES else "quiz"
            for criterion_kind, visual_task in [
                (kind, ""),
                *[("visual", task) for task in point.required_visual_tasks],
            ]:
                criteria.append(
                    ModuleCheckCriterion(
                        criterion_id=uuid.uuid4().hex,
                        knowledge_point_id=point.id,
                        name=point.name,
                        objective_fingerprint=objective_fingerprint(progress, point.id),
                        kind=criterion_kind,
                        visual_task=visual_task,
                    )
                )
        run = ModuleCheckRun(
            run_id=run_id,
            request_id=request_id,
            module_id=module_id,
            module_name=module.name,
            session_id=f"module_check_{run_id}",
            start_revision=tx.base_revision,
            full_scope=selected == all_ids,
            criteria=criteria,
        )
        progress.module_checks.append(run)
        tx.emit("module_check.started", {"run_id": run.run_id, "module_id": module_id})
        return run

    return store.mutate(path_id, start)


def change_check(store, path_id: str, run_id: str, action: str):
    def change(tx):
        progress = tx.progress
        run = next((item for item in progress.module_checks if item.run_id == run_id), None)
        if run is None:
            raise KeyError(run_id)
        target = {
            "resume": "in_progress",
            "pause": "paused",
            "finish": "finished",
            "cancel": "cancelled",
        }[action]
        status = current_status(progress, run)
        if status == target and action != "resume":
            return run
        if status == "stale" and action == "cancel":
            pass
        elif status not in {"in_progress", "paused"}:
            raise ModuleCheckError("This module check has ended or its scope changed.")
        if pending_belongs_to(run, progress.pending_question) and action != "resume":
            raise ModuleCheckError("Answer or skip the pending module check question first.")
        if action == "resume":
            if any(
                item is not run and current_status(progress, item) == "in_progress"
                for item in progress.module_checks
            ):
                raise ModuleCheckError("Pause or finish the other module check first.")
            if progress.pending_question is not None and not pending_belongs_to(
                run, progress.pending_question
            ):
                raise ModuleCheckError(
                    "Answer or skip the current question before resuming the module check."
                )
        if status == target:
            return run
        run.status = target
        tx.emit(f"module_check.{target}", {"run_id": run_id, "module_id": run.module_id})
        return run

    return store.mutate(path_id, change)


def _open_run(progress: LearningProgress, session_id: str) -> ModuleCheckRun | None:
    run = open_run_for_session(progress, session_id)
    if run is not None and run.status != "in_progress":
        raise ModuleCheckError("Resume this module check or use another learning session.")
    return run


def guard_question_session(
    progress: LearningProgress, interaction: MasteryInteraction | None, *, session_id: str
) -> None:
    """Preserve native cross-session questions except for dedicated module checks."""
    if interaction is None:
        return
    caller_run = open_run_for_session(progress, session_id)
    if caller_run is not None and not pending_belongs_to(caller_run, interaction.question):
        raise ModuleCheckError(
            "Return to the original learning conversation to answer, or explicitly skip "
            "the unrelated pending question before continuing the module check."
        )
    for run in progress.module_checks:
        if pending_belongs_to(run, interaction.question) and run.session_id != session_id:
            raise ModuleCheckError(
                "Resume the original module check or explicitly skip its pending question first."
            )


def mark_module_check_help(tx, kp_id: str, *, delivered_at: float) -> None:
    """Mark actual delivered teaching on still-unanswered check questions."""
    active = tx.active_interaction()
    if active is None or not any(
        pending_belongs_to(run, active.question) for run in tx.progress.module_checks
    ):
        return
    submitted = set(active.answers)
    if not active.question.questions and active.status == InteractionStatus.ANSWERED:
        submitted.add(active.question.question_id)
    for result in active.result.get("results", [active.result]):
        if result.get("final") is False:
            submitted.discard(result.get("question_id", active.question.question_id))
    changed = False
    for question in active.question.questions or [active.question]:
        if (
            question.knowledge_point_id == kp_id
            and question.question_id not in submitted
            and question.created_at < delivered_at
            and not question.assistance_used
        ):
            question.assistance_used = True
            changed = True
    if changed:
        tx.put_interaction(active)
        tx.progress.pending_question = active.question


def bind_questions(tx, questions, *, session_id: str) -> None:
    run = _open_run(tx.progress, session_id)
    if run is None:
        return
    assigned = set()
    for question in questions:
        visual_task = str(question.visual_context.get("task") or "")
        kind = "visual" if visual_task else "quiz"
        criterion = next(
            (
                item
                for item in run.criteria
                if item.knowledge_point_id == question.knowledge_point_id
                and item.kind == kind
                and item.visual_task == visual_task
            ),
            None,
        )
        if criterion is None or criterion.criterion_id in assigned:
            raise ModuleCheckError(
                "Each module check question must match a distinct planned assessment."
            )
        if criterion_result(tx.progress, criterion, session_id=session_id)["result"] not in {
            "unchecked",
            "invalidated",
            "unverified",
            "partial",
        }:
            raise ModuleCheckError(
                "This module check item already has a result. Choose an unchecked item."
            )
        if question.question_id not in criterion.question_ids:
            criterion.question_ids.append(question.question_id)
        assigned.add(criterion.criterion_id)
    tx.touch()


def qualitative_criterion(progress: LearningProgress, session_id: str, kp_id: str):
    run = _open_run(progress, session_id)
    if run is None:
        return None
    criterion = next(
        (
            item
            for item in run.criteria
            if item.kind == "qualitative" and item.knowledge_point_id == kp_id
        ),
        None,
    )
    if criterion is None:
        raise ModuleCheckError("This objective has no planned qualitative module check.")
    if progress.pending_question is not None:
        raise ModuleCheckError("Complete the pending question before starting a qualitative check.")
    return criterion
