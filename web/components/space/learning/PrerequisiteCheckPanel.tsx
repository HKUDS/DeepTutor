"use client";

import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import type { MasteryTopic, PrerequisiteCandidate } from "@/lib/learning-api";
import {
  fetchPrerequisiteCandidates,
  updatePrerequisiteCheck,
} from "@/lib/mastery-prerequisite-checks";
import { notify } from "@/lib/notifications";
import { randomUuid } from "@/lib/random-uuid";

const reasons: Record<PrerequisiteCandidate["reason"], string> = {
  recent_failure: "Recent assessment needs improvement",
  review_due: "Review is due",
  visual_evidence_needed: "Visual assessment still needed",
  learner_declared: "Learner marked this as mastered",
  unassessed: "No assessment evidence yet",
  previously_assessed: "Previously assessed",
  gate_not_met: "Mastery requirements still pending",
};

export function PrerequisiteCheckPanel({
  topic,
  originId,
  sessionId,
  disabled,
  refreshTopic,
  acceptTopic,
}: {
  topic: MasteryTopic;
  originId: string;
  sessionId?: string;
  disabled: boolean;
  refreshTopic: () => void;
  acceptTopic: (topic: MasteryTopic) => void;
}) {
  const { t } = useTranslation();
  const check = topic.prerequisite_check;
  const point = topic.map.modules.flatMap((module) => module.knowledge_points)
    .find((item) => item.id === originId);
  const hasPrerequisites = Boolean(point?.prerequisite_ids?.length);
  const [data, setData] = useState<Awaited<ReturnType<typeof fetchPrerequisiteCandidates>> | null>(null);
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const busyRef = useRef(false);

  useEffect(() => {
    if (!open || check || !originId || !hasPrerequisites) return;
    const controller = new AbortController();
    void fetchPrerequisiteCandidates(topic.path_id, originId, { signal: controller.signal })
      .then((result) => {
        if (!controller.signal.aborted) setData(result);
      })
      .catch((error: unknown) => {
        if (!controller.signal.aborted) {
          notify(error instanceof Error ? error.message : t("Could not load prerequisite checks"), { tone: "error" });
          setOpen(false);
        }
      });
    return () => controller.abort();
  }, [check, hasPrerequisites, open, originId, topic.path_id, topic.path_revision, t]);

  if (!check && !hasPrerequisites) return null;
  const candidates = data?.origin_id === originId && data.path_revision === topic.path_revision ? data.candidates : [];
  const pending = topic.next.action === "answer_pending";
  const checkOwner = check?.status === "returning" ? check.return_session_id : check?.check_session_id;
  const detached = Boolean(check && (!checkOwner || checkOwner !== sessionId));
  const unavailable = disabled || pending || busy || !sessionId;
  const canResume = Boolean(sessionId) && !disabled && !busy && (!pending || topic.next.knowledge_point_id === check?.focus_id);

  async function change(action: "start" | "resume" | "return" | "cancel", candidate?: PrerequisiteCandidate) {
    if (!sessionId || (action === "resume" ? !canResume : unavailable) || busyRef.current) return;
    busyRef.current = true;
    setBusy(true);
    try {
      const updated = await updatePrerequisiteCheck(topic.path_id, {
        action,
        request_id: randomUuid(),
        expected_revision: topic.path_revision,
        session_id: sessionId,
        ...(candidate ? { origin_id: originId, prerequisite_id: candidate.knowledge_point_id } : { check_id: check?.check_id }),
      });
      acceptTopic(updated);
      setOpen(false);
    } catch (error) {
      notify(error instanceof Error ? error.message : t("Could not update prerequisite check"), { tone: "error" });
    } finally {
      busyRef.current = false;
      setBusy(false);
      refreshTopic();
    }
  }

  return (
    <div className="mx-auto w-full max-w-[900px] px-4 sm:px-7">
      <div className="mb-2 rounded-lg border border-[var(--border)] px-3 py-2 text-sm">
        {check ? (
          <>
            <p className="font-medium">
              {check.status === "stale" ? t("The prerequisite relationship changed") : check.status === "returning" ? t("Returning to {{name}}", { name: check.origin_name }) : t("Checking prerequisite {{name}}", { name: check.prerequisite_name })}
            </p>
            {check.status === "checking" && !detached && (
              <p className="mt-1 text-xs text-[var(--muted-foreground)]">
                {t("Ask your tutor to check this prerequisite. You can return to {{name}} when ready.", { name: check.origin_name })}
                {check.latest_result && ` ${check.latest_result.result === "correct" ? t("Latest check: correct") : t("Latest check: needs practice")}`}
                {check.latest_result && !check.assessed_mastered && ` ${t("Mastery requirements still pending")}`}
                {check.latest_result?.assessment_scope === "covered_sources" && ` ${t("Assessment limited to covered material")}`}
              </p>
            )}
            <div className="mt-2 flex flex-wrap gap-2">
              {check.status !== "stale" && (detached || check.status === "checking") && (
                <button className="rounded-md border border-[var(--border)] px-2 py-1 text-xs disabled:opacity-50" disabled={detached ? !canResume : unavailable} onClick={() => void change(detached ? "resume" : "return")}>
                  {detached ? t("Continue here") : t("Return to original objective")}
                </button>
              )}
              <button className="rounded-md border border-[var(--border)] px-2 py-1 text-xs disabled:opacity-50" disabled={unavailable} onClick={() => void change("cancel")}>
                {check.status === "returning" ? t("Finish returning") : t("Cancel prerequisite check")}
              </button>
            </div>
          </>
        ) : (
          <>
            <button className="text-xs font-medium text-[var(--primary)] disabled:opacity-50" disabled={disabled || pending || busy} onClick={() => setOpen((value) => !value)} aria-expanded={open}>
              {t("Check prerequisites")}
            </button>
            {open && (
              <ul className="mt-2 flex flex-col gap-2">
                {(!data || data.origin_id !== originId || data.path_revision !== topic.path_revision) && <li className="text-xs text-[var(--muted-foreground)]">{t("Loading prerequisite checks…")}</li>}
                {candidates.map((candidate) => (
                  <li key={candidate.knowledge_point_id} className="flex items-center justify-between gap-3">
                    <div className="min-w-0">
                      <p className="break-words">{candidate.name}</p>
                      <p className="text-xs text-[var(--muted-foreground)]">{t(reasons[candidate.reason])}</p>
                    </div>
                    <button className="shrink-0 rounded-md border border-[var(--border)] px-2 py-1 text-xs disabled:opacity-50" disabled={unavailable} onClick={() => void change("start", candidate)}>
                      {t("Start check")}
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </>
        )}
        {pending && <p className="mt-1 text-xs text-[var(--muted-foreground)]">{t("Finish or skip the pending question before changing the prerequisite check.")}</p>}
        {!sessionId && <p className="mt-1 text-xs text-[var(--muted-foreground)]">{t("Start a conversation first")}</p>}
      </div>
    </div>
  );
}
