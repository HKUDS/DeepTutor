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
}: {
  route: CapabilityRouteDecision;
  onAccept: () => void;
}) {
  const { t } = useTranslation();
  if (!shouldShowModeSuggestion(route) || !route.suggested_capability) return null;
  const mode = t(getModeBadgeLabel(route.suggested_capability));
  return (
    <div
      role="status"
      className="mx-auto mb-2 flex w-full max-w-[960px] items-center justify-between gap-3 rounded-xl border border-[var(--border)] bg-[var(--muted)]/30 px-4 py-2 text-[13px] text-[var(--foreground)]"
    >
      <p className="min-w-0">
        {t("This workspace can use {{mode}} once for that request.", { mode })}
      </p>
      <button
        type="button"
        className="shrink-0 rounded-lg px-2 py-1 text-[12px] font-medium underline-offset-2 hover:underline"
        onClick={onAccept}
      >
        {t("Use {{mode}} once", { mode })}
      </button>
    </div>
  );
}
