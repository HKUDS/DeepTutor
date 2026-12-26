"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { ArrowUpRight, X } from "lucide-react";
import { useTranslation } from "react-i18next";
import ProviderIcon from "@/components/common/ProviderIcon";
import { browserStorage } from "@/shared/storage";

export const MODELGO_SIDEBAR_DISMISS_KEY =
  "deeptutor.modelgo_sidebar_promo_dismissed_v1";

export const MODELGO_SIDEBAR_URL =
  "https://modelgo.ai/?utm_source=deeptutor&utm_medium=sponsorship&utm_content=app&campaign_id=deeptutor&ad_group_id=app03";

function shouldShowPromo(): boolean {
  // The card is hidden on phones; do not spend its one showing there.
  if (window.matchMedia?.("(max-width: 639px)").matches) return false;
  return browserStorage.readRaw("local", MODELGO_SIDEBAR_DISMISS_KEY) !== "1";
}

function markShown(): void {
  browserStorage.writeRaw("local", MODELGO_SIDEBAR_DISMISS_KEY, "1");
}

/** Shown once per browser: appearing uses it up, whether or not it is closed. */
export function ModelGoPromoCard() {
  const { t } = useTranslation();
  const [visible, setVisible] = useState(false);

  useEffect(() => {
    const frame = requestAnimationFrame(() => {
      if (!shouldShowPromo()) return;
      markShown();
      setVisible(true);
    });
    return () => cancelAnimationFrame(frame);
  }, []);

  if (!visible) return null;

  const handleDismiss = () => setVisible(false);

  return (
    <div
      role="region"
      aria-label={t("ModelGo is ready!")}
      className="fixed bottom-4 right-4 z-40 w-[360px] max-w-[calc(100vw-2rem)] rounded-xl border border-[var(--border)] bg-[var(--background)] px-3.5 py-2.5 text-left shadow-lg transition-all duration-200 animate-in fade-in slide-in-from-bottom-2 max-sm:hidden"
    >
      <div className="flex items-center justify-between gap-2">
        <div className="flex min-w-0 items-center gap-2">
          <ProviderIcon provider="modelgo" size={17} />
          <span className="truncate text-[13px] font-semibold leading-5 text-[var(--foreground)]">
            {t("ModelGo is ready!")}
          </span>
          <span className="shrink-0 rounded-full border border-[var(--border)] bg-[var(--muted)] px-1.5 py-0.5 text-[10px] font-medium leading-3 text-[var(--muted-foreground)]">
            {t("Sponsor")}
          </span>
        </div>
        <button
          type="button"
          onClick={handleDismiss}
          aria-label={t("Dismiss")}
          className="-mr-1 inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-md text-[var(--muted-foreground)] transition-colors hover:bg-[var(--accent)] hover:text-[var(--foreground)]"
        >
          <X size={13} strokeWidth={1.8} />
        </button>
      </div>

      <p className="mt-1 text-[12px] leading-4 text-[var(--muted-foreground)]">
        {t("One API key, every model.")}
      </p>

      <div className="mt-2.5 flex items-center justify-between gap-3">
        <div className="flex items-center gap-3 text-[12px] text-[var(--muted-foreground)]">
          <Link
            prefetch={false}
            href="/settings/connections"
            className="transition-colors hover:text-[var(--foreground)] hover:underline underline-offset-2"
          >
            {t("Configure in Settings")}
          </Link>
          <button
            type="button"
            onClick={handleDismiss}
            className="transition-colors hover:text-[var(--foreground)]"
          >
            {t("Not now")}
          </button>
        </div>
        <a
          href={MODELGO_SIDEBAR_URL}
          target="_blank"
          rel="noreferrer"
          className="inline-flex shrink-0 items-center gap-1 rounded-lg bg-[var(--primary)] px-3 py-1.5 text-[12px] font-medium text-[var(--primary-foreground)] transition-opacity hover:opacity-90"
        >
          <span>{t("Get ModelGo Key")}</span>
          <ArrowUpRight size={13} strokeWidth={2} />
        </a>
      </div>
    </div>
  );
}
