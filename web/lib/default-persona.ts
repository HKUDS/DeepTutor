import { apiFetch, apiUrl } from "@/lib/api";
import { listPersonas } from "@/lib/personas-api";

/**
 * Account default persona for new chats (#3623).
 *
 * The backend stores it in interface.json (`ui.default_persona`, "" =
 * Default) and applies it server-side when a turn carries no persona
 * choice. The web client always restates a persona on every turn, so it
 * also resolves the default here: a fresh draft adopts it (the chip shows
 * who will answer), while an explicit pick or clear in the draft wins.
 */

export const DEFAULT_PERSONA_EVENT = "deeptutor:default-persona";

/** A stored default whose persona was deleted falls back to Default. */
export function resolveDefaultPersona(
  stored: unknown,
  availableNames: readonly string[],
): string {
  const name = typeof stored === "string" ? stored.trim() : "";
  return name && availableNames.includes(name) ? name : "";
}

// The stored name, before the still-exists check. Existence is re-checked
// on every read against the (cached, delete-invalidated) persona list, so
// deleting the default persona in Space drops drafts back to Default
// instead of leaving a dangling chip.
let cachedStored: string | null = null;
let cachedResolved: string | null = null;
let inflight: Promise<string | null> | null = null;

/**
 * The last successfully resolved default, synchronously, or null when it
 * has not loaded yet. The send path uses this instead of awaiting a
 * fetch: a turn must never wait on (or be dropped by) a settings read.
 * The mount/new-draft fetch populates it long before a learner can type
 * and send, and the backend applies the same default server-side.
 */
export function peekDefaultPersona(): string | null {
  return cachedResolved;
}

/**
 * The effective default persona, or null when it could not be read (the
 * caller then behaves as before this setting existed; failures are not
 * cached, so the next draft or send retries).
 */
export function fetchDefaultPersona(): Promise<string | null> {
  if (!inflight) {
    inflight = (async () => {
      try {
        if (cachedStored === null) {
          const response = await apiFetch(apiUrl("/api/settings"));
          if (!response.ok) return null;
          const payload = (await response.json().catch(() => null)) as {
            ui?: { default_persona?: unknown };
          } | null;
          const stored = payload?.ui?.default_persona;
          cachedStored = typeof stored === "string" ? stored.trim() : "";
        }
        if (!cachedStored) {
          cachedResolved = "";
          return "";
        }
        try {
          const personas = await listPersonas();
          cachedResolved = resolveDefaultPersona(
            cachedStored,
            personas.map((persona) => persona.name),
          );
          return cachedResolved;
        } catch {
          // Existence unknown; the backend falls back to Default for a
          // deleted persona, so handing back the stored name is safe.
          cachedResolved = cachedStored;
          return cachedStored;
        }
      } catch {
        return null;
      } finally {
        inflight = null;
      }
    })();
  }
  return inflight;
}

/** Adopt a just-saved default without a refetch, and tell open drafts. */
export function publishDefaultPersona(name: string): void {
  cachedStored = name;
  cachedResolved = name;
  if (typeof window !== "undefined") {
    window.dispatchEvent(
      new CustomEvent(DEFAULT_PERSONA_EVENT, { detail: { persona: name } }),
    );
  }
}

/** Account switch: the previous account's default must not leak across. */
export function resetDefaultPersonaCache(): void {
  cachedStored = null;
  cachedResolved = null;
  inflight = null;
}

/**
 * Apply the current default persona and keep applying it whenever the
 * settings page changes it. Returns an unsubscribe function. Kept in this
 * lazily imported module so the wiring stays out of the initial bundle of
 * routes that embed the chat workspace.
 */
export function watchDefaultPersona(apply: (persona: string) => void): () => void {
  let cancelled = false;
  void fetchDefaultPersona().then((persona) => {
    if (!cancelled && persona) apply(persona);
  });
  const onChange = (event: Event) => {
    const persona = (event as CustomEvent<{ persona?: unknown }>).detail?.persona;
    if (typeof persona === "string") apply(persona);
  };
  window.addEventListener(DEFAULT_PERSONA_EVENT, onChange);
  return () => {
    cancelled = true;
    window.removeEventListener(DEFAULT_PERSONA_EVENT, onChange);
  };
}

