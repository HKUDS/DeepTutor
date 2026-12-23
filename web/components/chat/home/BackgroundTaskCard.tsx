"use client";

import { useTranslation } from "react-i18next";

export type BackgroundTaskStatus =
  | "queued"
  | "running"
  | "waiting_input"
  | "completed"
  | "cancelled"
  | "failed";

export type BackgroundTaskCardData = {
  session_id: string;
  turn_id?: string;
  capability: string;
  status: BackgroundTaskStatus | string;
  summary?: string;
};

const CAPABILITY_LABELS: Record<string, string> = {
  deep_research: "Deep Research",
  visualize: "Visualize",
  deep_question: "Quiz generation",
};

function asRecord(value: unknown): Record<string, unknown> | null {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

function asTask(value: unknown): BackgroundTaskCardData | null {
  const record = asRecord(value);
  if (!record || typeof record.session_id !== "string" || !record.session_id) {
    return null;
  }
  return {
    session_id: record.session_id,
    turn_id: typeof record.turn_id === "string" ? record.turn_id : undefined,
    capability: typeof record.capability === "string" ? record.capability : "chat",
    status: typeof record.status === "string" ? record.status : "running",
    summary: typeof record.summary === "string" ? record.summary : undefined,
  };
}

export function readBackgroundTasks(
  messages: Array<{ role?: string; metadata?: Record<string, unknown> | null }>,
): BackgroundTaskCardData[] {
  const byId = new Map<string, BackgroundTaskCardData>();
  for (const message of messages) {
    const started = asTask(message.metadata?.background_task);
    if (started) byId.set(started.session_id, started);
    const result = asTask(message.metadata?.background_task_result);
    if (result) {
      byId.set(result.session_id, {
        ...(byId.get(result.session_id) ?? result),
        ...result,
      });
    }
  }
  return Array.from(byId.values());
}

export default function BackgroundTaskCard({
  task,
}: {
  task: BackgroundTaskCardData;
}) {
  const { t } = useTranslation();
  const mode = t(CAPABILITY_LABELS[task.capability] || task.capability);
  const running = ["queued", "running", "waiting_input"].includes(task.status);
  return (
    <div
      role="status"
      className="mx-auto mt-3 w-full max-w-[960px] rounded-xl border border-[var(--border)] bg-[var(--muted)]/40 px-4 py-3 text-[13px] text-[var(--foreground)]"
    >
      <p className="font-medium">{mode}</p>
      <p className="mt-1 text-[var(--muted-foreground)]">
        {running ? t("Running in background") : t("Background task finished")}
      </p>
      {task.summary ? <p className="mt-2 whitespace-pre-wrap">{task.summary}</p> : null}
    </div>
  );
}
