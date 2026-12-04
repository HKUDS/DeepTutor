"use client";

import { ChevronLeft, ChevronRight, Pin, PinOff } from "lucide-react";

import Tooltip from "@/shared/ui/Tooltip";

interface PinActionsProps {
  id: number;
  name: string;
  pinnedIds: number[];
  onToggle: (id: number) => void;
  onMove: (id: number, step: -1 | 1) => void;
}

const iconButton =
  "rounded-md p-1 text-[var(--muted-foreground)] transition-colors hover:bg-[var(--muted)] hover:text-[var(--foreground)] disabled:opacity-30";

/** Pin / unpin a tag in 「管理标签」, and move a pinned one along the bar. */
export default function PinActions({
  id,
  name,
  pinnedIds,
  onToggle,
  onMove,
}: PinActionsProps) {
  const at = pinnedIds.indexOf(id);
  const pinned = at >= 0;
  return (
    <>
      {pinned && (
        <>
          <button
            type="button"
            aria-label={`左移 ${name}`}
            disabled={at === 0}
            onClick={() => onMove(id, -1)}
            className={iconButton}
          >
            <ChevronLeft size={13} />
          </button>
          <button
            type="button"
            aria-label={`右移 ${name}`}
            disabled={at === pinnedIds.length - 1}
            onClick={() => onMove(id, 1)}
            className={iconButton}
          >
            <ChevronRight size={13} />
          </button>
        </>
      )}
      <Tooltip label={pinned ? "从标签栏取下" : "固定到标签栏"}>
        <button
          type="button"
          aria-label={`${pinned ? "取消固定" : "固定"} ${name}`}
          onClick={() => onToggle(id)}
          className={`${iconButton} ${pinned ? "text-[var(--primary)]" : ""}`}
        >
          {pinned ? <PinOff size={13} /> : <Pin size={13} />}
        </button>
      </Tooltip>
    </>
  );
}
