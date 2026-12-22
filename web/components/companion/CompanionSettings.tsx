"use client";

import { useTranslation } from "react-i18next";
import type { CompanionPersona } from "@/lib/companion-api";

type CompanionSettingsProps = {
  personas: CompanionPersona[];
  currentId: string | null;
  switchingId: string | null;
  onSwitch: (personaId: string) => void;
};

/** Settings panel: switch the companion's personality. The running conversation
 * and history are untouched, and no greeting is re-sent. */
export function CompanionSettings({ personas, currentId, switchingId, onSwitch }: CompanionSettingsProps) {
  const { t } = useTranslation();

  return (
    <div className="border border-[var(--border)] bg-[var(--card)] rounded-xl shadow-xl px-4 py-3">
      <div className="text-xs font-medium text-[var(--muted-foreground)]">{t("Companion settings")}</div>

      <div className="mt-3 space-y-1.5">
        {personas.map((persona) => {
          const isCurrent = persona.id === currentId;
          const isSwitching = switchingId === persona.id;
          const disabled = isCurrent || isSwitching;
          return (
            <button
              key={persona.id}
              type="button"
              onClick={() => { if (!disabled) onSwitch(persona.id); }}
              disabled={disabled}
              className={`flex w-full items-center justify-between gap-2 rounded-lg border px-3 py-2 text-sm text-left transition-colors ${
                isCurrent
                  ? "border-[var(--primary)] bg-[var(--primary)]/5"
                  : "border-[var(--border)] bg-transparent hover:border-[var(--ring)]"
              } disabled:cursor-not-allowed`}
            >
              <span className={isCurrent ? "font-medium text-[var(--foreground)]" : "text-[var(--muted-foreground)]"}>
                {persona.name}
              </span>
              <span className={`shrink-0 text-xs ${isCurrent ? "font-medium text-[var(--primary)]" : "text-[var(--muted-foreground)]"}`}>
                {isCurrent ? t("Current") : t("Switch to")}
              </span>
            </button>
          );
        })}
      </div>

      <p className="mt-3 text-[11px] text-[var(--muted-foreground)]">
        {t("Changing personality keeps your conversation and history unchanged.")}
      </p>
    </div>
  );
}
