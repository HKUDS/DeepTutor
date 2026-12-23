"use client";

import { useTranslation } from "react-i18next";

import { getModeBadgeLabel } from "@/features/chat/messages/mode-badge";
import {
  shouldShowRoutingNotice,
  type CapabilityRouteDecision,
} from "@/features/chat/routing/capability-route";

export default function RoutingNotice({
  route,
  onReturnToChatOnly,
}: {
  route: CapabilityRouteDecision;
  onReturnToChatOnly: () => void;
}) {
  const { t } = useTranslation();
  if (!shouldShowRoutingNotice(route)) return null;
  return (
    <div
      role="status"
      className="mx-auto mb-2 flex w-full max-w-[960px] items-start justify-between gap-3 rounded-xl border border-[var(--border)] bg-[var(--muted)]/40 px-4 py-3 text-[13px] text-[var(--foreground)]"
    >
      <div className="min-w-0">
        <p className="font-medium">
          {t("Auto switched this turn to {{mode}}", {
            mode: t(getModeBadgeLabel(route.capability)),
          })}
        </p>
        {route.reason ? (
          <p className="mt-1 text-[var(--muted-foreground)]">{route.reason}</p>
        ) : null}
      </div>
      <button
        type="button"
        className="shrink-0 rounded-lg px-2 py-1 text-[12px] font-medium text-[var(--foreground)] underline-offset-2 hover:underline"
        onClick={onReturnToChatOnly}
      >
        {t("Return to Chat-only")}
      </button>
    </div>
  );
}
