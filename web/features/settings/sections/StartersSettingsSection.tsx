"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { ArrowUpRight, Loader2 } from "lucide-react";
import ChatResponseTimeoutSection from "@/components/settings/ChatResponseTimeoutSection";
import { useTranslation } from "react-i18next";

import {
  SettingRow,
  SettingSection,
  SettingsPageHeader,
  inputClass,
} from "@/components/settings/shared";
import ChatConsultSection from "@/components/settings/ChatConsultSection";
import { Toggle } from "@/components/settings/Toggle";
import { getModeBadgeLabel } from "@/features/chat/messages/mode-badge";
import { useSettings } from "@/features/settings/store/SettingsStore";
import { apiFetch, apiUrl } from "@/lib/api";
import { EXTENSION_ENDPOINTS } from "@/lib/settings-extensions";

type StarterSettings = { trace_count: number; ask_hint_enabled: boolean };
type RoutingModePreference = {
  enabled: boolean;
  require_confirm: boolean;
};
type RoutingModeMeta = {
  capability: string;
  available: boolean;
  supports_background: boolean;
  default_enabled: boolean;
  default_require_confirm: boolean;
  prerequisite_hint?: string | null;
};
type ChatAutoSettings = {
  capability_routing_enabled: boolean;
  capability_routing_semantic_enabled: boolean;
  capability_routing_modes: Record<string, RoutingModePreference>;
};

const FALLBACK_ROUTING_MODES: RoutingModeMeta[] = [
  { capability: "deep_solve", available: true, supports_background: false, default_enabled: true, default_require_confirm: false },
  { capability: "ask_questions", available: true, supports_background: false, default_enabled: true, default_require_confirm: false },
  { capability: "deep_question", available: true, supports_background: true, default_enabled: true, default_require_confirm: false },
  { capability: "visualize", available: true, supports_background: true, default_enabled: true, default_require_confirm: false },
  { capability: "deep_research", available: true, supports_background: true, default_enabled: true, default_require_confirm: true },
  { capability: "video_lesson", available: true, supports_background: true, default_enabled: true, default_require_confirm: true },
  { capability: "math_animator", available: true, supports_background: true, default_enabled: true, default_require_confirm: true, prerequisite_hint: "Requires the optional Manim renderer module." },
  { capability: "audio_overview", available: true, supports_background: true, default_enabled: true, default_require_confirm: true, prerequisite_hint: "Attach a knowledge base or note at run time." },
];

function buildDefaultModeMap(
  modes: RoutingModeMeta[],
): Record<string, RoutingModePreference> {
  const result: Record<string, RoutingModePreference> = {};
  for (const mode of modes) {
    result[mode.capability] = {
      enabled: mode.default_enabled,
      require_confirm: mode.default_require_confirm,
    };
  }
  return result;
}

function normalizeModeMap(
  modes: RoutingModeMeta[],
  raw: Record<string, Partial<RoutingModePreference>> | undefined,
): Record<string, RoutingModePreference> {
  const result = buildDefaultModeMap(modes);
  if (!raw) return result;
  for (const mode of modes) {
    const entry = raw[mode.capability];
    if (!entry) continue;
    result[mode.capability] = {
      enabled:
        typeof entry.enabled === "boolean" ? entry.enabled : mode.default_enabled,
      require_confirm:
        typeof entry.require_confirm === "boolean"
          ? entry.require_confirm
          : mode.default_require_confirm,
    };
  }
  return result;
}

function modeMapsEqual(
  modes: RoutingModeMeta[],
  a: Record<string, RoutingModePreference>,
  b: Record<string, RoutingModePreference>,
): boolean {
  return modes.every((mode) => {
    const left = a[mode.capability];
    const right = b[mode.capability];
    return (
      Boolean(left?.enabled) === Boolean(right?.enabled) &&
      Boolean(left?.require_confirm) === Boolean(right?.require_confirm)
    );
  });
}

export function ChatAutoSection() {
  const { t } = useTranslation();
  const { registerExtension, pendingExtensionPayload, draftRevision } =
    useSettings();
  const [modes, setModes] = useState<RoutingModeMeta[]>(FALLBACK_ROUTING_MODES);
  const [saved, setSaved] = useState<ChatAutoSettings | null>(null);
  const [draft, setDraft] = useState<ChatAutoSettings | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    async function load() {
      setError(null);
      try {
        const response = await apiFetch(
          apiUrl(EXTENSION_ENDPOINTS["chat-auto"]),
        );
        const data = (await response.json().catch(() => ({}))) as {
          settings?: Partial<ChatAutoSettings>;
          modes?: RoutingModeMeta[];
          detail?: string;
        };
        if (!response.ok) {
          throw new Error(
            data.detail ? String(data.detail) : t("Failed to load settings"),
          );
        }
        if (cancelled) return;
        const resolvedModes =
          Array.isArray(data.modes) && data.modes.length > 0
            ? data.modes
            : FALLBACK_ROUTING_MODES;
        setModes(resolvedModes);
        const loaded: ChatAutoSettings = {
          capability_routing_enabled: Boolean(
            data.settings?.capability_routing_enabled,
          ),
          capability_routing_semantic_enabled: Boolean(
            data.settings?.capability_routing_semantic_enabled,
          ),
          capability_routing_modes: normalizeModeMap(
            resolvedModes,
            data.settings?.capability_routing_modes,
          ),
        };
        setSaved(loaded);
        const pending = pendingExtensionPayload("chat-auto") as
          | Partial<ChatAutoSettings>
          | undefined;
        setDraft({
          capability_routing_enabled:
            typeof pending?.capability_routing_enabled === "boolean"
              ? pending.capability_routing_enabled
              : loaded.capability_routing_enabled,
          capability_routing_semantic_enabled:
            typeof pending?.capability_routing_semantic_enabled === "boolean"
              ? pending.capability_routing_semantic_enabled
              : loaded.capability_routing_semantic_enabled,
          capability_routing_modes: normalizeModeMap(
            resolvedModes,
            pending?.capability_routing_modes ??
              loaded.capability_routing_modes,
          ),
        });
      } catch (err) {
        if (!cancelled) {
          const defaultModes = buildDefaultModeMap(FALLBACK_ROUTING_MODES);
          setError(err instanceof Error ? err.message : String(err));
          setModes(FALLBACK_ROUTING_MODES);
          setSaved({
            capability_routing_enabled: false,
            capability_routing_semantic_enabled: false,
            capability_routing_modes: defaultModes,
          });
          setDraft({
            capability_routing_enabled: false,
            capability_routing_semantic_enabled: false,
            capability_routing_modes: defaultModes,
          });
        }
      }
    }
    void load();
    return () => {
      cancelled = true;
    };
  }, [draftRevision, pendingExtensionPayload, t]);

  const payload = useMemo(() => draft, [draft]);
  const dirty =
    saved !== null &&
    draft !== null &&
    (saved.capability_routing_enabled !== draft.capability_routing_enabled ||
      saved.capability_routing_semantic_enabled !==
        draft.capability_routing_semantic_enabled ||
      !modeMapsEqual(
        modes,
        saved.capability_routing_modes,
        draft.capability_routing_modes,
      ));
  const draftRef = useRef(draft);
  draftRef.current = draft;
  const modesRef = useRef(modes);
  modesRef.current = modes;
  const save = useCallback(async () => {
    const current = draftRef.current;
    if (current === null) return;
    setError(null);
    try {
      const response = await apiFetch(
        apiUrl(EXTENSION_ENDPOINTS["chat-auto"]),
        {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(current),
        },
      );
      const data = (await response.json().catch(() => ({}))) as {
        settings?: Partial<ChatAutoSettings>;
        modes?: RoutingModeMeta[];
        detail?: string;
      };
      if (!response.ok) {
        throw new Error(
          data.detail
            ? String(data.detail)
            : t("Failed to save settings"),
        );
      }
      const resolvedModes =
        Array.isArray(data.modes) && data.modes.length > 0
          ? data.modes
          : modesRef.current;
      setModes(resolvedModes);
      const next: ChatAutoSettings = {
        capability_routing_enabled: Boolean(
          data.settings?.capability_routing_enabled,
        ),
        capability_routing_semantic_enabled: Boolean(
          data.settings?.capability_routing_semantic_enabled,
        ),
        capability_routing_modes: normalizeModeMap(
          resolvedModes,
          data.settings?.capability_routing_modes ??
            current.capability_routing_modes,
        ),
      };
      setSaved(next);
      setDraft(next);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
      throw err;
    }
  }, [t]);

  useEffect(() => {
    if (!payload) return;
    registerExtension("chat-auto", { dirty, save, payload });
    return () => registerExtension("chat-auto", null);
  }, [dirty, payload, registerExtension, save]);

  const updateMode = (
    capability: string,
    patch: Partial<RoutingModePreference>,
  ) => {
    setDraft((prev) => {
      if (!prev) return prev;
      const existing = prev.capability_routing_modes[capability] ?? {
        enabled: true,
        require_confirm: false,
      };
      return {
        ...prev,
        capability_routing_modes: {
          ...prev.capability_routing_modes,
          [capability]: {
            ...existing,
            ...patch,
          },
        },
      };
    });
  };

  const resetModesToDefaults = () => {
    setDraft((prev) =>
      prev
        ? {
            ...prev,
            capability_routing_modes: buildDefaultModeMap(modes),
          }
        : prev,
    );
  };

  const matchesDefaults =
    draft !== null &&
    modeMapsEqual(
      modes,
      draft.capability_routing_modes,
      buildDefaultModeMap(modes),
    );

  if (draft === null) return null;
  return (
    <SettingSection
      title={t("Auto")}
      description={t(
        "When Auto is on, Chat can switch this turn to a specialized mode. Routing rules stay on the server.",
      )}
    >
      {error ? (
        <p role="alert" className="mb-3 text-[13px] text-red-600">
          {error}
        </p>
      ) : null}
      <SettingRow
        title={t("Automatically choose a specialized mode")}
        description={t(
          "Leave this off to keep new conversations in Chat unless you turn Auto on for that conversation.",
        )}
        control={
          <Toggle
            checked={draft.capability_routing_enabled}
            onChange={(next) =>
              setDraft({ ...draft, capability_routing_enabled: next })
            }
          />
        }
      />
      <SettingRow
        title={t("Recognize paraphrases")}
        description={t(
          "Leave this off to keep Auto on explicit requests only. If recognition is unsure or unavailable, the turn stays in Chat.",
        )}
        control={
          <Toggle
            checked={draft.capability_routing_semantic_enabled}
            onChange={(next) =>
              setDraft({
                ...draft,
                capability_routing_semantic_enabled: next,
              })
            }
          />
        }
      />
      <div className="mt-4 border-t border-[color-mix(in_srgb,var(--border)_70%,transparent)] pt-4">
        <div className="mb-3 flex flex-wrap items-start justify-between gap-2">
          <div>
            <h3 className="text-[13.5px] font-medium text-[var(--foreground)]">
              {t("Per-mode Auto routing")}
            </h3>
            <p className="mt-0.5 text-[12px] text-[var(--muted-foreground)]">
              {t(
                "Choose which modes Auto may switch into and whether confirmation is required first. Changes apply on the next new turn.",
              )}
            </p>
          </div>
          <button
            type="button"
            disabled={matchesDefaults}
            onClick={resetModesToDefaults}
            className="shrink-0 rounded-md border border-[var(--border)] bg-[var(--card)] px-2.5 py-1 text-[12px] font-medium text-[var(--foreground)] transition-colors hover:bg-[var(--secondary)] disabled:cursor-not-allowed disabled:opacity-45"
          >
            {t("Reset to defaults")}
          </button>
        </div>
        {!draft.capability_routing_enabled ? (
          <p className="mb-3 rounded-lg border border-dashed border-[var(--border)] bg-[color-mix(in_srgb,var(--muted)_35%,transparent)] px-3 py-2 text-[12px] text-[var(--muted-foreground)]">
            {t(
              "Global Auto is currently off. Changes here apply once Auto is enabled globally or for a conversation.",
            )}
          </p>
        ) : null}
        <div className="overflow-hidden rounded-lg border border-[color-mix(in_srgb,var(--border)_75%,transparent)]">
          <table className="w-full border-collapse text-left text-[12.5px]">
            <thead>
              <tr className="border-b border-[color-mix(in_srgb,var(--border)_75%,transparent)] bg-[color-mix(in_srgb,var(--secondary)_55%,var(--card))] text-[11.5px] font-medium text-[var(--muted-foreground)]">
                <th className="px-3 py-2">{t("Mode")}</th>
                <th className="w-[120px] px-3 py-2 text-center">
                  {t("Auto routing")}
                </th>
                <th className="w-[140px] px-3 py-2 text-center">
                  {t("Confirm first")}
                </th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[color-mix(in_srgb,var(--border)_55%,transparent)]">
              <tr className="bg-[color-mix(in_srgb,var(--muted)_20%,transparent)]">
                <td className="px-3 py-2.5">
                  <div className="font-medium text-[var(--foreground)]">
                    {t(getModeBadgeLabel("chat"))}
                  </div>
                  <div className="mt-0.5 text-[11.5px] text-[var(--muted-foreground)]">
                    {t("Always-on fallback")}
                  </div>
                </td>
                <td className="px-3 py-2.5 text-center text-[11.5px] text-[var(--muted-foreground)]">
                  {t("Always on")}
                </td>
                <td className="px-3 py-2.5 text-center text-[11.5px] text-[var(--muted-foreground)]">
                  —
                </td>
              </tr>
              {modes.map((mode) => {
                const pref = draft.capability_routing_modes[
                  mode.capability
                ] ?? {
                  enabled: mode.default_enabled,
                  require_confirm: mode.default_require_confirm,
                };
                const label = t(getModeBadgeLabel(mode.capability));
                const hints: string[] = [];
                if (!mode.available) hints.push(t("Unavailable"));
                if (mode.supports_background) {
                  hints.push(t("Supports background"));
                }
                if (mode.prerequisite_hint) {
                  hints.push(t(mode.prerequisite_hint));
                }
                return (
                  <tr
                    key={mode.capability}
                    className={
                      !mode.available || !pref.enabled ? "opacity-65" : undefined
                    }
                  >
                    <td className="px-3 py-2.5">
                      <div className="font-medium text-[var(--foreground)]">
                        {label}
                      </div>
                      {hints.length > 0 ? (
                        <div className="mt-0.5 text-[11.5px] text-[var(--muted-foreground)]">
                          {hints.join(" · ")}
                        </div>
                      ) : null}
                    </td>
                    <td className="px-3 py-2.5">
                      <div className="flex justify-center">
                        <Toggle
                          checked={pref.enabled}
                          disabled={!mode.available}
                          label={t("{{mode}} Auto routing", { mode: label })}
                          onChange={(next) =>
                            updateMode(mode.capability, { enabled: next })
                          }
                        />
                      </div>
                    </td>
                    <td className="px-3 py-2.5">
                      <div className="flex justify-center">
                        <Toggle
                          checked={pref.require_confirm}
                          disabled={!mode.available || !pref.enabled}
                          label={t("{{mode}} require confirmation", {
                            mode: label,
                          })}
                          onChange={(next) =>
                            updateMode(mode.capability, {
                              require_confirm: next,
                            })
                          }
                        />
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </div>
    </SettingSection>
  );
}

type StarterSettingsPayload = {
  settings: StarterSettings;
  bounds: { trace_count: [number, number] };
};

export default function StarterSettingsPage() {
  const { t } = useTranslation();
  const { registerExtension, pendingExtensionPayload, draftRevision } =
    useSettings();
  const [payload, setPayload] = useState<StarterSettingsPayload | null>(null);
  const [draft, setDraft] = useState<StarterSettings | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    async function load() {
      setLoading(true);
      setError(null);
      try {
        const response = await apiFetch(
          apiUrl(EXTENSION_ENDPOINTS["chat-starters"]),
        );
        const data = (await response.json().catch(() => ({}))) as
          StarterSettingsPayload | { detail?: string };
        if (!response.ok) {
          throw new Error(
            "detail" in data && data.detail
              ? String(data.detail)
              : t("Failed to load starter settings."),
          );
        }
        if (cancelled) return;
        const next = data as StarterSettingsPayload;
        setPayload(next);
        // An edit left behind earlier in this session (or parked in a saved
        // draft) wins over the server value — leaving the page is not a way
        // to discard changes. Spread over the server value because a draft
        // parked before a field existed does not carry it.
        const pending = pendingExtensionPayload("chat-starters") as
          Partial<StarterSettings> | undefined;
        setDraft({ ...next.settings, ...pending });
      } catch (err) {
        if (!cancelled)
          setError(err instanceof Error ? err.message : String(err));
      } finally {
        if (!cancelled) setLoading(false);
      }
    }
    load();
    return () => {
      cancelled = true;
    };
  }, [draftRevision, pendingExtensionPayload, t]);

  const dirty = useMemo(
    () =>
      Boolean(
        payload &&
          draft &&
          (payload.settings.trace_count !== draft.trace_count ||
            payload.settings.ask_hint_enabled !== draft.ask_hint_enabled),
      ),
    [draft, payload],
  );

  // Flush through the global Apply (top toolbar) instead of a local button.
  const draftRef = useRef(draft);
  draftRef.current = draft;
  const save = useCallback(async () => {
    const current = draftRef.current;
    if (!current) return;
    setError(null);
    try {
      const response = await apiFetch(
        apiUrl(EXTENSION_ENDPOINTS["chat-starters"]),
        {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(current),
        },
      );
      const data = (await response.json().catch(() => ({}))) as
        StarterSettingsPayload | { detail?: string };
      if (!response.ok) {
        throw new Error(
          "detail" in data && data.detail
            ? String(data.detail)
            : t("Failed to save starter settings."),
        );
      }
      const next = data as StarterSettingsPayload;
      setPayload(next);
      setDraft({ ...next.settings });
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
      throw err;
    }
  }, [t]);

  useEffect(() => {
    registerExtension("chat-starters", { dirty, save, payload: draft });
    return () => registerExtension("chat-starters", null);
  }, [dirty, draft, save, registerExtension]);

  const bounds = payload?.bounds.trace_count;

  return (
    <div>
      <SettingsPageHeader
        title={t("Conversation")}
        description={t(
          "Manage home suggestions and how long DeepTutor waits for replies.",
        )}
      />

      <ChatResponseTimeoutSection />
      <ChatConsultSection />
      <ChatAutoSection />

      {loading && (
        <div className="flex items-center gap-2 text-[13px] text-[var(--muted-foreground)]">
          <Loader2 className="h-4 w-4 animate-spin" />
          {t("Loading starter settings...")}
        </div>
      )}

      {!loading && error && (
        <div className="mb-5 rounded-xl border border-red-500/30 bg-red-500/10 px-4 py-3 text-[13px] text-red-600 dark:text-red-300">
          {error}
        </div>
      )}

      {!loading && payload && draft && (
        <SettingSection
          title={t("Starting points")}
          description={t(
            "Your consolidated memory is always included. This controls how much raw recent activity goes with it — conversations, practice questions, searches, documents, in one list ordered by time.",
          )}
        >
          <SettingRow
            title={t("Recent activities")}
            description={t(
              "More gives the model a longer view of what you have touched; fewer keeps it focused on this week. Takes effect the next time the lines are regenerated.",
            )}
            control={
              <input
                className={`${inputClass} w-28`}
                type="number"
                min={bounds?.[0] ?? 3}
                max={bounds?.[1] ?? 100}
                value={draft.trace_count}
                onChange={(event) =>
                  setDraft((current) =>
                    current
                      ? { ...current, trace_count: Number(event.target.value) }
                      : current,
                  )
                }
              />
            }
          />
        </SettingSection>
      )}

      {!loading && payload && draft && (
        <SettingSection title={t("Composer")}>
          <SettingRow
            title={t("Suggest my next message")}
            description={t(
              "After each reply, the input box shows a guess at what you might type next; Tab accepts it. Turn this off when practicing in chat — the likeliest next message to a question is its answer.",
            )}
            control={
              <Toggle
                checked={draft.ask_hint_enabled}
                onChange={(next) =>
                  setDraft((current) =>
                    current ? { ...current, ask_hint_enabled: next } : current,
                  )
                }
              />
            }
          />
        </SettingSection>
      )}

      {!loading && payload && (
        <p className="mt-5 text-[11.5px] leading-relaxed text-[var(--muted-foreground)]">
          {t("These lines are written by the active model unless you pin one.")}{" "}
          <Link
            href="/settings/task-models"
            className="inline-flex items-center gap-1 text-[var(--foreground)] underline-offset-2 hover:underline"
          >
            {t("Task models")}
            <ArrowUpRight className="h-3 w-3" />
          </Link>
        </p>
      )}
    </div>
  );
}
