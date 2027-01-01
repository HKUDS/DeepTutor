"use client";

import { useState } from "react";
import { useTranslation } from "react-i18next";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { OutcomeUnknownError } from "@/features/knowledge/model/outcome";

export function SourceError({ message }: { message: string }) {
  return (
    <div
      role="alert"
      className="break-words rounded-md border border-red-200 bg-red-50/60 p-2.5 text-[11.5px] text-red-700 dark:border-red-900/60 dark:bg-red-950/20 dark:text-red-300"
    >
      {message}
    </div>
  );
}

/** A problem with one field. Point the input's `aria-describedby` at `id`. */
export function SourceFieldError({
  id,
  message,
}: {
  id: string;
  message: string;
}) {
  return (
    <p
      id={id}
      role="alert"
      className="mt-1 text-[11px] text-red-600 dark:text-red-400"
    >
      {message}
    </p>
  );
}

/**
 * Confirms removing a source. The server only forgets the source, so the copy
 * says what happens to the files it already imported. Mount it on demand.
 */
export function RemoveSourceDialog({
  name,
  onRemove,
  onUnknown,
  onClose,
}: {
  name: string;
  onRemove: () => Promise<void>;
  /** The answer was lost. The dialog closes, so the section can look into it. */
  onUnknown: () => void;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // Read during the first render, before the dialog takes focus.
  const [trigger] = useState(() => document.activeElement);

  const cancel = () => {
    onClose();
    if (trigger instanceof HTMLElement) trigger.focus();
  };

  const confirm = async () => {
    setBusy(true);
    setError(null);
    try {
      await onRemove();
      onClose();
    } catch (err) {
      if (err instanceof OutcomeUnknownError) {
        cancel();
        onUnknown();
        return;
      }
      setError(err instanceof Error ? err.message : String(err));
      setBusy(false);
    }
  };

  return (
    <ConfirmDialog
      open
      tone="danger"
      title={t("Remove this source?")}
      confirmLabel={t("Remove")}
      busy={busy}
      onConfirm={() => void confirm()}
      onCancel={cancel}
    >
      <div className="space-y-2">
        <p className="break-all font-medium text-[var(--foreground)]">{name}</p>
        <p>
          {t(
            "Future syncs stop. Files already imported stay in this knowledge base but no longer update. You can delete them from the Files tab.",
          )}
        </p>
        {error && <SourceError message={error} />}
      </div>
    </ConfirmDialog>
  );
}
