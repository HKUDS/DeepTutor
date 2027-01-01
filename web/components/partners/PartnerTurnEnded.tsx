"use client";

/**
 * A partner turn that ended without a finished answer. The shared activity
 * header only knows "working" and "Done", so a failed or stopped turn gets its
 * own: what happened first, the steps it took one click away.
 */

import { useId, useState, type ReactNode } from "react";
import { ChevronDown, CircleAlert, CircleStop } from "lucide-react";
import { useTranslation } from "react-i18next";
import type { StreamEvent } from "@/features/chat/model/protocol";
import { NestedTraceFlow, hasRenderableCallTrace } from "@/features/chat/trace";

export function PartnerTurnEnded({
  outcome,
  events,
  children,
}: {
  outcome: "failed" | "stopped";
  events?: StreamEvent[];
  children?: ReactNode;
}) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const traceId = useId();
  const trace = events?.length && hasRenderableCallTrace(events) ? events : null;
  const failed = outcome === "failed";
  const Icon = failed ? CircleAlert : CircleStop;
  return (
    <div data-turn-outcome={outcome}>
      <div
        className={`flex min-h-[26px] items-center gap-1.5 text-[13px] font-medium ${
          failed ? "text-[var(--destructive)]" : "text-[var(--muted-foreground)]"
        }`}
      >
        <Icon size={14} aria-hidden="true" />
        {failed ? t("Failed") : t("Stopped")}
        {trace ? (
          <button
            type="button"
            aria-expanded={open}
            aria-controls={traceId}
            onClick={() => setOpen((value) => !value)}
            className="ml-1 inline-flex items-center gap-0.5 rounded-sm text-[12px] font-normal text-[var(--muted-foreground)] hover:text-[var(--foreground)]"
          >
            {t("Details")}
            <ChevronDown size={13} aria-hidden="true" className={open ? "rotate-180" : ""} />
          </button>
        ) : null}
      </div>
      {trace && open ? (
        <div id={traceId} className="mb-1.5">
          <NestedTraceFlow events={trace} isStreaming={false} />
        </div>
      ) : null}
      {children}
    </div>
  );
}

export function PartnerFailureActions({
  onRetry,
  onEdit,
  onChangeModel,
}: {
  onRetry?: () => void;
  onEdit?: () => void;
  onChangeModel?: () => void;
}) {
  const { t } = useTranslation();
  const actions = [
    { label: t("Retry"), run: onRetry },
    { label: t("Edit and resend"), run: onEdit },
    { label: t("Change model"), run: onChangeModel },
  ].filter((action) => action.run);
  if (!actions.length) return null;
  return (
    <div className="mt-2 flex flex-wrap gap-2">
      {actions.map(({ label, run }) => (
        <button
          key={label}
          type="button"
          onClick={run}
          className="rounded-md border border-[var(--border)] px-2.5 py-1 text-[12px] text-[var(--foreground)] hover:bg-[var(--muted)]"
        >
          {label}
        </button>
      ))}
    </div>
  );
}
