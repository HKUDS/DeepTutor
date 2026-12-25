"use client";

import { createContext, useContext, useMemo, type ReactNode } from "react";
import { Loader2, Sigma } from "lucide-react";
import { useTranslation } from "react-i18next";
import { MathVerifyProvider } from "@/components/common/MathVerifyBadge";
import type { MathVerifyRecord } from "@/lib/math-verify-types";
import type { MessageId } from "@/lib/message-branches";
import { Tooltip } from "@/shared/ui/Tooltip";
import { MathVerifySummaryPill } from "./MathVerifySummaryPill";
import { RoughActionButton } from "./RoughActionButton";
import { useMathVerify, type UseMathVerifyResult } from "./useMathVerify";

const MathVerifyStateContext = createContext<UseMathVerifyResult | null>(null);

/** Verification of one reply, shared by its formula badges and its action row. */
export function MathVerifyScope({
  sessionId,
  messageId,
  initialRecord,
  isStreaming,
  children,
}: {
  sessionId?: string | null;
  messageId: MessageId | undefined;
  initialRecord?: MathVerifyRecord | null;
  isStreaming: boolean;
  children: ReactNode;
}) {
  const state = useMathVerify(
    isStreaming ? null : sessionId,
    messageId,
    initialRecord,
  );
  const badges = useMemo(
    () =>
      !isStreaming && state.record
        ? {
            record: state.record,
            showUndecidable: state.showUndecidable,
            pollingPaused: state.pollingPaused,
          }
        : null,
    [isStreaming, state.record, state.showUndecidable, state.pollingPaused],
  );
  return (
    <MathVerifyStateContext.Provider value={state}>
      <MathVerifyProvider value={badges}>{children}</MathVerifyProvider>
    </MathVerifyStateContext.Provider>
  );
}

export function MathVerifyAction() {
  const { t } = useTranslation();
  const state = useContext(MathVerifyStateContext);
  if (!state || state.moduleUnavailable || state.pollingPaused) return null;
  const hasPrevious =
    state.record?.status === "done" || state.record?.status === "failed";

  if (state.isPolling || state.isTriggering) {
    const label = t("mathVerify.verifying");
    return (
      <Tooltip label={label} side="top">
        <button
          type="button"
          disabled
          aria-label={label}
          className="inline-flex items-center justify-center rounded-md p-1 text-[var(--muted-foreground)] opacity-60"
        >
          <Loader2 size={15} strokeWidth={1.5} className="animate-spin" />
        </button>
      </Tooltip>
    );
  }

  return (
    <RoughActionButton
      icon={Sigma}
      label={
        hasPrevious ? t("mathVerify.reverifyButton") : t("mathVerify.verifyButton")
      }
      onClick={() => void state.triggerVerify()}
    />
  );
}

export function MathVerifySummary() {
  const state = useContext(MathVerifyStateContext);
  return state ? <MathVerifySummaryPill state={state} /> : null;
}
