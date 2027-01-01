"use client";

import { AlertTriangle, CheckCircle2, Loader2, RefreshCw } from "lucide-react";
import { useTranslation } from "react-i18next";
import type { FolderChange } from "@/features/knowledge/model/outcome";

export interface FolderNotice {
  change: FolderChange;
  /** `unreachable`: the list itself could not be read. */
  state: "checking" | "unconfirmed" | "unreachable" | "confirmed";
}

const BUTTON =
  "inline-flex min-h-9 items-center gap-1.5 rounded-md border border-current/30 px-2.5 py-1 text-[12px] font-medium transition-opacity hover:opacity-80 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)] disabled:cursor-not-allowed disabled:opacity-50";

/** Reports a change whose answer was lost. Checking only reads the list. */
export default function FolderChangeNotice({
  notice: { change, state },
  onCheck,
  onDismiss,
}: {
  notice: FolderNotice;
  onCheck: () => void;
  onDismiss: () => void;
}) {
  const { t } = useTranslation();
  const { action, path } = change;
  const confirmed = state === "confirmed";
  const checking = state === "checking";

  const message = confirmed
    ? action === "link"
      ? t("{{path}} is linked.", { path })
      : action === "unlink"
        ? t("{{path}} is no longer linked.", { path })
        : t("A newer sync of {{path}} has finished.", { path })
    : action === "link"
      ? t(
          "Couldn't confirm whether {{path}} was linked. It may still go through.",
          { path },
        )
      : action === "unlink"
        ? t(
            "Couldn't confirm whether {{path}} was unlinked. It may still go through.",
            { path },
          )
        : t(
            "Couldn't confirm whether the sync of {{path}} started. It may be running.",
            { path },
          );
  const Icon = confirmed ? CheckCircle2 : AlertTriangle;

  return (
    <div
      role="status"
      aria-live="polite"
      aria-busy={checking}
      className={`flex flex-wrap items-center justify-between gap-2 rounded-md border p-2.5 text-[11.5px] ${
        confirmed
          ? "border-emerald-200 bg-emerald-50/70 text-emerald-800 dark:border-emerald-900/60 dark:bg-emerald-950/20 dark:text-emerald-300"
          : "border-amber-200 bg-amber-50/70 text-amber-800 dark:border-amber-900/60 dark:bg-amber-950/20 dark:text-amber-300"
      }`}
    >
      <div className="flex min-w-48 flex-1 items-start gap-2">
        <Icon className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
        <div className="min-w-0 space-y-0.5 break-words">
          <p className="font-medium">{message}</p>
          {state === "unconfirmed" && (
            <p>
              {t(
                "The folder list doesn't show the change yet. Check again before retrying.",
              )}
            </p>
          )}
          {state === "unreachable" && (
            <p>
              {t(
                "The folder list couldn't be loaded, so this is still unconfirmed.",
              )}
            </p>
          )}
        </div>
      </div>
      <div className="flex shrink-0 flex-wrap items-center gap-1.5">
        {!confirmed && (
          <button
            type="button"
            onClick={onCheck}
            disabled={checking}
            className={BUTTON}
          >
            {checking ? (
              <Loader2 className="h-3 w-3 animate-spin" aria-hidden="true" />
            ) : (
              <RefreshCw className="h-3 w-3" aria-hidden="true" />
            )}
            {checking ? t("Checking…") : t("Check again")}
          </button>
        )}
        <button type="button" onClick={onDismiss} className={BUTTON}>
          {t("Dismiss")}
        </button>
      </div>
    </div>
  );
}
