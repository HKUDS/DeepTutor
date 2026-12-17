"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { SettingRow, SettingSection, selectClass, selectOptionClass } from "./shared";
import { useSettings } from "@/features/settings/store/SettingsStore";
import { apiFetch, apiUrl } from "@/lib/api";
import { publishDefaultPersona, resolveDefaultPersona } from "@/lib/default-persona";
import { listPersonas, type PersonaInfo } from "@/lib/personas-api";
import { EXTENSION_ENDPOINTS } from "@/lib/settings-extensions";

/**
 * Per-user default persona for new chats (#3623). Self-contained like the
 * chat-timeout section: its own load, saved through the global Apply via
 * the dedicated ``/settings/default-persona`` endpoint. A saved default
 * whose persona has since been deleted reads as Default here, matching
 * the fallback the turn path applies.
 */
export default function DefaultPersonaSection() {
  const { t } = useTranslation();
  const { registerExtension, pendingExtensionPayload, draftRevision } =
    useSettings();
  const [personas, setPersonas] = useState<PersonaInfo[]>([]);
  const [value, setValue] = useState("");
  const [initial, setInitial] = useState("");
  const [message, setMessage] = useState("");
  const [loaded, setLoaded] = useState(false);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const [response, available] = await Promise.all([
          apiFetch(apiUrl("/api/settings")),
          listPersonas(),
        ]);
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        const data = (await response.json().catch(() => ({}))) as {
          ui?: { default_persona?: unknown };
        };
        const resolved = resolveDefaultPersona(
          data?.ui?.default_persona,
          available.map((persona) => persona.name),
        );
        if (cancelled) return;
        const pending = pendingExtensionPayload("default-persona") as
          { default_persona?: string } | undefined;
        setPersonas(available);
        setValue(pending?.default_persona ?? resolved);
        setInitial(resolved);
        setLoaded(true);
      } catch (err) {
        if (!cancelled)
          setMessage(err instanceof Error ? err.message : String(err));
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [draftRevision, pendingExtensionPayload]);

  const dirty = loaded && value !== initial;

  // Flush through the global Apply (top toolbar) instead of a local button.
  const valueRef = useRef(value);
  valueRef.current = value;
  const save = useCallback(async () => {
    setMessage("");
    try {
      const next = valueRef.current;
      const response = await apiFetch(
        apiUrl(EXTENSION_ENDPOINTS["default-persona"]),
        {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ default_persona: next }),
        },
      );
      if (!response.ok) throw new Error(t("Failed to save."));
      setInitial(next);
      publishDefaultPersona(next);
    } catch (err) {
      setMessage(err instanceof Error ? err.message : String(err));
      throw err;
    }
  }, [t]);

  useEffect(() => {
    registerExtension("default-persona", {
      dirty,
      save,
      payload: loaded ? { default_persona: value } : null,
    });
    return () => registerExtension("default-persona", null);
  }, [dirty, loaded, save, value, registerExtension]);

  return (
    <SettingSection
      title={t("Default persona")}
      description={t(
        "The persona new chats start with. You can still change or clear it in any conversation; existing conversations keep theirs.",
      )}
    >
      <SettingRow
        title={t("Persona for new chats")}
        control={
          <select
            aria-label={t("Persona for new chats")}
            className={`${selectClass} min-w-[220px] pr-8`}
            disabled={!loaded}
            value={value}
            onChange={(event) => setValue(event.target.value)}
          >
            <option value="" className={selectOptionClass}>
              {t("No persona")}
            </option>
            {personas.map((persona) => (
              <option
                key={persona.name}
                value={persona.name}
                className={selectOptionClass}
              >
                {persona.name}
              </option>
            ))}
          </select>
        }
      />
      {message && (
        <p className="px-1 pb-3 text-[11.5px] text-[var(--muted-foreground)]">
          {message}
        </p>
      )}
    </SettingSection>
  );
}
