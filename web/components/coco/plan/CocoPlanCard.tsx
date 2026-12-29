"use client";

/**
 * Where a ```coco-plan block sits in a reply. The child sees only that the
 * tutor has worked the problem through; a parent can open the plan to check
 * the answer and the path the hints will follow.
 */

import { ClipboardCheck } from "lucide-react";

import { useIsLearner } from "@/components/coco/chat/LockedPersona";

export interface CocoPlanCardProps {
  readonly raw: string;
  readonly className?: string;
}

export default function CocoPlanCard({
  raw,
  className = "",
}: CocoPlanCardProps) {
  const learner = useIsLearner();
  const note = (
    <span className="inline-flex items-center gap-1.5">
      <ClipboardCheck size={14} aria-hidden />
      老师已经先把这道题完整解了一遍
    </span>
  );

  if (learner) {
    return (
      <p className={`text-xs text-[var(--muted-foreground)] ${className}`}>
        {note}
      </p>
    );
  }
  return (
    <details
      className={`rounded-lg border border-dashed border-[var(--border)] px-3 py-2 text-xs text-[var(--muted-foreground)] ${className}`}
    >
      <summary className="cursor-pointer select-none">
        {note}（家长可看，孩子看不到）
      </summary>
      <pre className="mt-2 whitespace-pre-wrap font-sans text-[13px] leading-6 text-[var(--foreground)]">
        {raw.trim()}
      </pre>
    </details>
  );
}
