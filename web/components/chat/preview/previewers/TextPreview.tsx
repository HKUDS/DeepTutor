"use client";

import dynamic from "next/dynamic";
import { Loader2 } from "lucide-react";
import { useTranslation } from "react-i18next";
import { langForFilename } from "@/lib/code-languages";
import { extOf } from "@/lib/doc-attachments";
import { useTextSource } from "./useTextSource";

const RichCodeBlock = dynamic(
  () => import("@/components/common/RichCodeBlock"),
  { ssr: false },
);

// Rows of these formats only make sense unbroken, so they scroll sideways.
const ROW_EXTS = new Set([".csv", ".tsv"]);

/**
 * Plain text + code preview. Files with a recognised code extension render
 * inside RichCodeBlock with the reader's code theme. Everything else is
 * reading material: it uses the app theme's own text colors, because the code
 * theme (dark by default) is chosen independently of light or dark mode.
 *
 * Language mapping lives in ``@/lib/code-languages`` — adding a new
 * highlight target is a one-line edit there.
 */
export default function TextPreview({
  url,
  filename,
}: {
  url: string;
  filename: string;
}) {
  const { t } = useTranslation();
  const state = useTextSource(url);
  const lang = langForFilename(filename);

  if (state.kind === "loading") {
    return (
      <div
        role="status"
        className="flex h-full items-center justify-center gap-2 text-[13px] text-[var(--foreground)]"
      >
        <Loader2 size={16} className="animate-spin" aria-hidden="true" />
        <span>{t("Loading preview…")}</span>
      </div>
    );
  }

  if (state.kind === "error") {
    return (
      <div className="flex h-full items-center justify-center px-6 text-center text-[12px] text-[var(--muted-foreground)]">
        {state.message}
      </div>
    );
  }

  if (!lang) {
    const keepRows = ROW_EXTS.has(extOf(filename));
    return (
      <div className="px-4 py-4">
        <pre
          data-testid="plain-text-preview"
          // Focusable so a row wider than the pane can be scrolled by keyboard.
          tabIndex={keepRows ? 0 : undefined}
          className={`rounded-xl border border-[var(--border)] bg-[var(--card)] px-5 py-4 font-mono text-[14px] leading-7 text-[var(--foreground)] [tab-size:4] ${
            keepRows
              ? "overflow-x-auto whitespace-pre"
              : "whitespace-pre-wrap [overflow-wrap:anywhere]"
          }`}
        >
          {state.text}
        </pre>
      </div>
    );
  }

  return (
    <div className="px-4 py-4">
      <RichCodeBlock raw={state.text} lang={lang} />
    </div>
  );
}
