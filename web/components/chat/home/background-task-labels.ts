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
