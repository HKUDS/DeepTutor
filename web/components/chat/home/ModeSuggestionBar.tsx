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
  const text = t(
    "Staying in {{current}}. You can use {{mode}} once for that request.",
    { current, mode },
  );
  return (
    <div
      role="status"
      title={text}
      className="mx-auto mb-1.5 flex min-h-[28px] w-full max-w-[960px] items-center justify-between gap-2.5 rounded-lg border border-dashed border-[color-mix(in_srgb,var(--border)_70%,transparent)] bg-[color-mix(in_srgb,var(--muted)_18%,transparent)] px-2.5 py-[3px] text-[11.5px] leading-[1.4] text-[var(--muted-foreground)]"
    >
      <p className="min-w-0 flex-1 truncate">{text}</p>
      <div className="flex shrink-0 items-center gap-1">
        <button
          type="button"
          className="whitespace-nowrap rounded-md px-[7px] py-[2px] text-[11.5px] font-medium text-[var(--foreground)] transition-colors hover:bg-[color-mix(in_srgb,var(--foreground)_6%,transparent)]"
          onClick={onAccept}
        >
          {t("Use {{mode}} once", { mode })}
        </button>
        {onDismiss ? (
          <button
            type="button"
            className="whitespace-nowrap rounded-md px-[7px] py-[2px] text-[11.5px] font-normal text-[var(--muted-foreground)] transition-colors hover:bg-[color-mix(in_srgb,var(--foreground)_6%,transparent)] hover:text-[var(--foreground)]"
            onClick={onDismiss}
          >
            {t("Dismiss")}
          </button>
        ) : null}
      </div>
    </div>
  );
}
