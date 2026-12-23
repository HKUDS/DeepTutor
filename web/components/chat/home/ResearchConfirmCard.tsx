"use client";

import { useTranslation } from "react-i18next";

import type { StreamEvent } from "@/features/chat/model/protocol";

export type ResearchConfirmationChoice = "background" | "foreground" | "chat";

export type ResearchConfirmation = {
  turn_id: string;
  status: string;
  choices: ResearchConfirmationChoice[];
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
        choices.length === 3
      ) {
        pending = {
          turn_id: record.turn_id,
          status: "waiting_input",
          choices,
        };
      }
      continue;
    }
    if (pending) pending = null;
  }
  return pending;
}

const CHOICE_LABELS: Record<ResearchConfirmationChoice, string> = {
  background: "Run in background",
  foreground: "Run in this conversation",
  chat: "Stay in Chat",
};

export default function ResearchConfirmCard({
  confirmation,
  onChoose,
}: {
  confirmation: ResearchConfirmation;
  onChoose: (choice: ResearchConfirmationChoice) => void;
}) {
  const { t } = useTranslation();
  return (
    <div
      role="group"
      aria-label={t("Deep Research needs confirmation")}
      className="mx-auto mt-3 w-full max-w-[960px] rounded-xl border border-[var(--border)] bg-[var(--muted)]/40 px-4 py-3 text-[13px] text-[var(--foreground)]"
    >
      <p className="font-medium">{t("Deep Research needs confirmation")}</p>
      <p className="mt-1 text-[var(--muted-foreground)]">
        {t(
          "Research has not started. Choose whether to run it in the background, in this conversation, or stay in Chat.",
        )}
      </p>
      <div className="mt-3 flex flex-wrap gap-2">
        {confirmation.choices.map((choice) => (
          <button
            key={choice}
            type="button"
            className="rounded-lg border border-[var(--border)] px-3 py-1.5 text-[12px] font-medium hover:bg-[var(--muted)]"
            onClick={() => onChoose(choice)}
          >
            {t(CHOICE_LABELS[choice])}
          </button>
        ))}
      </div>
    </div>
  );
}
