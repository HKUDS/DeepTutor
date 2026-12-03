"use client";

import dynamic from "next/dynamic";
import { useState } from "react";
import { Check, Loader2, X } from "lucide-react";
import { useTranslation } from "react-i18next";

const MarkTextEditor = dynamic(
  () => import("@/features/marktext/components/MarkTextEditor"),
  { ssr: false },
);

export interface BlockBodyEditorProps {
  initialValue: string;
  onSave: (value: string) => Promise<void> | void;
  onCancel: () => void;
}

/**
 * Inline prose editor for a single block.
 *
 * Intentionally plain. Fixing a wrong sentence should feel like correcting a
 * document, not like operating a CMS — and anything more ambitious than a
 * touch-up belongs in Co-Writer, not in the reader.
 */
export default function BlockBodyEditor({
  initialValue,
  onSave,
  onCancel,
}: BlockBodyEditorProps) {
  const { t } = useTranslation();
  const [draft, setDraft] = useState(initialValue);
  const [saving, setSaving] = useState(false);

  const commit = async () => {
    if (saving) return;
    setSaving(true);
    try {
      await onSave(draft);
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="space-y-2 rounded-xl border border-[var(--primary)]/40 bg-[var(--card)] p-2">
      <MarkTextEditor
        mode="compact"
        autoFocus
        value={draft}
        onChange={(nextMarkdown) => setDraft(nextMarkdown)}
        onSubmit={() => {
          void commit();
        }}
        onCancel={onCancel}
        ariaLabel={t("Edit")}
        minHeight={120}
        maxHeight={640}
        enableSearch={false}
        enableSourceMode={false}
        className="dt-soft-input rounded-lg bg-[var(--background)]"
      />
      <div className="flex items-center justify-between gap-2">
        <span className="text-[11px] text-[var(--muted-foreground)]">
          {t("Markdown supported. ⌘/Ctrl + Enter to save, Esc to cancel.")}
        </span>
        <div className="flex items-center gap-1.5">
          <button
            type="button"
            onClick={onCancel}
            disabled={saving}
            className="inline-flex items-center gap-1 rounded-md bg-[rgb(var(--dt-ink,55_53_47)/0.05)] px-2 py-1 transition-colors hover:bg-[rgb(var(--dt-ink,55_53_47)/0.085)] text-[11px] font-medium text-[var(--muted-foreground)] hover:text-[var(--foreground)] disabled:opacity-50"
          >
            <X className="h-3 w-3" />
            {t("Cancel")}
          </button>
          <button
            type="button"
            onClick={() => void commit()}
            disabled={saving}
            className="inline-flex items-center gap-1 rounded-md bg-[var(--primary)] px-2.5 py-1 text-[11px] font-medium text-[var(--primary-foreground)] hover:opacity-90 disabled:opacity-50"
          >
            {saving ? (
              <Loader2 className="h-3 w-3 animate-spin" />
            ) : (
              <Check className="h-3 w-3" />
            )}
            {t("Save")}
          </button>
        </div>
      </div>
    </div>
  );
}
