import { useTranslation } from "react-i18next";

import type { NextStep } from "@/lib/learning-api";

/**
 * How far the current objective is from passing, in one quiet line.
 *
 * Same reading as the evidence view's gate bar: a qualitative gate is passed
 * or not, so quiz accuracy is never shown as progress toward it.
 */
export function WaypointGate({ step }: { step: NextStep }) {
  const { t } = useTranslation();
  if (!step.knowledge_point_id || !step.gate) return null;
  const mastered = step.status === "mastered";
  const quantitative = step.gate === "quantitative";
  const pct = Math.round(step.mastery * 100);
  const target = Math.round(step.threshold * 100);
  const label = quantitative
    ? t("Current objective: {{pct}}% of the {{target}}% needed", { pct, target })
    : t("Qualitative gate: explain it in your own words");
  return (
    <div
      className="mx-auto flex w-full max-w-[900px] items-center gap-2.5 px-4 pb-1 pt-1.5 text-[11.5px] leading-4 text-[var(--muted-foreground)] sm:px-7"
      title={label}
    >
      <span className="min-w-0 truncate">{step.knowledge_point_name}</span>
      {quantitative ? (
        <>
          <span
            role="progressbar"
            aria-label={label}
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={pct}
            className="relative h-1 w-16 shrink-0 overflow-hidden rounded-full bg-[var(--accent)] sm:w-24"
          >
            <span
              className={`absolute inset-y-0 left-0 ${mastered ? "bg-[var(--primary)]" : "bg-[var(--muted-foreground)]"}`}
              style={{ width: `${pct}%` }}
            />
            <span
              className="absolute inset-y-0 w-px bg-[var(--foreground)]"
              style={{ left: `${target}%` }}
            />
          </span>
          <span className="shrink-0 tabular-nums">
            <span className="font-medium text-[var(--foreground)]">{pct}%</span> / {target}%
          </span>
        </>
      ) : (
        <span className="shrink-0">
          {mastered ? t("Mastered") : t("Explanation still open")}
        </span>
      )}
    </div>
  );
}
