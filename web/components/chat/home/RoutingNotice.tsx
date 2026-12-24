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
  const mode = t(getModeBadgeLabel(route.capability));
  return (
    <div
      role="status"
      className="mx-auto mb-2 flex w-full max-w-[960px] items-start justify-between gap-3 rounded-xl border border-[var(--border)] bg-[color-mix(in_srgb,var(--muted)_42%,var(--card))] px-3.5 py-2.5 text-[13px] text-[var(--foreground)]"
    >
      <div className="min-w-0">
        <div className="flex flex-wrap items-center gap-2">
          <span className="inline-flex items-center gap-1.5 rounded-full border border-[color-mix(in_srgb,var(--primary)_28%,var(--border))] bg-[color-mix(in_srgb,var(--primary)_8%,var(--card))] px-2 py-0.5 text-[11.5px] font-medium text-[var(--primary)]">
            <span className="h-[7px] w-[7px] shrink-0 rounded-full bg-[var(--primary)]" />
            {t("Auto → {{mode}}", { mode })}
          </span>
          <span>
            {t("This turn switched to {{mode}}. The conversation default is unchanged.", {
              mode,
            })}
          </span>
        </div>
        {route.reason ? (
          <p className="mt-1 text-[12.5px] text-[var(--muted-foreground)]">{t(route.reason)}</p>
        ) : null}
      </div>
      <button
        type="button"
        className="inline-flex h-[30px] shrink-0 items-center rounded-full border border-[var(--border)] bg-[var(--card)] px-3 text-[12px] font-medium text-[var(--foreground)] hover:bg-[var(--secondary)]"
        onClick={onReturnToChatOnly}
      >
        {t("Return to Chat-only")}
      </button>
    </div>
  );
}
