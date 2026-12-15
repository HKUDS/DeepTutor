"use client";

import { useState } from "react";
import { Check } from "lucide-react";
import { useTranslation } from "react-i18next";
import type { CompanionPersona } from "@/lib/companion-api";

/** Modal shown while no personality has been confirmed yet. Default selection is
 * the `classmate` persona (or the first one) until the user picks and confirms. */
export function PersonaPicker({ personas, onConfirm, onConfirmDisabled }: {
  personas: CompanionPersona[];
  onConfirm: (personaId: string) => void;
  onConfirmDisabled: boolean;
}) {
  const { t } = useTranslation();
  const [selectedId, setSelectedId] = useState<string | null>(
    () => personas.find((p) => p.id === "classmate")?.id ?? personas[0]?.id ?? null,
  );

  return (
    <div className="fixed inset-0 z-[60] flex items-center justify-center bg-black/40 p-4">
      <div
        role="dialog"
        aria-modal="true"
        aria-label={t("Choose a personality")}
        className="relative w-full max-w-md rounded-2xl border border-[var(--border)] bg-[var(--card)] px-5 py-5 shadow-2xl"
      >
        <h2 className="text-sm font-semibold text-[var(--foreground)]">{t("Choose a personality")}</h2>
        <p className="mt-1 text-xs text-[var(--muted-foreground)]">{t("Pick the way your companion talks with you.")}</p>

        <div className="mt-4 flex flex-col gap-2">
          {personas.map((persona) => {
            const selected = selectedId === persona.id;
            return (
              <button
                key={persona.id}
                type="button"
                onClick={() => setSelectedId(persona.id)}
                aria-pressed={selected}
                className={`flex items-start gap-3 rounded-xl border p-3 text-left transition-colors ${
                  selected
                    ? "border-[var(--primary)] bg-[var(--primary)]/5"
                    : "border-[var(--border)] bg-[var(--background)]/60 hover:border-[var(--ring)]"
                }`}
              >
                <span
                  aria-hidden="true"
                  className="mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded-full border"
                  style={{
                    borderColor: selected ? "var(--primary)" : "var(--border)",
                    background: selected ? "var(--primary)" : "var(--background)",
                  }}
                >
                  {selected && <Check className="h-3 w-3 text-white" />}
                </span>
                <div>
                  <div className="font-medium text-[var(--foreground)]">{persona.name}</div>
                  <p className="text-xs text-[var(--muted-foreground)]">{persona.description}</p>
                </div>
              </button>
            );
          })}
        </div>

        <div className="mt-5 flex justify-end gap-2">
          <button
            type="button"
            onClick={() => onConfirm(selectedId ?? "")}
            disabled={!selectedId || onConfirmDisabled}
            className="rounded-xl bg-[var(--primary)] px-4 py-2 text-sm font-medium text-[var(--primary-foreground)] transition-opacity disabled:cursor-not-allowed disabled:opacity-50"
          >
            {t("Confirm")}
          </button>
        </div>
      </div>
    </div>
  );
}
