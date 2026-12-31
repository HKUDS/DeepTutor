/**
 * Typed client for the /api/companion backend — a single long-lived learning
 * companion per user. Mirrors the partner client (partners-api.ts): a thin
 * layer over the shared fetch, typed responses, and one SSE stream for the
 * single on-demand chat turn.
 *
 * The companion owns exactly ONE conversation (`companion:main`), so there are
 * no sessions, groups, archive or enable/disable actions here — only the four
 * lifecycle verbs the A5 surface exposes.
 */

import { apiFetch, apiUrl } from "@/lib/api";

/* ── Shapes ─────────────────────────────────────────────────────────────── */

export type CompanionRole = "user" | "assistant" | "system";

export interface CompanionPersona {
  id: string;
  name: string;
  description: string;
}

export interface CompanionInitResponse {
  partner_id: string;
  persona_id: string | null;
  confirmed: boolean;
  personas: CompanionPersona[];
  workspace_id: string;
}

export interface CompanionPersonaResponse {
  partner_id: string;
  persona_id: string;
  /** True when this call produced (or re-emitted) the first-time greeting. */
  greeting_sent: boolean;
}

export interface CompanionHistoryMessage {
  role: CompanionRole;
  content: string;
  timestamp?: string;
  /** Stable row id when present; the UI may fall back to content+role. */
  id?: string;
}

export interface CompanionHistoryPage {
  messages: CompanionHistoryMessage[];
  next_before: number | null;
  start: number;
  total: number;
}

/** The four SSE event kinds the companion turn stream emits, in order. */
export type CompanionChatEvent =
  | { kind: "thinking"; payload: { content: string } }
  | { kind: "content"; payload: { content: string } }
  | { kind: "done"; payload: { partner_id: string } }
  | { kind: "error"; payload: { detail: string } };

/* ── Helpers ────────────────────────────────────────────────────────────── */

export const DEFAULT_HISTORY_LIMIT = 50;
export const HISTORY_LIMIT_MIN = 1;
export const HISTORY_LIMIT_MAX = 200;

function describeError(err: unknown): string {
  if (err instanceof Error && err.message) return err.message;
  if (typeof err === "string" && err.length) return err;
  return "Unexpected error";
}

function clampHistoryLimit(n: number): number {
  return Math.min(HISTORY_LIMIT_MAX, Math.max(HISTORY_LIMIT_MIN, n));
}

async function json<T>(res: Response): Promise<T> {
  if (!res.ok) {
    const body = (await res.json().catch(() => ({}))) as {
      detail?: string | { message?: string };
    };
    const detail = body.detail;
    const msg =
      typeof detail === "string"
        ? detail
        : (detail?.message ?? `Request failed: ${res.status}`);
    throw new Error(msg);
  }
  return (await res.json()) as T;
}

/* ── SSE ────────────────────────────────────────────────────────────────── */

/**
 * Read a `text/event-stream` Response body and yield each raw frame as a
 * string. A frame is the lines between blank-line separators (`event:`,
 * `data:`, …); `data:` may span multiple lines and is concatenated.
 */
async function* readSSEFrames(
  response: Response,
): AsyncGenerator<string, void, void> {
  if (!response.body) {
    return;
  }
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let breakAt;
      while ((breakAt = buffer.indexOf("\n\n")) !== -1) {
        yield buffer.slice(0, breakAt);
        buffer = buffer.slice(breakAt + 2);
      }
    }
    if (buffer.trim()) {
      yield buffer;
    }
  } finally {
    reader.cancel().catch(() => undefined);
  }
}

/**
 * Parse one raw SSE frame into a typed event, or `null` for a frame with no
 * meaningful `event:`/`data:` to surface.
 */
function parseFrame(rawFrame: string): CompanionChatEvent | null {
  const lines = rawFrame.split("\n");
  let kind: CompanionChatEvent["kind"] | null = null;
  let raw: string | null = null;
  for (const line of lines) {
    if (line.startsWith("event:")) {
      kind = (line.slice(6).trim() || "default") as CompanionChatEvent["kind"];
    } else if (line.startsWith("data:")) {
      raw = raw ? raw + "\n" + line.slice(5) : line.slice(5);
    }
  }
  if (!kind || raw == null) return null;
  const text = raw.trim();
  let payload: unknown;
  try {
    payload = text ? JSON.parse(text) : undefined;
  } catch {
    payload = text;
  }
  const data =
    payload && typeof payload === "object"
      ? (payload as { content?: unknown; partner_id?: unknown; detail?: unknown })
      : {};
  switch (kind) {
    case "thinking":
      return {
        kind: "thinking",
        payload: { content: typeof data.content === "string" ? data.content : "" },
      };
    case "content":
      return {
        kind: "content",
        payload: { content: typeof data.content === "string" ? data.content : "" },
      };
    case "done":
      return {
        kind: "done",
        payload: { partner_id: typeof data.partner_id === "string" ? data.partner_id : "" },
      };
    case "error":
      return {
        kind: "error",
        payload: {
          detail: typeof data.detail === "string" ? data.detail : describeError(payload),
        },
      };
    default:
      // Unexpected event name — surface as an error so the UI can recover.
      return { kind: "error", payload: { detail: `Unexpected event: ${kind}` } };
  }
}

/* ── Endpoints ──────────────────────────────────────────────────────────── */

/**
 * Idempotent: safe to call on every page open. Creates the companion once and
 * binds it to the given workspace.
 */
export async function initCompanion(
  workspaceId?: string,
): Promise<CompanionInitResponse> {
  const body: { workspace_id?: string } = workspaceId
    ? { workspace_id: workspaceId }
    : {};
  return json(
    await apiFetch(apiUrl("/api/companion/init"), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }),
  );
}

/**
 * Confirm (or switch) the companion persona. Same id is a no-op; a different
 * id is written to the companion and re-emits the greeting only when
 * `greeting_sent` is true. The session and history are untouched.
 */
export async function confirmPersona(
  partnerId: string,
  personaId: string,
): Promise<CompanionPersonaResponse> {
  return json(
    await apiFetch(apiUrl("/api/companion/persona"), {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ persona_id: personaId }),
    }),
  );
}

/**
 * Read-only history. Returns rows oldest → newest; `next_before: null` means
 * the first page has been reached. Pages are cursor-driven by `before`.
 */
export async function getCompanionHistory(
  options: { before?: number | null; limit?: number } = {},
): Promise<CompanionHistoryPage> {
  const params = new URLSearchParams();
  if (options.before !== undefined && options.before !== null) {
    params.set("before", String(options.before));
  }
  params.set("limit", String(clampHistoryLimit(options.limit ?? DEFAULT_HISTORY_LIMIT)));
  const query = params.toString();
  return json(
    await apiFetch(
      apiUrl(query ? `/api/companion/history?${query}` : "/api/companion/history"),
      { cache: "no-store" },
    ),
  );
}

/**
 * Fire the single on-demand companion turn. Yields the four SSE events
 * (`thinking` → `content` → `done`, or `error`) as an async generator. The
 * caller owns the optimistic user row and must **not** auto-retry on a failed
 * turn — `/chat` carries no idempotency key, so a blind retry duplicates the
 * user message. Retry is user-driven (the explicit button, which re-syncs
 * history first).
 */
export async function* streamCompanionMessage(
  content: string,
): AsyncGenerator<CompanionChatEvent, void, void> {
  let response: Response;
  try {
    response = await apiFetch(apiUrl("/api/companion/chat"), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ content }),
    });
  } catch (err) {
    // Request failed before the stream (404 companion, 422 persona, 503 lock,
    // or a network fault). Surface it as a terminal error so the caller can
    // mark the row failed and offer a retry.
    yield { kind: "error", payload: { detail: describeError(err) } };
    return;
  }
  if (!response.ok || !response.body) {
    yield { kind: "error", payload: { detail: `Request failed: ${response.status}` } };
    return;
  }
  let receivedDone = false;
  try {
    for await (const raw of readSSEFrames(response)) {
      const event = parseFrame(raw);
      if (!event) continue;
      if (event.kind === "done") {
        receivedDone = true;
        yield event;
        break;
      }
      yield event;
    }
    if (!receivedDone) {
      // Server closed without an explicit done/error — treat as an in-flight
      // failure rather than a silent success.
      yield {
        kind: "error",
        payload: { detail: "The conversation was interrupted before completing." },
      };
    }
  } catch (err) {
    if (!receivedDone) {
      yield { kind: "error", payload: { detail: describeError(err) } };
    }
  }
}


export interface StudyChannel {
  topic: string
  name: string
  notes: string
  archived: boolean
  unread_count: number
  latest_unread: string | null
}

export interface Agreement {
  topic?: string
  agreement_id: string
  can_authorize_once?: boolean
  revision?: number
  delivery?: 'required' | 'conditional'
  frequency: 'once' | 'daily' | 'weekly'
  at: string
  weekdays: number[]
  timezone: string
  content: string
  status: 'active' | 'paused'
  next_run: string | null
  source: 'chat' | 'companion' | 'list' | 'migrated'
}

export interface Attention {
  id: string
  revision: number
  topic: string
  content: string
  status: 'active' | 'paused'
  timezone: string
  at: string
  until_ms: number
  next_run_at_ms: number | null
  revisit_at_ms: number | null
}

interface FollowUp {
  source: string
  topic: string
  content: string
  check_at_ms: number | null
}

export interface ContactSettings {
  paused: boolean
  timezone: string
  daily_cap: number
  quiet_start: string
  quiet_end: string
}

export interface CompanionState {
  companion_id: string
  name: string
  main_session_key: string
  channels?: StudyChannel[]
  tasks?: { id: string; name: string; topic: string; enabled: boolean }[]
  unread_count: number
  latest_unread: string | null
  agreements: Agreement[]
  attention?: Attention[]
  follow_ups?: FollowUp[]
  settings: ContactSettings & { history_search: boolean }
  last_delivery: { im_status: string; web_at_ms: number } | null
}

type Preview = CompanionState | { companion_id: null; unread_count: 0 }
async function request<T>(path: string, body?: unknown, method = 'POST'): Promise<T> {
  const res = await apiFetch(
    apiUrl('/api/partners/companion/' + path),
    body === undefined
      ? { cache: 'no-store' }
      : { method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }
  )
  if (!res.ok) throw new Error(String(res.status))
  return res.json()
}

export const companionApi = {
  createChannel: (name: string) => request<{ topic: string }>('channels', { name }),
  editChannel: (
    topic: string,
    change: Partial<Pick<StudyChannel, 'notes' | 'name' | 'archived'>>
  ) => request<{ topic: string }>('channels/' + encodeURIComponent(topic), change, 'PATCH'),
  state: () => request<Preview>('state'),
  open: () =>
    request<CompanionState>('open', { timezone: Intl.DateTimeFormat().resolvedOptions().timeZone }),
  read: (message_id: string) =>
    request<Pick<CompanionState, 'unread_count' | 'latest_unread'>>('read', { message_id }),
  saveSettings: (values: Partial<CompanionState['settings']>) =>
    request<CompanionState>('settings', values, 'PATCH'),
  grantAttention: (
    data: Pick<Attention, 'topic' | 'content' | 'timezone' | 'at'> & { until: string }
  ) => request<Attention>('attention', data),
  changeAttention: ({ id, topic, revision }: Attention, action: 'pause' | 'resume' | 'revoke') =>
    request('attention', { id, topic, revision, action }, 'PATCH'),
  allowOnce: ({ agreement_id, topic, next_run, revision }: Agreement) =>
    request<FollowUp>('follow-ups', { agreement_id, topic, next_run, revision }),
  revokeOnce: ({ topic, source }: FollowUp) => request('follow-ups/revoke', { topic, source }),
  change: (action: 'create' | 'update' | 'pause' | 'resume' | 'cancel', data: Partial<Agreement>) =>
    request<{ agreement_id: string; status: string; outcome?: string }>('agreements', {
      action,
      ...data,
    }),
}
