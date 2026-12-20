"use client";

import { Suspense, useCallback } from "react";
import { useTranslation } from "react-i18next";
import { CodeRedemptionCard } from "@/components/auth/CodeRedemptionCard";
import {
  completeSessionHandoff,
  exchangeSessionHandoff,
} from "@/lib/session-handoff-api";

function HandoffPageContent() {
  const { t } = useTranslation();

  const handleRedeem = useCallback(async (code: string) => {
    const ticket = await exchangeSessionHandoff(code);
    await completeSessionHandoff(ticket);
  }, []);

  return (
    <CodeRedemptionCard
      title={t("Public device sign-in")}
      inputId="handoff-code"
      inputLabel={t("Pairing code")}
      submitLabel={t("Continue")}
      workingLabel={t("Completing sign-in…")}
      onRedeem={handleRedeem}
    />
  );
}

export default function HandoffPage() {
  return (
    <Suspense fallback={null}>
      <HandoffPageContent />
    </Suspense>
  );
}
