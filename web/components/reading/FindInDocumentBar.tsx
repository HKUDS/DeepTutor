"use client";

import { useEffect, useRef, useState } from "react";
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
  placeholder = "Find in document",
}: FindInDocumentBarProps) {
  const inputRef = useRef<HTMLInputElement>(null);
  const [expanded, setExpanded] = useState(false);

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
        placeholder={placeholder}
        aria-label={placeholder}
        className="min-w-0 flex-1 bg-transparent px-1 py-1 text-[12px] text-[var(--foreground)] outline-none placeholder:text-[var(--muted-foreground)]"
      />
      <span className="shrink-0 px-1 text-[10px] tabular-nums text-[var(--muted-foreground)]" aria-live="polite">
        {query.trim() ? resultCount ? `${activeResult + 1}/${resultCount}` : "0 results" : ""}
      </span>
      <button type="button" onClick={onPrevious} disabled={!resultCount} aria-label="Previous match" className="rounded-md p-1.5 text-[var(--muted-foreground)] hover:bg-[var(--muted)] disabled:opacity-30"><ChevronUp size={15} /></button>
      <button type="button" onClick={onNext} disabled={!resultCount} aria-label="Next match" className="rounded-md p-1.5 text-[var(--muted-foreground)] hover:bg-[var(--muted)] disabled:opacity-30"><ChevronDown size={15} /></button>
      <button type="button" onClick={onClose} aria-label="Close search" className="rounded-md p-1.5 text-[var(--muted-foreground)] hover:bg-[var(--muted)]"><X size={15} /></button>
    </div>
  );
}
