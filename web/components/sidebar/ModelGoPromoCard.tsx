"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { X } from "lucide-react";
import { useTranslation } from "react-i18next";
import ProviderIcon from "@/components/common/ProviderIcon";
import { browserStorage } from "@/shared/storage";

export const MODELGO_SIDEBAR_DISMISS_KEY =
  "deeptutor.modelgo_sidebar_promo_dismissed_v1";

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
      className="fixed bottom-4 right-4 z-40 w-[280px] max-w-[calc(100vw-2rem)] rounded-xl border border-[var(--border)] bg-[var(--background)] px-3 py-2 text-left shadow-lg transition-all duration-200 animate-in fade-in slide-in-from-bottom-2 max-sm:hidden"
    >
      <div className="flex items-center justify-between gap-2">
        <div className="flex min-w-0 items-center gap-1.5">
          <ProviderIcon provider="modelgo" size={15} />
          <span className="truncate text-[12px] font-semibold leading-4 text-[var(--foreground)]">
            {t("ModelGo is ready!")}
          </span>
          <span className="shrink-0 rounded-full border border-[var(--border)] bg-[var(--muted)] px-1.5 py-px text-[10px] font-medium leading-3 text-[var(--muted-foreground)]">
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

      <p className="mt-0.5 text-[11px] leading-4 text-[var(--muted-foreground)]">
        {t("One API key, every model.")}
      </p>

      <Link
        prefetch={false}
        href="/settings/quick-setup?add=1&vendor=modelgo"
        className="mt-2 inline-flex items-center rounded-md bg-[var(--primary)] px-2 py-1 text-[11px] font-medium text-[var(--primary-foreground)] transition-opacity hover:opacity-90"
      >
        {t("Configure in Settings")}
      </Link>
    </div>
  );
}
