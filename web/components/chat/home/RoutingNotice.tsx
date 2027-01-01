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
  const reason = route.reason ? t(route.reason) : "";
  const defaultNote = t(
    "This turn switched to {{mode}}. The conversation default is unchanged.",
    { mode },
  );
  const tooltip = reason ? `${defaultNote} ${reason}` : defaultNote;
  return (
    <div
      role="status"
      title={tooltip}
      className="mx-auto mb-1.5 flex min-h-[28px] w-full max-w-[960px] items-center justify-between gap-2.5 rounded-lg border border-[color-mix(in_srgb,var(--border)_55%,transparent)] bg-[color-mix(in_srgb,var(--muted)_32%,transparent)] px-2.5 py-[3px] text-[11.5px] leading-[1.4] text-[var(--muted-foreground)]"
    >
      <div className="flex min-w-0 flex-1 items-center gap-1.5">
        <span className="inline-flex shrink-0 items-center gap-[5px] whitespace-nowrap font-medium text-[var(--foreground)]">
          <span
            className="h-[6px] w-[6px] shrink-0 rounded-full"
            style={{
              backgroundColor:
                "color-mix(in srgb, var(--primary) 65%, var(--muted-foreground))",
            }}
          />
          {t("Auto → {{mode}}", { mode })}
        </span>
        {reason ? (
          <>
            <span aria-hidden className="shrink-0 opacity-45">
              ·
            </span>
            <span className="min-w-0 truncate text-[var(--muted-foreground)]">
              {reason}
            </span>
          </>
        ) : null}
      </div>
      <button
        type="button"
        className="shrink-0 whitespace-nowrap rounded-md px-1.5 py-[2px] text-[11.5px] font-medium text-[var(--muted-foreground)] transition-colors hover:bg-[color-mix(in_srgb,var(--foreground)_6%,transparent)] hover:text-[var(--foreground)]"
        onClick={onReturnToChatOnly}
      >
        {t("Return to Chat-only")}
      </button>
    </div>
  );
}
