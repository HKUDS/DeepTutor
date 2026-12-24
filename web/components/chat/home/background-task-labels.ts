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
