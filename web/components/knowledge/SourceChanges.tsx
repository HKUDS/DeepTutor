"use client";

import { useCallback, useState } from "react";
import { AlertTriangle, CheckCircle2, Loader2, RefreshCw } from "lucide-react";
import { useTranslation } from "react-i18next";
import {
  sourceOutcome,
  type ListedSource,
  type SourceChange,
  type SourceOutcome,
} from "@/features/knowledge/model/source-change";

/** `unreachable`: the list itself could not be read. */
type NoticeState = SourceOutcome | "checking" | "unreachable";

interface SourceNotice<S extends ListedSource> {
  change: SourceChange<S>;
  state: NoticeState;
}

const LIST_TIMEOUT_MS = 15_000;

function withTimeout<T>(promise: Promise<T>): Promise<T> {
  let timer: ReturnType<typeof setTimeout>;
  const timeout = new Promise<never>((_, reject) => {
    timer = setTimeout(
      () => reject(new Error("Timed out loading sources.")),
      LIST_TIMEOUT_MS,
    );
  });
  return Promise.race([promise, timeout]).finally(() => clearTimeout(timer));
}

/**
 * Tracks changes whose answer was lost. `read` loads the source list and
 * rejects when it cannot. Nothing here sends a change again.
 */
export function useSourceChanges<S extends ListedSource>(
  read: () => Promise<S[]>,
) {
  const [notices, setNotices] = useState<SourceNotice<S>[]>([]);

  const report = useCallback(
    (change: SourceChange<S>, state: NoticeState) =>
      setNotices((current) => [
        ...current.filter((notice) => notice.change.name !== change.name),
        { change, state },
      ]),
    [],
  );

  const dismiss = useCallback(
    (name: string) =>
      setNotices((current) =>
        current.some((notice) => notice.change.name === name)
          ? current.filter((notice) => notice.change.name !== name)
          : current,
      ),
    [],
  );

  const check = useCallback(
    async (change: SourceChange<S>): Promise<NoticeState> => {
      report(change, "checking");
      let state: NoticeState;
      try {
        state = sourceOutcome(change, await withTimeout(read()));
      } catch {
        state = "unreachable";
      }
      // Compare by identity: a dismissed or newer notice must not be replaced.
      setNotices((current) =>
        current.map((notice) =>
          notice.change === change ? { change, state } : notice,
        ),
      );
      return state;
    },
    [read, report],
  );

  /**
   * After the server accepted an add, says what the reloaded list alone does
   * not: that it could not be loaded, or that the old settings were kept.
   */
  const settleAdd = useCallback(
    (change: SourceChange<S>, sources: S[] | null) => {
      if (!sources) report(change, "confirmed");
      else if (sourceOutcome(change, sources) === "different")
        report(change, "different");
    },
    [report],
  );

  return { notices, dismiss, check, settleAdd };
}

const BUTTON =
  "inline-flex min-h-9 items-center gap-1.5 rounded-md border border-current/30 px-2.5 py-1 text-[12px] font-medium transition-opacity hover:opacity-80 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)] disabled:cursor-not-allowed disabled:opacity-50";

export function SourceChangeNotices<S extends ListedSource>({
  notices,
  onCheck,
  onDismiss,
}: {
  notices: SourceNotice<S>[];
  onCheck: (change: SourceChange<S>) => void;
  onDismiss: (name: string) => void;
}) {
  if (notices.length === 0) return null;
  return (
    <div className="space-y-2">
      {notices.map(({ change, state }) => (
        <Notice
          key={change.name}
          action={change.action}
          name={change.name}
          state={state}
          onCheck={() => onCheck(change)}
          onDismiss={() => onDismiss(change.name)}
        />
      ))}
    </div>
  );
}

function Notice({
  action,
  name,
  state,
  onCheck,
  onDismiss,
}: {
  action: SourceChange<ListedSource>["action"];
  name: string;
  state: NoticeState;
  onCheck: () => void;
  onDismiss: () => void;
}) {
  const { t } = useTranslation();
  const confirmed = state === "confirmed";
  const checking = state === "checking";
  const settled = confirmed || state === "different";

  // A confirmed notice says what is listed now, not that this request caused
  // it: someone else may have made the same change.
  const message = confirmed
    ? action === "add"
      ? t("{{name}} is now in the source list.", { name })
      : action === "remove"
        ? t("{{name}} is no longer in the source list.", { name })
        : t("The source list shows a newer sync.")
    : state === "different"
      ? t(
          "{{name}} is in the source list with different settings. Adding it again won't change them. To use the new settings, remove it and add it again.",
          { name },
        )
      : action === "add"
        ? t(
            "Couldn't confirm whether {{name}} was added. It may still go through.",
            { name },
          )
        : action === "remove"
          ? t(
              "Couldn't confirm whether {{name}} was removed. It may still go through.",
              { name },
            )
          : t("Couldn't confirm whether the sync started. It may be running.");
  const hint =
    state === "unconfirmed"
      ? t(
          "The source list doesn't show the change yet. Check again before retrying.",
        )
      : state === "empty"
        ? t("The source list came back empty, so this is still unconfirmed.")
        : state === "unreachable"
          ? t("The source list couldn't be loaded, so this is still unconfirmed.")
          : null;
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
          {hint && <p>{hint}</p>}
        </div>
      </div>
      <div className="flex shrink-0 flex-wrap items-center gap-1.5">
        {!settled && (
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
