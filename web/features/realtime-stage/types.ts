export type SessionState =
  | "IDLE"
  | "LISTENING"
  | "THINKING"
  | "SPEAKING"
  | "INTERRUPTED"
  | "WAITING_HANDOFF";

export type StageOwner = "ai" | "user" | "idle";

export interface TurnPolicy {
  pause_grace_ms: number;
  allow_proactive_hint: boolean;
  scaffolding_level: number;
  reason: string;
}

export interface StageOverlayInstruction {
  action: "spotlight" | "laser" | "annotate" | "clear";
  target: {
    x?: number;
    y?: number;
    w?: number;
    h?: number;
    width?: number;
    height?: number;
  };
  label: string;
  duration_ms: number;
}

export interface StageSandboxCommand {
  seq: number;
  action: "mount" | "patch" | "call" | "operate" | "handoff" | "clear";
  scene_id: string;
  html: string;
  patch: Record<string, unknown>;
  method: string;
  args: Record<string, unknown>;
  operation?: string;
  target?: string;
  value?: unknown;
  prompt: string;
  focus_control: string;
}

export interface TranscriptEntry {
  id: string;
  turnId: number;
  role: "user" | "assistant" | "system";
  text: string;
  final: boolean;
}

export interface ActionTimelineEntry {
  id: string;
  kind: string;
  summary: string;
  ts: number;
}

export interface RealtimeLayerInfo {
  talker?: { configured?: boolean; provider?: string; model?: string; voice?: string };
  dispatcher?: { configured?: boolean; binding?: string; model?: string; scoped?: boolean };
  thinker?: { configured?: boolean; binding?: string; model?: string; scoped?: boolean };
}

export interface RealtimeLayerActivity {
  layer: "dispatcher" | "thinker" | "talker";
  model: string;
  action: string;
  topic?: string;
  ts: number;
}

export interface RealtimeSeedAttachment {
  filename: string;
  mimeType: string;
  base64?: string;
  text?: string;
}

export type RealtimeLaunchMode = "lesson" | "review" | "retell" | "reading";

export interface RealtimeStageLaunchRequest {
  topic?: string;
  subject?: string;
  kpId?: string;
  mode?: RealtimeLaunchMode;
  initialPrompt?: string;
  initialSandboxHtml?: string;
  initialSandboxSceneId?: string;
  sessionId?: string | null;
  workspaceId?: string;
  knowledgeBases?: string[];
  initialAttachments?: RealtimeSeedAttachment[];
  onSessionBound?: (sessionId: string) => void;
  onHistorySaved?: (sessionId: string) => void;
  onClosed?: (savedSessionId: string | null) => void;
}
