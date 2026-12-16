"use client";

import { Loader2 } from "lucide-react";
import { useTranslation } from "react-i18next";
import { Tooltip } from "@/shared/ui/Tooltip";
import type { UseMathVerifyResult } from "./useMathVerify";

export function MathVerifySummaryPill({
  state,
}: {
  state: UseMathVerifyResult;
}) {
  const { t } = useTranslation();
  const { record } = state;
  if (!record) return null;
  const valid = record.summary?.valid ?? 0;
  const invalid = record.summary?.invalid ?? 0;
  const undecidable = record.summary?.undecidable ?? 0;
  const total = valid + invalid + undecidable;
  const unchecked = record.summary?.unchecked ?? 0;
  const uncheckedText = t("mathVerify.unchecked", { count: unchecked });

  if (state.pollingPaused) {
    return (
      <button
        type="button"
        onClick={state.resumePolling}
        className="ml-1.5 text-xs text-[var(--muted-foreground)] hover:underline"
      >
        {t("mathVerify.resumePolling")}
      </button>
    );
  }

  if (record.status === "pending" || record.status === "running") {
    return (
      <span
        data-mv-summary="running"
        className="ml-1.5 inline-flex items-center gap-1 rounded-full bg-[var(--muted)]/60 px-2 py-0.5 text-[11px] text-[var(--muted-foreground)]"
      >
        <Loader2 className="h-3 w-3 animate-spin" aria-hidden="true" />
        <span>{t("mathVerify.verifying")}</span>
        {total + unchecked > 0 && (
          <span>
            {total}/{total + unchecked}
          </span>
        )}
      </span>
    );
  }

  if (record.status === "failed") {
    return (
      <button
        type="button"
        data-mv-summary="failed"
        onClick={() => void state.triggerVerify()}
        className="ml-1.5 inline-flex items-center gap-1 rounded-full bg-[var(--destructive)]/10 px-2 py-0.5 text-[11px] text-[var(--destructive)] transition-colors hover:bg-[var(--destructive)]/15"
      >
        <span>{t("mathVerify.failedRetry")}</span>
      </button>
    );
  }

  if (record.status !== "done") return null;
  if (total + unchecked === 0) return null;

  const tooltipDesc = t("mathVerify.summaryTooltip", {
    total,
    valid,
    invalid,
    undecidable,
  });

  return (
    <Tooltip
      label={t("mathVerify.summaryTitle")}
      description={
        unchecked ? [tooltipDesc, uncheckedText].join(" · ") : tooltipDesc
      }
      side="top"
      as="span"
    >
      <span
        tabIndex={0}
        data-mv-summary="done"
        className="ml-1.5 inline-flex cursor-help select-none items-center gap-1.5 rounded-full border border-[var(--border)] bg-[var(--card)] px-2 py-0.5 text-[11px] tabular-nums text-[var(--muted-foreground)]"
      >
        {total > 0 && (
          <span className="text-emerald-600 dark:text-emerald-400">
            {valid} ✓
          </span>
        )}
        {invalid > 0 && (
          <>
            <span aria-hidden="true">·</span>
            <span className="font-medium text-[var(--destructive)]">
              {invalid} ✗
            </span>
          </>
        )}
        {undecidable > 0 && (
          <>
            <span aria-hidden="true">·</span>
            <span>{undecidable} ?</span>
          </>
        )}
        {unchecked > 0 && (
          <>
            {total > 0 && <span aria-hidden="true">·</span>}
            <span>{uncheckedText}</span>
          </>
        )}
      </span>
    </Tooltip>
  );
}
