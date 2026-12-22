"use client";

import { useTranslation } from "react-i18next";

/** Animated three-dot indicator shown while the companion's turn is in progress. */
export function CompanionTypingIndicator() {
  const { t } = useTranslation();

  return (
    <div className="mr-auto max-w-[85%] min-w-[140px] flex items-center gap-2 rounded-2xl border border-[var(--border)] bg-[var(--card)] px-3.5 py-2.5 text-sm text-[var(--muted-foreground)]">
      <span className="flex gap-1" aria-hidden="true">
        {["0ms", "200ms", "400ms"].map((delay) => (
          <span
            key={delay}
            className="h-[5px] w-[5px] rounded-full bg-[var(--muted-foreground)] animate-bounce"
            style={{ animationDelay: delay }}
          />
        ))}
      </span>
      <span>{t("Thinking…")}</span>
    </div>
  );
}
