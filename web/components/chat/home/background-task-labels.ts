export const BACKGROUND_STATUS_LABELS: Record<string, string> = {
  queued: "Queued",
  running: "Running",
  waiting_input: "Waiting for input",
  completed: "Completed",
  cancelled: "Cancelled",
  failed: "Failed",
};

export const BACKGROUND_STAGE_LABELS: Record<string, string> = {
  queued: "Queued",
  running: "Running",
  waiting_input: "Waiting for input",
  completed: "Completed",
  cancelled: "Cancelled",
  failed: "Failed",
  generating: "Generating",
  researching: "Researching",
  reporting: "Reporting",
};

export function backgroundStatusLabel(status: string): string {
  return BACKGROUND_STATUS_LABELS[status] || status;
}

export function backgroundStageLabel(stage: string): string {
  return BACKGROUND_STAGE_LABELS[stage] || stage;
}

const LEGACY_SUMMARY_RE =
  /^(deep_research|deep_question|visualize|video_lesson|math_animator|audio_overview|deep_solve|ask_questions)\s+(completed|cancelled|failed)$/i;

export function localizeBackgroundSummary(
  summary: string | null | undefined,
  modeLabel: string,
  status: string,
  t: (key: string) => string,
): string {
  const trimmed = (summary || "").trim();
  if (!trimmed) return "";
  if (LEGACY_SUMMARY_RE.test(trimmed)) {
    return `${modeLabel} · ${t(backgroundStatusLabel(status))}`;
  }
  return t(trimmed);
}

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
  prompt?: string;
  summary?: string;
  stage?: string | null;
  error?: string | null;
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
    prompt: typeof record.prompt === "string" ? record.prompt : undefined,
    summary: typeof record.summary === "string" ? record.summary : undefined,
    stage: typeof record.stage === "string" ? record.stage : undefined,
    error: typeof record.error === "string" ? record.error : undefined,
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

export function mergeBackgroundTask(
  task: BackgroundTaskCardData,
  overviewTasks?: Array<{
    session_id: string;
    turn_id?: string | null;
    capability?: string;
    status?: string;
    prompt?: string | null;
    summary?: string | null;
    stage?: string | null;
    error?: string | null;
  }> | null,
): BackgroundTaskCardData {
  const live = overviewTasks?.find((item) => item.session_id === task.session_id);
  if (!live) return task;
  return {
    ...task,
    ...live,
    turn_id: live.turn_id || task.turn_id,
    capability: live.capability || task.capability,
    status: live.status || task.status,
    prompt: live.prompt || task.prompt,
    summary: live.summary || task.summary,
    stage: live.stage ?? task.stage,
    error: live.error ?? task.error,
  };
}

export type ResearchConfirmationChoice = "background" | "foreground" | "chat";

export type ResearchConfirmation = {
  turn_id: string;
  status: string;
  choices: ResearchConfirmationChoice[];
  capability?: string;
};

const RESEARCH_CHOICES: ResearchConfirmationChoice[] = [
  "background",
  "foreground",
  "chat",
];

export function readResearchConfirmation(
  events:
    | Array<{ type?: string; metadata?: Record<string, unknown> | null }>
    | undefined,
): ResearchConfirmation | null {
  if (!events?.length) return null;
  let pending: ResearchConfirmation | null = null;
  for (const event of events) {
    if (event.type === "wait_for_input") {
      const record = asRecord(event.metadata?.research_confirmation);
      if (!record) continue;
      const choices = Array.isArray(record.choices)
        ? record.choices.filter((choice): choice is ResearchConfirmationChoice =>
            RESEARCH_CHOICES.includes(choice as ResearchConfirmationChoice),
          )
        : [];
      if (
        typeof record.turn_id === "string" &&
        record.status === "waiting_input" &&
        choices.length >= 2
      ) {
        const routeRecord = asRecord(event.metadata?.capability_route);
        const cap =
          typeof record.capability === "string"
            ? record.capability
            : typeof routeRecord?.suggested_capability === "string"
              ? routeRecord.suggested_capability
              : undefined;
        pending = {
          turn_id: record.turn_id,
          status: "waiting_input",
          choices,
          capability: cap,
        };
      }
      continue;
    }
    if (pending) pending = null;
  }
  return pending;
}
