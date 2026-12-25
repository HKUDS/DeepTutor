"use client";

import { useState } from "react";
import { useTranslation } from "react-i18next";
import {
  fetchMasteryTopicIndex,
  type MasteryTopicLabel,
  type PriorLearningCandidate,
  type PriorLearningReference,
} from "@/lib/learning-api";
import { PRIOR_LEARNING_PAGE_SIZE, previewPriorLearning } from "@/lib/mastery-prior-learning";
import { knowledgeTypeLabel } from "./format";

const key = (reference: PriorLearningReference) => `${reference.path_id}/${reference.knowledge_point_id}`;
const evidenceLabels = {
  quantitative: "Independent answer",
  qualitative: "Qualitative",
  assisted: "Assisted",
  self_report: "Learner declaration",
  unknown: "Unknown",
} as const;

export function PriorLearningSelection({ goal, selected, onChange }: {
  goal: string;
  selected: PriorLearningReference[];
  onChange: (references: PriorLearningReference[]) => void;
}) {
  const { t } = useTranslation();
  const [topics, setTopics] = useState<MasteryTopicLabel[] | null>(null);
  const [chosen, setChosen] = useState<string[]>([]);
  const [candidates, setCandidates] = useState<PriorLearningCandidate[]>([]);
  const [offset, setOffset] = useState(0);
  const [remaining, setRemaining] = useState(0);
  const [previewGoal, setPreviewGoal] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(false);

  const load = async () => {
    setBusy(true);
    setError(false);
    try {
      setTopics(await fetchMasteryTopicIndex());
    } catch {
      setError(true);
    } finally {
      setBusy(false);
    }
  };
  const preview = async () => {
    setBusy(true);
    setError(false);
    onChange([]);
    setCandidates([]);
    try {
      const page = await previewPriorLearning(chosen, goal);
      setCandidates(page.candidates);
      setRemaining(page.remaining);
      setOffset(PRIOR_LEARNING_PAGE_SIZE);
      setPreviewGoal(goal);
    } catch {
      setError(true);
    } finally {
      setBusy(false);
    }
  };

  const loadMore = async () => {
    setBusy(true);
    setError(false);
    try {
      const page = await previewPriorLearning(chosen, goal, offset);
      setCandidates((current) => {
        const shown = new Set(current.map((item) => key(item.reference)));
        return [...current, ...page.candidates.filter((item) => !shown.has(key(item.reference)))];
      });
      setRemaining(page.remaining);
      setOffset(offset + PRIOR_LEARNING_PAGE_SIZE);
    } catch {
      setError(true);
    } finally {
      setBusy(false);
    }
  };

  return (
    <fieldset className="mt-5 space-y-3 rounded-xl border border-[var(--border)] p-3" disabled={busy}>
      <legend className="px-1 text-sm font-medium">{t("Reference previous learning")}</legend>
      <p className="text-xs text-[var(--muted-foreground)]">
        {t("Choose evidence to help plan your outline. New goals keep their own assessments.")}
      </p>
      {topics === null ? (
        <button type="button" className="text-sm text-[var(--primary)]" onClick={() => void load()}>
          {t("Choose topics")}
        </button>
      ) : (
        <>
          <div className="max-h-36 space-y-1 overflow-y-auto">
            {topics.map((topic) => (
              <label key={topic.path_id} className="flex items-center gap-2 text-sm">
                <input type="checkbox" checked={chosen.includes(topic.path_id)}
                  disabled={!chosen.includes(topic.path_id) && chosen.length >= 4}
                  onChange={(event) => {
                    setChosen(event.target.checked ? [...chosen, topic.path_id] : chosen.filter((id) => id !== topic.path_id));
                    setCandidates([]);
                    onChange([]);
                  }} />
                {topic.name}
              </label>
            ))}
          </div>
          <button type="button" className="text-sm text-[var(--primary)] disabled:opacity-40" disabled={!chosen.length} onClick={() => void preview()}>
            {t("Preview evidence")}
          </button>
        </>
      )}
      {busy && <p role="status" className="text-xs">{t("Loading")}</p>}
      {error && <p role="alert" className="text-xs text-red-600">{t("Could not load evidence. Please retry.")}</p>}
      {previewGoal === goal && candidates.map((candidate) => {
        const checked = selected.some((item) => key(item) === key(candidate.reference));
        return (
          <label key={key(candidate.reference)} className="flex items-start gap-2 rounded-lg border border-[var(--border)] p-2 text-sm">
            <input type="checkbox" checked={checked}
              disabled={candidate.source_status === "unavailable" || (!checked && selected.length >= 8)}
              onChange={(event) => onChange(event.target.checked ? [...selected, candidate.reference] : selected.filter((item) => key(item) !== key(candidate.reference)))} />
            <span className="min-w-0">
              <span className="block font-medium">{candidate.path_name} · {candidate.knowledge_point_name}</span>
              <span className="block text-xs text-[var(--muted-foreground)]">
                {knowledgeTypeLabel(candidate.knowledge_type, t)} · {t(evidenceLabels[candidate.evidence_kind])}
                {candidate.mastery_source === "system" && ` · ${t("Mastered")}`}
                {candidate.mastery_source === "learner" && ` · ${t("Learner declaration")}`}
                {candidate.latest_at !== null && ` · ${new Date(candidate.latest_at * 1000).toLocaleDateString()}`}
                {candidate.latest_result === "correct" && ` · ${t("Correct")}`}
                {candidate.latest_result === "incorrect" && ` · ${t("Incorrect")}`}
                {candidate.latest_result === "partial" && ` · ${t("Partial")}`}
              </span>
              <span className="block text-xs text-[var(--muted-foreground)]">
                {t("Independent correct / failed: {{correct}} / {{failed}}", { correct: candidate.independent_correct_count, failed: candidate.independent_failure_count })}
                {candidate.review_due && ` · ${t("Ready now")}`}
                {candidate.source_status === "unknown" && ` · ${t("Historical source unverified")}`}
                {candidate.source_status === "unavailable" && ` · ${t("Unavailable")}`}
                {candidate.assessment_scope === "covered_sources" && ` · ${t("Partial")}`}
              </span>
            </span>
          </label>
        );
      })}
      {previewGoal === goal && candidates.length > 0 && remaining > 0 && (
        <button type="button" className="text-sm text-[var(--primary)]" onClick={() => void loadMore()}>
          {t("Load more")} ({remaining})
        </button>
      )}
    </fieldset>
  );
}
