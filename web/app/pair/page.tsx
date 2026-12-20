"use client";

import { Suspense, useCallback, useSyncExternalStore } from "react";
import { AlertTriangle, ShieldCheck } from "lucide-react";
import { useTranslation } from "react-i18next";
import { CodeRedemptionCard } from "@/components/auth/CodeRedemptionCard";
import {
  generateBrowserPairingKey,
  redeemQrPairing,
} from "@/lib/session-handoff-api";

const subscribeNoop = () => () => {};

function detectMobileLabel(): string {
  if (typeof navigator === "undefined") return "Mobile Browser";
  const ua = navigator.userAgent;
  if (/iPad/i.test(ua)) return "iPad Browser";
  if (/iPhone/i.test(ua)) return "iPhone Browser";
  if (/Android/i.test(ua)) return "Android Browser";
  return "Mobile Browser";
}

function PairPageContent() {
  const { t } = useTranslation();
  const isClient = useSyncExternalStore(
    subscribeNoop,
    () => true,
    () => false,
  );
  const cryptoSubtleReady =
    isClient && Boolean(window.isSecureContext && globalThis.crypto?.subtle);

  const handleRedeem = useCallback(async (code: string) => {
    const { devicePubkey } = await generateBrowserPairingKey();
    await redeemQrPairing(code, devicePubkey, detectMobileLabel());
  }, []);

  const banner = isClient ? (
    cryptoSubtleReady ? (
      <div className="flex items-start gap-2 rounded-lg border border-emerald-500/30 bg-emerald-500/10 px-3 py-2 text-xs leading-relaxed text-emerald-700 dark:text-emerald-300">
        <ShieldCheck className="mt-0.5 h-4 w-4 shrink-0" aria-hidden />
        <span>
          {t(
            "HTTPS Secure Context active: WebCrypto device binding and microphone voice access are available.",
          )}
        </span>
      </div>
    ) : (
      <div
        role="status"
        className="flex items-start gap-2 rounded-lg border border-amber-500/40 bg-amber-500/10 px-3 py-2.5 text-xs leading-relaxed text-amber-800 dark:text-amber-200"
      >
        <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden />
        <div className="space-y-1">
          <p className="font-medium">
            {t("Plain HTTP LAN origin: voice & WebCrypto limited")}
          </p>
          <p>
            {t(
              "Mobile browsers disable crypto.subtle and microphone getUserMedia on plain HTTP. For live voice and hardware-bound pairing, open via Tailscale HTTPS (*.ts.net) or a TLS tunnel.",
            )}
          </p>
        </div>
      </div>
    )
  ) : null;

  return (
    <CodeRedemptionCard
      title={t("Mobile QR pairing")}
      inputId="qr-pair-code"
      inputLabel={t("Pairing code")}
      submitLabel={
        isClient && !cryptoSubtleReady
          ? t("Pair over HTTP LAN (no voice mic)")
          : t("Continue")
      }
      workingLabel={t("Completing sign-in…")}
      autoRedeem={cryptoSubtleReady}
      banner={banner}
      onRedeem={handleRedeem}
    />
  );
}

export default function PairPage() {
  return (
    <Suspense fallback={null}>
      <PairPageContent />
    </Suspense>
  );
}
