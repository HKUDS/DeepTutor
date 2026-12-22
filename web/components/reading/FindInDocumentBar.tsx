"use client";

import { useEffect, useRef } from "react";
import { useTranslation } from "react-i18next";
import { ChevronDown, ChevronUp, Search, X } from "lucide-react";

export interface FindInDocumentBarProps {
  query: string;
  onQueryChange: (query: string) => void;
  resultCount: number;
  activeResult: number;
  onPrevious: () => void;
  onNext: () => void;
  onClose: () => void;
  placeholder?: string;
}

export function FindInDocumentBar({
  query,
  onQueryChange,
  resultCount,
  activeResult,
  onPrevious,
  onNext,
  onClose,
  placeholder,
}: FindInDocumentBarProps) {
  const inputRef = useRef<HTMLInputElement>(null);
  const { t } = useTranslation();

  useEffect(() => {
    inputRef.current?.focus();
  }, []);

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        onClose();
      } else if (event.key === "Enter" && document.activeElement === inputRef.current) {
        event.preventDefault();
        if (event.shiftKey) onPrevious();
        else onNext();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [onClose, onNext, onPrevious]);

  return (
    <div className="absolute right-3 top-3 z-30 flex w-[min(440px,calc(100%-24px))] items-center gap-1 rounded-xl border border-[var(--border)] bg-[var(--background)] p-2 shadow-xl">
      <Search size={15} className="ml-1 shrink-0 text-[var(--muted-foreground)]" aria-hidden />
      <input
        ref={inputRef}
        type="search"
        value={query}
        onChange={(event) => onQueryChange(event.target.value)}
        placeholder={placeholder ?? t("Find in document")}
        aria-label={placeholder ?? t("Find in document")}
        className="min-w-0 flex-1 bg-transparent px-1 py-1 text-[12px] text-[var(--foreground)] outline-none placeholder:text-[var(--muted-foreground)]"
      />
      <span className="shrink-0 px-1 text-[10px] tabular-nums text-[var(--muted-foreground)]" aria-live="polite">
        {query.trim() ? resultCount ? `${activeResult + 1}/${resultCount}` : t("0 results") : ""}
      </span>
      <button type="button" onClick={onPrevious} disabled={!resultCount} aria-label={t("Previous match")} className="rounded-md p-1.5 text-[var(--muted-foreground)] hover:bg-[var(--muted)] disabled:opacity-30"><ChevronUp size={15} /></button>
      <button type="button" onClick={onNext} disabled={!resultCount} aria-label={t("Next match")} className="rounded-md p-1.5 text-[var(--muted-foreground)] hover:bg-[var(--muted)] disabled:opacity-30"><ChevronDown size={15} /></button>
      <button type="button" onClick={onClose} aria-label={t("Close search")} className="rounded-md p-1.5 text-[var(--muted-foreground)] hover:bg-[var(--muted)]"><X size={15} /></button>
    </div>
  );
}
