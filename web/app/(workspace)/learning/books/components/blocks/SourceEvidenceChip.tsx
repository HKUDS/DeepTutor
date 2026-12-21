"use client";

import { useEffect, useMemo, useState } from "react";
import { BookOpen, X } from "lucide-react";
import { useTranslation } from "react-i18next";

import { apiFetch, apiUrl } from "@/lib/api";
import Tooltip from "@/shared/ui/Tooltip";

export interface CitationLike {
  page?: number;
  quote?: string;
}

export interface SourceEvidenceChipProps {
  page: number;
  citations: CitationLike[];
  bookId?: string;
  knowledgeBases?: string[];
}

/** Fetch source file names per KB once; used to build the source-page URL. */
const sourceFilesCache = new Map<string, Promise<string[]>>();

function loadSourceFiles(kb: string): Promise<string[]> {
  const cached = sourceFilesCache.get(kb);
  if (cached) return cached;
  const promise = (async () => {
    const res = await apiFetch(
      apiUrl(`/api/knowledge-bases/${encodeURIComponent(kb)}/files`),
    );
    if (!res.ok) throw new Error(`files request failed (${res.status})`);
    const data = (await res.json()) as { files?: Array<{ name?: string }> };
    return (data.files || [])
      .map((file) => String(file?.name || ""))
      .filter(Boolean);
  })();
  sourceFilesCache.set(kb, promise);
  promise.catch(() => sourceFilesCache.delete(kb));
  return promise;
}

/**
 * A clickable ``p.N`` chip: opens the quotes from that page and renders the
 * real PDF page image through the existing knowledge-base source-page route.
 */
export default function SourceEvidenceChip({
  page,
  citations,
  knowledgeBases,
}: SourceEvidenceChipProps) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const [imageUrl, setImageUrl] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const kb = knowledgeBases?.[0] || "";

  const quotes = useMemo(() => {
    const seen = new Set<string>();
    const out: string[] = [];
    for (const citation of citations) {
      if (!citation || citation.page !== page) continue;
      const quote = String(citation.quote || "").trim();
      if (quote && !seen.has(quote)) {
        seen.add(quote);
        out.push(quote);
      }
    }
    return out;
  }, [citations, page]);

  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    setLoading(true);
    setError("");
    setImageUrl("");
    if (!kb) {
      setLoading(false);
      setError(t("This book has no source knowledge base attached."));
      return;
    }
    (async () => {
      try {
        const files = await loadSourceFiles(kb);
        const pdf =
          files.find((name) => name.toLowerCase().endsWith(".pdf")) ||
          files[0] ||
          "";
        if (!pdf) throw new Error(t("No source file was found in this knowledge base."));
        if (cancelled) return;
        setImageUrl(
          apiUrl(
            `/api/knowledge-bases/${encodeURIComponent(kb)}/source-page` +
              `?source_path=${encodeURIComponent(pdf)}&page=${page}`,
          ),
        );
      } catch (err) {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : String(err));
        }
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [open, kb, page, t]);

  useEffect(() => {
    if (!open) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") setOpen(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open]);

  return (
    <>
      <Tooltip label={t("Open the source page and its quotes")}>
        <button
          type="button"
          onClick={() => setOpen(true)}
          aria-label={`${t("Open the source page and its quotes")} p.${page}`}
          className="inline-flex items-center gap-1 rounded-full border border-[var(--border)] bg-[var(--muted)]/40 px-2 py-0.5 text-[11px] font-medium text-[var(--muted-foreground)] transition-colors hover:border-[var(--primary)] hover:text-[var(--primary)]"
        >
          <BookOpen className="h-3 w-3" />
          {`p.${page}`}
        </button>
      </Tooltip>

      {open && (
        <div
          role="dialog"
          aria-modal="true"
          aria-label={`${t("Source page")} p.${page}`}
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4"
          onClick={() => setOpen(false)}
        >
          <div
            className="flex max-h-[90vh] w-full max-w-3xl flex-col overflow-hidden rounded-2xl border border-[var(--border)] bg-[var(--background)] shadow-2xl"
            onClick={(event) => event.stopPropagation()}
          >
            <div className="flex items-center justify-between gap-3 border-b border-[var(--border)] px-5 py-3">
              <div className="text-sm font-semibold text-[var(--foreground)]">
                {`${t("Source page")} · p.${page}`}
              </div>
              <button
                type="button"
                onClick={() => setOpen(false)}
                aria-label={t("Close")}
                className="rounded-md p-1 text-[var(--muted-foreground)] hover:bg-[var(--muted)] hover:text-[var(--foreground)]"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            <div className="min-h-0 flex-1 overflow-y-auto px-5 py-4">
              {quotes.length > 0 && (
                <div className="mb-4 space-y-2">
                  <div className="text-[11px] font-semibold uppercase tracking-wider text-[var(--muted-foreground)]">
                    {t("Quoted from this page")}
                  </div>
                  {quotes.map((quote, index) => (
                    <blockquote
                      key={index}
                      className="border-l-2 border-[var(--primary)]/50 pl-3 text-[13px] leading-relaxed text-[var(--foreground)]"
                    >
                      {quote}
                    </blockquote>
                  ))}
                </div>
              )}

              {loading && (
                <div className="rounded-xl bg-[var(--muted)]/40 px-4 py-8 text-center text-sm text-[var(--muted-foreground)]">
                  {t("Loading source page…")}
                </div>
              )}
              {error && !loading && (
                <div className="rounded-xl border border-amber-300/60 bg-amber-50 px-4 py-3 text-sm text-amber-900 dark:border-amber-500/40 dark:bg-amber-500/10 dark:text-amber-100">
                  {t("Source page preview unavailable")}: {error}
                </div>
              )}
              {imageUrl && !error && (
                <img
                  key={imageUrl}
                  src={imageUrl}
                  alt={`${t("Source page")} p.${page}`}
                  className="mx-auto h-auto w-full rounded-lg border border-[var(--border)]"
                  onError={() => {
                    setError(t("Source page preview unavailable"));
                    setImageUrl("");
                  }}
                />
              )}
            </div>
          </div>
        </div>
      )}
    </>
  );
}
