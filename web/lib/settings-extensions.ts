import { apiFetch, apiUrl } from "@/lib/api";

/**
 * Settings pages that keep state outside the model catalog.
 *
 * Each one registers with `registerExtension(key, …)` under the key below and
 * saves by PUT-ing its own payload to the matching endpoint. The table exists
 * so a draft can be applied for a page that is not on screen: the user edits
 * Starting points, navigates to LLM, and presses Apply — nothing is mounted to
 * run that page's own save closure any more, but its drafted payload is still
 * pending and has to land somewhere.
 *
 * The pages import their URL from here rather than writing it twice, so the
 * two paths cannot drift apart.
 */
export const EXTENSION_ENDPOINTS = {
  ui: "/api/settings/ui",
  tools: "/api/settings/enabled-tools",
  workspace: "/api/settings/workspace",
  "video-learning": "/api/settings/video-learning",
  mastery: "/api/settings/mastery",
  "learner-profile": "/api/auth/profile/learner-profile",
  "document-parsing": "/api/settings/document-parsing",
  mineru: "/api/settings/mineru",
  "update-checks": "/api/system/update/settings",
  "chat-starters": "/api/settings/chat-starters",
  "chat-consult": "/api/settings/chat-consult",
  "chat-attachments": "/api/settings/chat-attachments",
  "chat-timeout": "/api/settings/chat-response-timeout",
  "default-persona": "/api/settings/default-persona",
  capabilities: "/api/capabilities/settings",
  memory: "/api/memory/settings",
  network: "/api/settings/network",
  "web-fetch": "/api/settings/web-fetch",
  harness: "/api/settings/harness",
} as const;

export type ExtensionKey = keyof typeof EXTENSION_ENDPOINTS;

export function isExtensionKey(value: string): value is ExtensionKey {
  return value in EXTENSION_ENDPOINTS;
}

export function repairTimeoutError(value: unknown): string | null {
  const numeric =
    typeof value === "number" || (typeof value === "string" && value.trim() !== "")
      ? Number(value)
      : NaN;
  return Number.isInteger(numeric) && numeric >= 1 && numeric <= 3600
    ? null
    : "Enter a whole number between 1 and 3600 seconds for code repair.";
}

export function contextWindowError(value: unknown): string | null {
  const tokens = typeof value === "string" && /^\d+$/.test(value.trim())
    ? Number(value)
    : value;
  return typeof tokens === "number" && Number.isInteger(tokens) && tokens > 0 && tokens <= 1_000_000
    ? null
    : "settings.globalContext.invalid";
}

export function settingsExtensionValidationError(
  key: string,
  payload: unknown,
): string | null {
  if (key !== "capabilities" || !payload || typeof payload !== "object") return null;
  const chat = (payload as Record<string, unknown>).chat;
  if (chat && typeof chat === "object" && "context_window" in chat) {
    const error = contextWindowError(chat.context_window);
    if (error) return error;
  }
  const animator = (payload as Record<string, unknown>).math_animator;
  if (!animator || typeof animator !== "object" || !("repair_timeout" in animator)) return null;
  return repairTimeoutError(animator.repair_timeout);
}

/** Keep raw numeric edits in the UI; only validated numbers cross the API boundary. */
export function normalizeSettingsExtensionPayload(
  key: string,
  payload: unknown,
): unknown {
  const error = settingsExtensionValidationError(key, payload);
  if (error) throw new Error(error);
  if (key !== "capabilities" || !payload || typeof payload !== "object") return payload;
  const { chat, math_animator } = payload as Record<string, unknown>;
  const normalized = { ...payload } as Record<string, unknown>;
  if (chat && typeof chat === "object" && "context_window" in chat)
    normalized.chat = { ...chat, context_window: Number(chat.context_window) };
  if (math_animator && typeof math_animator === "object" && "repair_timeout" in math_animator)
    normalized.math_animator = { ...math_animator, repair_timeout: Number(math_animator.repair_timeout) };
  return normalized;
}

/** Write one drafted payload to the endpoint that owns it. */
export async function applyExtensionPayload(
  key: string,
  payload: unknown,
): Promise<void> {
  if (payload == null) throw new Error(`Missing settings payload: ${key}`);
  if (key === "codex-reasoning") {
    const { setCodexReasoningEffort } = await import("@/lib/codex-oauth");
    for (const [model, effort] of Object.entries(payload as Record<string, Parameters<typeof setCodexReasoningEffort>[1]>)) {
      await setCodexReasoningEffort(model, effort);
    }
    return;
  }
  if (key === "ui-layout") {
    // Browser-local: there is no endpoint, the browser is the store.
    const { isUiLayout, writeStoredUiLayout } = await import("@/lib/ui-layout");
    if (!isUiLayout(payload)) throw new Error(`Invalid UI layout: ${String(payload)}`);
    writeStoredUiLayout(payload);
    return;
  }
  if (key.startsWith("subagent:")) {
    const { updateSubagentSettings } = await import("@/lib/subagents-api");
    await updateSubagentSettings({ backends: { [key.slice(9)]: payload } });
    return;
  }
  const guardian = /^guardian:(materials|restrictions):(.+)$/.exec(key);
  const endpoint = guardian
    ? `/api/multi-user/learners/${encodeURIComponent(guardian[2])}/${guardian[1]}`
    : isExtensionKey(key) ? EXTENSION_ENDPOINTS[key] : null;
  if (!endpoint) throw new Error(`Unknown settings section: ${key}`);
  let body = guardian?.[1] === "materials" ? { book_ids: payload } : normalizeSettingsExtensionPayload(key, payload);
  if (key === "document-parsing") {
    const { engine, engines, image_description_model } = payload as {
      engine: string;
      engines: Record<string, unknown>;
      image_description_model?: { profile_id: string; model_id: string } | null;
    };
    // MinerU has its own draft; never overwrite it with this page's snapshot.
    body = { engine, image_description_model, engines: Object.fromEntries(Object.entries(engines).filter(([name]) => name !== "mineru")) };
  }
  const response = await apiFetch(apiUrl(endpoint), {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!response.ok) {
    const error = await response.json().catch(() => ({}));
    throw new Error(`${key}: ${typeof error.detail === "string" ? error.detail : `HTTP ${response.status}`}`);
  }
  if (key === "tools") {
    const { invalidateEnabledOptionalToolsCache } = await import("@/lib/tools-settings");
    invalidateEnabledOptionalToolsCache();
  }
  if (key === "default-persona") {
    const { publishDefaultPersona } = await import("@/lib/default-persona");
    const name = (payload as { default_persona?: unknown }).default_persona;
    publishDefaultPersona(typeof name === "string" ? name : "");
  }
}
