import { apiFetch, apiUrl } from "@/lib/api";
import { invalidateClientCache, withClientCache } from "@/lib/client-cache";
import type { LLMSelection } from "@/features/chat/model/protocol";

const LLM_OPTIONS_CACHE_KEY = "llm-options:list";
const DEFAULT_LLM_OPTIONS_TIMEOUT_MS = 30_000;

export interface BackendReasoningControl {
  mode: "none" | "toggle" | "levels";
  levels?: string[];
  off_value?: string;
  on_value?: string;
  default_on?: boolean;
}

export interface LLMOption extends LLMSelection {
  profile_name: string;
  model_name: string;
  model: string;
  provider: string;
  /** Human-readable provider name from the registry ("OpenRouter"). */
  provider_label?: string;
  context_window?: number;
  context_window_source?: "global" | "manual" | "metadata" | "known_model" | "default";
  effective_context_window?: number;
  output_target?: number;
  known_output_limit?: number;
  reasoning_effort?: string;
  enabled_reasoning_efforts?: string[] | null;
  supported_reasoning_efforts?: string[] | null;
  /** Server-resolved reasoning control capability (single source of truth). */
  reasoning_control?: BackendReasoningControl;
  /** The model's own Settings declaration of reasoning support, when present. */
  declared_reasoning?: boolean;
  supports_vision?: boolean;
  is_active_default: boolean;
}

export interface LLMOptionsResponse {
  active: LLMSelection | null;
  options: LLMOption[];
}

export function llmSelectionKey(selection: LLMSelection | null | undefined) {
  if (!selection?.profile_id || !selection.model_id) return "";
  return `${selection.profile_id}:${selection.model_id}`;
}

export function sameLLMSelection(
  a: LLMSelection | null | undefined,
  b: LLMSelection | null | undefined,
) {
  return llmSelectionKey(a) === llmSelectionKey(b);
}

/** The most recent option list any `listLLMOptions` call fetched — no TTL.
 *
 *  Synchronous, so a send path can validate its `llm_selection` against the
 *  catalog without awaiting (or firing) a request (#641): empty until the
 *  first successful load, which callers treat as "option unresolved".
 */
let lastKnownOptions: LLMOption[] = [];
let revision = 0;
const listeners = new Set<() => void>();

/** Settings can be applied over a still-mounted chat, without a focus event. */
export function subscribeLLMOptionsInvalidation(refresh: () => void) {
  listeners.add(refresh);
  return () => {
    listeners.delete(refresh);
  };
}

export function readLastKnownLLMOptions(): LLMOption[] {
  return lastKnownOptions;
}

/** List the configured model profiles.
 *
 *  Cached so the many consumers that need the model list (composer, model
 *  picker, capability gate, partner forms) share one round-trip instead of
 *  each firing their own on mount. Editing a profile calls
 *  ``invalidateLLMOptionsCache``; pass ``force`` to bypass the cache. */
export async function listLLMOptions(options?: {
  force?: boolean;
  timeoutMs?: number;
}): Promise<LLMOptionsResponse> {
  const requestedRevision = revision;
  return withClientCache<LLMOptionsResponse>(
    LLM_OPTIONS_CACHE_KEY,
    async () => {
      const controller = new AbortController();
      const unsubscribe = subscribeLLMOptionsInvalidation(() => controller.abort());
      const timeout = setTimeout(
        () => controller.abort(),
        options?.timeoutMs ?? DEFAULT_LLM_OPTIONS_TIMEOUT_MS,
      );
      try {
        const response = await apiFetch(apiUrl("/api/settings/llm-options"), {
          cache: "no-store",
          signal: controller.signal,
        });
        if (!response.ok) {
          throw new Error(`Failed to load LLM options: ${response.status}`);
        }
        const data = (await response.json()) as LLMOptionsResponse;
        const models = Array.isArray(data.options) ? data.options : [];
        if (requestedRevision === revision) lastKnownOptions = models;
        return {
          active: data.active ?? null,
          options: models,
        };
      } finally {
        unsubscribe();
        clearTimeout(timeout);
      }
    },
    { force: options?.force },
  ).then(
    // A mounted selector can still be awaiting a pre-save request. Follow
    // the new shared request even when the old transport ignores abort().
    (result) => requestedRevision === revision ? result : listLLMOptions(),
    (error) => {
      if (requestedRevision !== revision) return listLLMOptions();
      throw error;
    },
  );
}

export function invalidateLLMOptionsCache(): void {
  revision++;
  invalidateClientCache(LLM_OPTIONS_CACHE_KEY);
  // A listener can start a fresh load synchronously. Only cancel old ones.
  for (const notify of [...listeners]) notify();
}
