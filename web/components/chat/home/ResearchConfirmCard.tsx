"use client";

import { useTranslation } from "react-i18next";

import type { StreamEvent } from "@/features/chat/model/protocol";

export type ResearchConfirmationChoice = "background" | "foreground" | "chat";

export type ResearchConfirmation = {
  turn_id: string;
  status: string;
  choices: ResearchConfirmationChoice[];
  capability?: string;
};

const CHOICES: ResearchConfirmationChoice[] = ["background", "foreground", "chat"];

function asRecord(value: unknown): Record<string, unknown> | null {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

export function readResearchConfirmation(
  events: Array<Pick<StreamEvent, "type" | "metadata">> | undefined,
): ResearchConfirmation | null {
  if (!events?.length) return null;
  let pending: ResearchConfirmation | null = null;
  for (const event of events) {
    if (event.type === "wait_for_input") {
      const record = asRecord(event.metadata?.research_confirmation);
      if (!record) continue;
      const choices = Array.isArray(record.choices)
        ? record.choices.filter((choice): choice is ResearchConfirmationChoice =>
            CHOICES.includes(choice as ResearchConfirmationChoice),
          )
        : [];
      if (
        typeof record.turn_id === "string" &&
        record.status === "waiting_input" &&
        choices.length >= 2
      ) {
        const routeRecord = asRecord(event.metadata?.capability_route);
        const cap =
          typeof record.capability === "string"
            ? record.capability
            : typeof routeRecord?.suggested_capability === "string"
              ? routeRecord.suggested_capability
              : undefined;
        pending = {
          turn_id: record.turn_id,
          status: "waiting_input",
          choices,
          capability: cap,
        };
      }
      continue;
    }
    if (pending) pending = null;
  }
  return pending;
}

const CHOICE_LABELS: Record<ResearchConfirmationChoice, string> = {
  background: "Run in background (recommended)",
  foreground: "Run in this conversation",
  chat: "Stay in Chat",
};

const CHOICE_CLASS: Record<ResearchConfirmationChoice, string> = {
  background:
    "inline-flex h-[30px] items-center rounded-full bg-[var(--foreground)] px-3 text-[12px] font-medium text-[var(--background)] hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-45",
  foreground:
    "inline-flex h-[30px] items-center rounded-full border border-[var(--border)] bg-[var(--card)] px-3 text-[12px] font-medium text-[var(--foreground)] hover:bg-[var(--secondary)]",
  chat: "inline-flex h-[30px] items-center rounded-full px-2 text-[12px] font-medium text-[var(--muted-foreground)] hover:bg-[color-mix(in_srgb,var(--foreground)_5%,transparent)] hover:text-[var(--foreground)]",
};

import { getModeBadgeLabel } from "@/features/chat/messages/mode-badge";

export default function ResearchConfirmCard({
  confirmation,
  backgroundDisabled = false,
  backgroundLimit,
  onChoose,
}: {
  confirmation: ResearchConfirmation;
  backgroundDisabled?: boolean;
  backgroundLimit?: number;
  onChoose: (choice: ResearchConfirmationChoice) => void;
}) {
  const { t } = useTranslation();
  const targetCap = confirmation.capability || "deep_research";
  const isResearch = targetCap === "deep_research";
  const supportsBackground = confirmation.choices.includes("background");
  const modeLabel = t(getModeBadgeLabel(targetCap));
  const limitHint =
    supportsBackground && backgroundDisabled && backgroundLimit
      ? t("Background task limit reached ({{limit}}/{{limit}})", {
          limit: backgroundLimit,
        })
      : undefined;
  return (
    <div
      role="group"
      aria-label={
        isResearch
          ? t("Deep Research needs confirmation")
          : t("{{mode}} needs confirmation", { mode: modeLabel })
      }
      className="mx-auto mt-3 w-full max-w-[960px] overflow-hidden rounded-xl border border-[var(--border)] bg-[var(--card)] text-[13px] text-[var(--foreground)]"
    >
      <div className="px-4 py-3.5">
        <p className="flex flex-wrap items-center gap-2 font-semibold">
          <span className="inline-flex items-center rounded-full border border-[color-mix(in_srgb,var(--primary)_28%,var(--border))] bg-[color-mix(in_srgb,var(--primary)_8%,var(--card))] px-2 py-0.5 text-[11.5px] font-medium text-[var(--primary)]">
            {t("Waiting for confirmation")}
          </span>
          {isResearch
            ? t("Deep Research has not started")
            : t("{{mode}} has not started", { mode: modeLabel })}
        </p>
        <p className="mt-1.5 text-[12.5px] text-[var(--muted-foreground)]">
          {isResearch && supportsBackground
            ? t(
                "Research has not started. Choose whether to run it in the background, in this conversation, or stay in Chat.",
              )
            : supportsBackground
              ? t(
                  "{{mode}} has not started. Choose whether to run it in the background, in this conversation, or stay in Chat.",
                  { mode: modeLabel },
                )
              : t(
                  "{{mode}} has not started. Choose whether to run it in this conversation or stay in Chat.",
                  { mode: modeLabel },
                )}
        </p>
      </div>
      <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[color-mix(in_srgb,var(--border)_65%,transparent)] bg-[color-mix(in_srgb,var(--secondary)_60%,var(--card))] px-4 py-2.5">
        <div className="flex flex-wrap items-center gap-2">
          {confirmation.choices.map((choice) => {
            const disabled = choice === "background" && backgroundDisabled;
            return (
              <button
                key={choice}
                type="button"
                disabled={disabled}
                title={disabled ? limitHint : undefined}
                className={CHOICE_CLASS[choice]}
                onClick={() => onChoose(choice)}
              >
                {t(CHOICE_LABELS[choice])}
              </button>
            );
          })}
        </div>
        <span className="text-[11.5px] text-[var(--muted-foreground)]">
          {limitHint || t("This confirmation stays after refresh")}
        </span>
      </div>
    </div>
  );
}
