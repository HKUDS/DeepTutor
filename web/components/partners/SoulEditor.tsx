"use client";

/**
 * Unified Soul markdown editor (CodeMirror 6 Live Preview + Ctrl+/ Source Code Mode),
 * shared by the creation wizard (SoulPicker) and the Configure tab. Styled as
 * a quiet "file card" with a SOUL.md chrome strip and a fixed-height body.
 */

import dynamic from "next/dynamic";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Code2, Eye } from "lucide-react";
import Tooltip from "@/shared/ui/Tooltip";

const MarkdownEditor = dynamic(
  () => import("@/features/editor/components/MarkdownEditor"),
  { ssr: false },
);

export default function SoulEditor({
  value,
  onChange,
  placeholder,
  heightClass = "h-[320px]",
}: {
  value: string;
  onChange: (next: string) => void;
  placeholder?: string;
  heightClass?: string;
}) {
  const { t, i18n } = useTranslation();
  const [sourceMode, setSourceMode] = useState(false);

  return (
    <div className="overflow-hidden rounded-xl border border-[var(--border)] bg-[var(--background)] transition-colors focus-within:border-[var(--ring)]">
      <div className="flex items-center justify-between border-b border-[var(--border)] bg-[var(--muted)]/40 py-1.5 pl-4 pr-2">
        <span className="font-mono text-[11px] tracking-wide text-[var(--muted-foreground)]">
          {"SOUL.md"}
        </span>
        <Tooltip
          label={
            sourceMode
              ? `${t("Exit source code mode")} (Ctrl+/)`
              : `${t("Source code mode")} (Ctrl+/)`
          }
        >
          <button
            type="button"
            onClick={() => setSourceMode((prev) => !prev)}
            onMouseDown={(e) => e.preventDefault()}
            aria-pressed={sourceMode}
            className={`inline-flex items-center gap-1.5 rounded-md px-2.5 py-1 text-[11.5px] font-medium transition-colors ${
              sourceMode
                ? "bg-[var(--background)] text-[var(--foreground)] shadow-sm"
                : "text-[var(--muted-foreground)] hover:bg-[var(--background)]/60 hover:text-[var(--foreground)]"
            }`}
          >
            {sourceMode ? (
              <>
                <Eye className="h-3.5 w-3.5" />
                {t("Exit source code mode")}
              </>
            ) : (
              <>
                <Code2 className="h-3.5 w-3.5" />
                {t("Source code mode")}
              </>
            )}
          </button>
        </Tooltip>
      </div>

      <div className={`${heightClass} overflow-y-auto`}>
        <MarkdownEditor
          mode="document"
          value={value}
          language={i18n?.language}
          sourceMode={sourceMode}
          onSourceModeChange={setSourceMode}
          enableSourceMode
          onChange={(nextMarkdown) => onChange(nextMarkdown)}
          placeholder={
            placeholder ??
            t(
              "# Soul\nDescribe who this partner is, how it speaks, what it values…",
            )
          }
          ariaLabel="SOUL.md"
          minHeight="100%"
          className="min-h-full"
        />
      </div>
    </div>
  );
}
