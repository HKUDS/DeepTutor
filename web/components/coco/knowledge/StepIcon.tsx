"use client";

import {
  AlertCircle,
  CheckCircle2,
  Loader2,
  MinusCircle,
  XCircle,
} from "lucide-react";
import type { StepStatus } from "./lessonApi";

export type ShownState = StepStatus["state"] | "running";

const LABEL: Record<ShownState, string> = {
  done: "已完成",
  failed: "上次失败",
  stale: "需要重新运行",
  pending: "还没做",
  running: "正在运行",
  skip: "不需要",
};

/** The step number until a step has a state worth showing. */
export function StepIcon({
  index,
  state,
}: {
  index: number;
  state: ShownState;
}) {
  const common = { size: 18, "aria-label": LABEL[state] } as const;
  if (state === "running")
    return (
      <Loader2 {...common} className="animate-spin text-[var(--primary)]" />
    );
  if (state === "done")
    return <CheckCircle2 {...common} className="text-emerald-600" />;
  if (state === "failed")
    return <XCircle {...common} className="text-red-600" />;
  if (state === "stale")
    return <AlertCircle {...common} className="text-amber-500" />;
  if (state === "skip")
    return (
      <MinusCircle
        {...common}
        className="text-[var(--muted-foreground)] opacity-50"
      />
    );
  return (
    <span
      aria-label={LABEL.pending}
      className="inline-block w-[18px] text-center text-[var(--muted-foreground)]"
    >
      {index}
    </span>
  );
}

/** One line under the step title: when it last ran, or why it should run again. */
export function stepNote(
  status: StepStatus | undefined,
  state: ShownState,
): string | null {
  if (state === "running") return "正在运行…";
  if (state === "skip") return "这一讲没有视频，不需要这一步";
  if (state === "stale") return "前面的内容有更新，建议再运行一次";
  if (state === "failed")
    return `上次运行失败${status?.at ? `（${status.at}）` : ""}，看下面的输出`;
  if (state === "done")
    return status?.at ? `已完成 · ${status.at}` : "已完成（之前做过）";
  return null;
}
