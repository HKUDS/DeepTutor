"use client";

import { useTranslation } from "react-i18next";

import { getModeBadgeLabel } from "@/features/chat/messages/mode-badge";
import {
  shouldShowModeSuggestion,
  type CapabilityRouteDecision,
} from "@/features/chat/routing/capability-route";

export { shouldShowModeSuggestion };

export default function ModeSuggestionBar({
  route,
  onAccept,
  onDismiss,
}: {
  route: CapabilityRouteDecision;
  onAccept: () => void;
  onDismiss?: () => void;
}) {
  const { t } = useTranslation();
  if (!shouldShowModeSuggestion(route) || !route.suggested_capability) return null;
  const mode = t(getModeBadgeLabel(route.suggested_capability));
  const current = t(getModeBadgeLabel(route.capability || "chat"));
  return (
    <div
      role="status"
      className="mx-auto mb-2 flex w-full max-w-[960px] items-center justify-between gap-3 rounded-xl border border-dashed border-[var(--border)] bg-[color-mix(in_srgb,var(--muted)_26%,var(--card))] px-3.5 py-2 text-[13px] text-[var(--foreground)]"
    >
      <p className="min-w-0 text-[12.5px] text-[var(--muted-foreground)]">
        {t("Staying in {{current}}. You can use {{mode}} once for that request.", {
          current,
          mode,
        })}
      </p>
      <div className="flex shrink-0 items-center gap-2">
        <button
          type="button"
          className="inline-flex h-[30px] items-center rounded-full border border-[var(--border)] bg-[var(--card)] px-3 text-[12px] font-medium text-[var(--foreground)] hover:bg-[var(--secondary)]"
          onClick={onAccept}
        >
          {t("Use {{mode}} once", { mode })}
        </button>
        {onDismiss ? (
          <button
            type="button"
            className="inline-flex h-[30px] items-center rounded-full px-2 text-[12px] font-medium text-[var(--muted-foreground)] hover:bg-[color-mix(in_srgb,var(--foreground)_5%,transparent)] hover:text-[var(--foreground)]"
            onClick={onDismiss}
          >
            {t("Dismiss suggestion")}
          </button>
        ) : null}
      </div>
    </div>
  );
}
