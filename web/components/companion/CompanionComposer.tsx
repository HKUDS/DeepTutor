"use client";

import type { KeyboardEvent } from "react";
import { Loader2, Send } from "lucide-react";
import { useTranslation } from "react-i18next";
import { shouldSubmitOnEnter } from "@/lib/composer-keyboard";
import { useImeComposing } from "@/lib/use-ime-composing";

type CompanionComposerProps = {
  draft: string;
  busy: boolean;
  /** Hard block (never sendable, e.g. non-ready states). */
  inputDisabled: boolean;
  onDraftChange: (value: string) => void;
  onSend: () => void;
};

export function CompanionComposer({ draft, busy, inputDisabled, onDraftChange, onSend }: CompanionComposerProps) {
  const { t } = useTranslation();
  const { isComposingRef, onCompositionStart, onCompositionEnd } = useImeComposing();

  function handleKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (!shouldSubmitOnEnter(event, isComposingRef.current)) return;
    event.preventDefault();
    if (!inputDisabled) onSend();
  }

  const sendDisabled = inputDisabled || !draft.trim() || busy;

  return (
    <div className="border-t border-[var(--border)] bg-[var(--card)]/40 px-4 py-3 backdrop-blur">
      <div className="mx-auto flex w-full max-w-3xl flex-col gap-2">
        <div className="flex items-end gap-2">
          <textarea
            value={draft}
            onChange={(e) => onDraftChange(e.target.value)}
            onKeyDown={handleKeyDown}
            onCompositionStart={onCompositionStart}
            onCompositionEnd={onCompositionEnd}
            disabled={inputDisabled}
            rows={2}
            placeholder={t("Ask your companion anything…")}
            className="min-h-[2.75rem] flex-1 resize-none rounded-xl border border-[var(--border)] bg-[var(--background)] px-3.5 py-2.5 text-sm outline-none transition-colors focus:border-[var(--ring)] disabled:cursor-not-allowed disabled:opacity-60"
            aria-label={t("Companion message")}
          />
          <button
            type="button"
            onClick={onSend}
            disabled={sendDisabled}
            className="inline-flex h-10 items-center gap-1.5 rounded-xl bg-[var(--primary)] px-3.5 text-sm font-medium text-[var(--primary-foreground)] transition-opacity disabled:cursor-not-allowed disabled:opacity-50"
            aria-label={t("Send")}
          >
            {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <Send className="h-4 w-4" />}
            {t("Send")}
          </button>
        </div>
        {busy && (
          <p className="text-[11px] text-[var(--muted-foreground)]">{t("Waiting…")}</p>
        )}
      </div>
    </div>
  );
}
