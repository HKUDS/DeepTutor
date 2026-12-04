"use client";

import { useEffect, useRef, useState } from "react";
import { ChevronDown, Pin, PinOff, Tags } from "lucide-react";

import type { NotebookCategory } from "@/lib/notebook-api";
import Tooltip from "@/shared/ui/Tooltip";
import { matchTags } from "./pinLogic";

interface TagPickerProps {
  categories: NotebookCategory[];
  pinnedIds: number[];
  activeId?: number | null;
  onSelect: (id: number) => void;
  onTogglePin: (id: number) => void;
}

/**
 * 「标签 ▾」 at the end of the tag bar: every tag, searchable, each with a pin
 * toggle — the way a browser keeps all bookmarks one click away while the
 * bar holds only the pinned few.
 */
export default function TagPicker({
  categories,
  pinnedIds,
  activeId = null,
  onSelect,
  onTogglePin,
}: TagPickerProps) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const box = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const close = (event: MouseEvent) => {
      if (!box.current?.contains(event.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", close);
    return () => document.removeEventListener("mousedown", close);
  }, [open]);

  const shown = matchTags(categories, query);

  return (
    <div ref={box} className="relative shrink-0">
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen((value) => !value)}
        className="inline-flex items-center gap-1 rounded-lg px-2.5 py-1.5 text-[12.5px] text-[var(--muted-foreground)] hover:bg-[var(--muted)]/60 hover:text-[var(--foreground)]"
      >
        <Tags className="h-3.5 w-3.5" />
        标签
        <span className="tabular-nums text-[11px]">{categories.length}</span>
        <ChevronDown className="h-3 w-3" />
      </button>
      {open && (
        <div className="absolute left-0 top-full z-30 mt-1 w-72 rounded-xl border border-[var(--border)] bg-[var(--card)] p-2 shadow-lg">
          <input
            autoFocus
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Escape") setOpen(false);
            }}
            placeholder="搜索标签…"
            className="mb-1.5 w-full rounded-lg border border-[var(--border)] bg-[var(--background)] px-2.5 py-1.5 text-[12px] outline-none focus:border-[var(--primary)]/50"
          />
          <ul className="max-h-72 overflow-y-auto">
            {shown.map((category) => {
              const pinned = pinnedIds.includes(category.id);
              const label = `${pinned ? "取消固定" : "固定"} ${category.name}`;
              return (
                <li
                  key={category.id}
                  className={`flex items-center gap-1 rounded-lg px-1 ${
                    activeId === category.id ? "bg-[var(--muted)]" : ""
                  }`}
                >
                  <button
                    type="button"
                    onClick={() => {
                      onSelect(category.id);
                      setOpen(false);
                    }}
                    className="flex min-w-0 flex-1 items-center gap-1.5 rounded-md px-1.5 py-1.5 text-left text-[12.5px] hover:bg-[var(--muted)]/60"
                  >
                    <span className="truncate">{category.name}</span>
                    <span className="tabular-nums text-[11px] text-[var(--muted-foreground)]">
                      {category.entry_count}
                    </span>
                  </button>
                  <Tooltip label={pinned ? "从标签栏取下" : "固定到标签栏"}>
                    <button
                      type="button"
                      aria-label={label}
                      onClick={() => onTogglePin(category.id)}
                      className={`rounded-md p-1.5 hover:bg-[var(--muted)] ${
                        pinned
                          ? "text-[var(--primary)]"
                          : "text-[var(--muted-foreground)]"
                      }`}
                    >
                      {pinned ? <PinOff size={13} /> : <Pin size={13} />}
                    </button>
                  </Tooltip>
                </li>
              );
            })}
          </ul>
          {shown.length === 0 && (
            <p className="py-3 text-center text-[12px] text-[var(--muted-foreground)]">
              没有找到标签
            </p>
          )}
        </div>
      )}
    </div>
  );
}
