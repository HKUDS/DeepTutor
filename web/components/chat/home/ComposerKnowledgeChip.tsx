"use client";

import { Database, X } from "lucide-react";
import { useTranslation } from "react-i18next";
import { useLingerExpand } from "@/hooks/use-linger-expand";
import ToolbarLabel from "./ToolbarLabel";

/**
 * The selected knowledge base, beside the Resources button instead of on its
 * own row above the input. It rests as the database mark and unfolds on hover
 * or focus, matching the composer's other icon-only selectors.
 */
export default function ComposerKnowledgeChip({
  names,
  onOpen,
  onRemove,
}: {
  names: string[];
  onOpen: () => void;
  onRemove?: () => void;
}) {
  const { t } = useTranslation();
  const { expanded, triggerProps } = useLingerExpand(false);
  const label = names.length === 1 ? names[0] : `${names.length} ${t("selected")}`;
  return (
    <div className="relative min-w-0 shrink-0" {...triggerProps}>
      <div className="inline-flex h-8 items-center rounded-lg text-[14px] font-medium text-[var(--muted-foreground)] transition-colors hover:bg-[var(--muted)]/55 hover:text-[var(--foreground)]">
        <button
          type="button"
          onClick={onOpen}
          aria-label={label}
          aria-haspopup="dialog"
          className="inline-flex h-8 min-w-0 items-center rounded-lg px-2"
        >
          <span className="relative shrink-0">
            <Database size={16} strokeWidth={1.7} />
            <span className="absolute -right-0.5 -top-0.5 h-1.5 w-1.5 rounded-full bg-[var(--primary)]" />
          </span>
          <ToolbarLabel expanded={expanded}>
            <span className="max-w-[180px] truncate">{label}</span>
          </ToolbarLabel>
        </button>
        {expanded && onRemove ? (
          <button
            type="button"
            onClick={onRemove}
            aria-label={`${t("Remove")} ${label}`}
            className="mr-1 grid h-5 w-5 shrink-0 place-items-center rounded text-[var(--muted-foreground)] hover:bg-[var(--muted)] hover:text-[var(--foreground)]"
          >
            <X size={12} />
          </button>
        ) : null}
      </div>
    </div>
  );
}
