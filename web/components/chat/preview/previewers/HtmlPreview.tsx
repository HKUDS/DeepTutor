"use client";

import { useMemo, useState } from "react";
import dynamic from "next/dynamic";
import { Code2, Eye, Loader2, MousePointerClick } from "lucide-react";
import { useTranslation } from "react-i18next";
import { prepareSandboxedHtmlFilePreview } from "@/lib/iframe-html";
import { useTextSource } from "./useTextSource";

const RichCodeBlock = dynamic(
  () => import("@/components/common/RichCodeBlock"),
  { ssr: false },
);

type HtmlPreviewMode = "static" | "interactive" | "source";

/**
 * Preview for a saved HTML file (workspace item / chat attachment, #3604).
 *
 * The file is untrusted, so the default view is static: the document
 * renders in an iframe with an empty `sandbox` (no scripts at all).
 * Scripts run only after the user explicitly chooses "Interactive
 * preview", and then only inside an opaque origin — `allow-scripts`
 * without `allow-same-origin`, the same isolation VisualizationViewer
 * uses — with a restrictive CSP (see `prepareSandboxedHtmlFilePreview`)
 * blocking external requests, navigation, and form submission. There is
 * no host bridge: the file cannot message the app. "View source" and the
 * surface's Download action stay available alongside.
 */
export default function HtmlPreview({
  url,
  filename,
}: {
  url: string;
  filename: string;
}) {
  const { t } = useTranslation();
  const state = useTextSource(url);
  const [mode, setMode] = useState<HtmlPreviewMode>("static");
  // A new file must never inherit the previous file's script opt-in.
  const [modeUrl, setModeUrl] = useState(url);
  if (url !== modeUrl) {
    setModeUrl(url);
    setMode("static");
  }

  const prepared = useMemo(
    () =>
      state.kind === "ready"
        ? prepareSandboxedHtmlFilePreview(state.text)
        : null,
    [state],
  );

  if (state.kind === "loading") {
    return (
      <div className="flex h-full items-center justify-center gap-2 text-[12px] text-[var(--muted-foreground)]">
        <Loader2 size={14} className="animate-spin" />
        <span>{t("Loading preview…")}</span>
      </div>
    );
  }

  if (state.kind === "error" || prepared === null) {
    return (
      <div className="flex h-full items-center justify-center px-6 text-center text-[12px] text-[var(--muted-foreground)]">
        {state.kind === "error" ? state.message : t("Loading preview…")}
      </div>
    );
  }

  const modes: Array<{
    key: HtmlPreviewMode;
    label: string;
    Icon: typeof Eye;
  }> = [
    { key: "static", label: t("Preview"), Icon: Eye },
    {
      key: "interactive",
      label: t("Interactive preview"),
      Icon: MousePointerClick,
    },
    { key: "source", label: t("View source"), Icon: Code2 },
  ];

  return (
    <div className="flex h-full flex-col">
      <div className="flex shrink-0 flex-wrap items-center gap-1.5 border-b border-[var(--border)]/60 px-3 py-2">
        {modes.map(({ key, label, Icon }) => (
          <button
            key={key}
            type="button"
            onClick={() => setMode(key)}
            aria-pressed={mode === key}
            className={`inline-flex h-7 items-center gap-1.5 rounded-md px-2.5 text-[11px] font-medium transition-colors ${
              mode === key
                ? "bg-[var(--primary)]/10 text-[var(--primary)]"
                : "border border-[var(--border)] text-[var(--muted-foreground)] hover:text-[var(--foreground)]"
            }`}
          >
            <Icon size={12} strokeWidth={1.8} />
            {label}
          </button>
        ))}
        {mode === "static" && (
          <span className="min-w-0 flex-1 text-[11px] leading-snug text-[var(--muted-foreground)]">
            {t(
              "Scripts in this file are disabled. Interactive preview runs them in an isolated sandbox without network access.",
            )}
          </span>
        )}
      </div>
      {mode === "source" ? (
        <div className="min-h-0 flex-1 overflow-y-auto px-4 py-4">
          <RichCodeBlock raw={state.text} lang="markup" />
        </div>
      ) : (
        // Remount on mode change: a sandbox attribute change only takes
        // effect on navigation, so static -> interactive must reload the
        // document for scripts to start (and vice versa to stop them).
        <iframe
          key={mode}
          title={filename}
          srcDoc={prepared}
          sandbox={mode === "interactive" ? "allow-scripts" : ""}
          referrerPolicy="no-referrer"
          className="min-h-0 w-full flex-1 border-0 bg-white"
        />
      )}
    </div>
  );
}
