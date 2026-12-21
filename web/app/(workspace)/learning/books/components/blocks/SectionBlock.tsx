"use client";

import { Sparkles } from "lucide-react";
import { useTranslation } from "react-i18next";
import MarkdownRenderer from "@/components/common/MarkdownRenderer";
import type { Block } from "@/lib/book-types";

import SourceEvidenceChip, { type CitationLike } from "./SourceEvidenceChip";

export interface SectionBlockProps {
  block: Block;
  knowledgeBases?: string[];
}

interface Subsection {
  heading?: string;
  role?: string;
  focus?: string;
  body?: string;
  target_words?: number;
  /** Grounded sections carry verified quotes and (optionally) extensions. */
  citations?: CitationLike[];
  extensions?: string[];
  source_heading?: string;
}

export default function SectionBlock({
  block,
  knowledgeBases,
}: SectionBlockProps) {
  const { t } = useTranslation();
  const payload = block.payload || {};
  const intro = String(payload.intro ?? "").trim();
  const keyTakeaway = String(payload.key_takeaway ?? "").trim();
  const focus = String(payload.focus ?? "").trim();
  const rawSubs = Array.isArray(payload.subsections) ? payload.subsections : [];
  const subsections: Subsection[] = rawSubs as Subsection[];

  return (
    <section className="text-[var(--foreground)]">
      {intro && (
        <div className="mb-5 text-[1.02em] leading-relaxed">
          <MarkdownRenderer content={intro} variant="prose" />
        </div>
      )}

      {focus && (
        <div className="mb-4 text-[11px] uppercase tracking-wider text-[var(--muted-foreground)]">
          {t("Section focus")} · {focus}
        </div>
      )}

      <div className="space-y-6">
        {subsections.map((sub, idx) => {
          const body = (sub.body || "").trim();
          if (!body) return null;
          const citations = Array.isArray(sub.citations)
            ? sub.citations.filter(
                (citation) =>
                  citation && typeof citation.page === "number",
              )
            : [];
          const pages = Array.from(
            new Set(citations.map((citation) => Number(citation.page))),
          ).filter((page) => Number.isFinite(page) && page > 0);
          const extensions = Array.isArray(sub.extensions)
            ? sub.extensions.map((item) => String(item || "").trim()).filter(Boolean)
            : [];
          return (
            <div key={idx} className="leading-relaxed">
              {sub.source_heading && (
                <div className="mb-1 text-[11px] text-[var(--muted-foreground)]">
                  {t("Source section")} · {sub.source_heading}
                </div>
              )}
              <MarkdownRenderer content={body} variant="prose" />
              {pages.length > 0 && (
                <div className="mt-2 flex flex-wrap items-center gap-1.5">
                  <span className="text-[10px] uppercase tracking-wider text-[var(--muted-foreground)]">
                    {t("Sources")}
                  </span>
                  {pages.map((page) => (
                    <SourceEvidenceChip
                      key={page}
                      page={page}
                      citations={citations}
                      knowledgeBases={knowledgeBases}
                    />
                  ))}
                </div>
              )}
              {extensions.length > 0 && (
                <div className="mt-3 rounded-lg border border-amber-200/70 bg-amber-50/60 px-3 py-2 text-[13px] leading-relaxed dark:border-amber-500/30 dark:bg-amber-500/10">
                  <div className="mb-1 text-[11px] font-semibold uppercase tracking-wider text-amber-700 dark:text-amber-300">
                    {t("Teaching extension")}
                  </div>
                  {extensions.map((extension, extIndex) => (
                    <div key={extIndex}>
                      <MarkdownRenderer
                        content={extension}
                        variant="compact"
                        className="font-sans text-[13px] [&_p:first-child]:mt-0 [&_p:last-child]:mb-0 [&_p]:my-1"
                        allowHtml={false}
                      />
                    </div>
                  ))}
                </div>
              )}
            </div>
          );
        })}
      </div>

      {keyTakeaway && (
        <div className="mt-6 flex items-start gap-2 rounded-xl border border-[var(--border)] bg-[var(--muted)]/30 px-3 py-2 text-sm">
          <Sparkles className="mt-0.5 h-4 w-4 flex-shrink-0 text-[var(--muted-foreground)]" />
          <div className="flex-1 text-[var(--foreground)]">
            <MarkdownRenderer
              content={`**${t("Key takeaway:")}** ${keyTakeaway}`}
              variant="compact"
              className="font-sans text-sm [&_p:first-child]:mt-0 [&_p:last-child]:mb-0 [&_p]:my-0"
              allowHtml={false}
            />
          </div>
        </div>
      )}
    </section>
  );
}
