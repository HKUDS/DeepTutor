"use client";

import { useEffect, useState } from "react";
import { ShieldCheck } from "lucide-react";
import { useTranslation } from "react-i18next";

import { apiUrl } from "@/lib/api";

interface GroundingChapter {
  order: number;
  title: string;
  page_id: string;
  status?: string;
  blocks?: number;
  sections?: number;
  citations?: number;
  citation_errors?: number;
  anchors?: number;
  anchors_out_of_range?: number[];
  covered?: string;
  coverage?: number;
  mention_coverage?: string;
  gate_coverage?: number;
  gate_missing_sections?: string[];
  pending?: boolean;
}

interface GroundingReport {
  generated_at?: number;
  totals?: Record<string, number>;
  chapters?: GroundingChapter[];
}

export interface BookGroundingPanelProps {
  bookId?: string;
  pageId?: string;
}

/**
 * Reader-facing "取材核验" panel: the per-chapter citation checks and
 * source-section coverage written by the compiler into grounding_report.json.
 */
export default function BookGroundingPanel({
  bookId,
  pageId,
}: BookGroundingPanelProps) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const [report, setReport] = useState<GroundingReport | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!open || !bookId) return;
    let cancelled = false;
    setLoading(true);
    setError("");
    (async () => {
      try {
        const res = await fetch(
          apiUrl(`/api/books/${encodeURIComponent(bookId)}/grounding-report`),
          { credentials: "include" },
        );
        if (!res.ok) throw new Error(`grounding report (${res.status})`);
        const data = (await res.json()) as GroundingReport;
        if (!cancelled) setReport(data);
      } catch (err) {
        if (!cancelled) setError(err instanceof Error ? err.message : String(err));
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
    // `loading` / `report` are intentionally NOT deps: setLoading(true) would
    // re-run the effect and its cleanup would set `cancelled = true` before
    // the fetch resolves, leaving the panel stuck on "loading" forever.
  }, [open, bookId]);

  if (!bookId) return null;

  const chapter = report?.chapters?.find((item) => item.page_id === pageId);
  const totals = report?.totals;

  return (
    <div className="rounded-xl border border-[var(--border)] bg-[var(--muted)]/20 px-3 py-2 text-[12px] text-[var(--muted-foreground)]">
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen((value) => !value)}
        className="inline-flex items-center gap-1.5 font-medium text-[var(--foreground)] hover:text-[var(--primary)]"
      >
        <ShieldCheck className="h-3.5 w-3.5" />
        {open ? t("Hide grounding check") : t("Grounding check")}
      </button>

      {open && (
        <div className="mt-2 space-y-1">
          {loading && !report && <div>{t("Loading grounding report…")}</div>}
          {error && <div>{error}</div>}
          {chapter && (
            <>
              <div>
                {t("Quote-verified citations")}: {chapter.citations ?? 0} ·{" "}
                {t("citation errors")}: {chapter.citation_errors ?? 0} ·{" "}
                {t("anchors out of page range")}:{" "}
                {chapter.anchors_out_of_range?.length ?? 0}
              </div>
              <div>
                {t("Source-section coverage")}: {chapter.covered ?? "—"} ·{" "}
                {t("mention coverage")}: {chapter.mention_coverage ?? "—"} ·{" "}
                {t("gate coverage")}:{" "}
                {chapter.gate_coverage != null
                  ? `${Math.round((chapter.gate_coverage || 0) * 100)}%`
                  : "—"}
              </div>
              {!!chapter.gate_missing_sections?.length && (
                <div>
                  {t("Missing source sections")}:{" "}
                  {chapter.gate_missing_sections.join("; ")}
                </div>
              )}
            </>
          )}
          {totals && (
            <div className="opacity-80">
              {t("Whole book")}: {t("chapters")} {totals.chapters ?? 0} ·{" "}
              {t("citations")}: {totals.citations ?? 0} ·{" "}
              {t("citation errors")}: {totals.citation_errors ?? 0} ·{" "}
              {t("gate coverage")}:{" "}
              {totals.gate_coverage != null
                ? `${Math.round((totals.gate_coverage || 0) * 100)}%`
                : "—"}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
