"use client";

import { useTranslation } from "react-i18next";

/** Shown in the message area before the first conversation exists. */
export function CompanionEmptyState() {
  const { t } = useTranslation();

  return (
    <div className="rounded-2xl border border-dashed border-[var(--border)] bg-[var(--background)]/50 p-4 text-xs leading-6 text-[var(--muted-foreground)]">
      <p className="mb-1.5 font-medium text-[var(--foreground)]">{t("No messages yet.")}</p>
      <p>{t("Ask your companion anything to get started.")}</p>
    </div>
  );
}
