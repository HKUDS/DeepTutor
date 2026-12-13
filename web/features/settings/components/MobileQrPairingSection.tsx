"use client";

import React, { useCallback, useEffect, useState } from "react";
import { Loader2, QrCode, RefreshCw, ShieldOff } from "lucide-react";
import { useTranslation } from "react-i18next";

import {
  SettingRow,
  SettingSection,
  inputClass,
} from "@/components/settings/shared";
import { Toggle } from "@/components/settings/Toggle";
import { apiFetch, apiUrl } from "@/lib/api";

export interface PairedMobileDevice {
  device_id: string;
  device_name: string;
  device_pubkey_jkt: string;
  endpoint: string;
  paired_at: number;
  revoked_at?: number | null;
}

export interface QrPairingPayload {
  v: number;
  endpoint: string;
  pair_code: string;
  server_fp: string;
  expires_at: number;
}

export interface MobileQrPairingSectionProps {
  defaultEndpoint?: string;
}

export function MobileQrPairingSection({
  defaultEndpoint = "",
}: MobileQrPairingSectionProps) {
  const { t } = useTranslation();
  const [endpoint, setEndpoint] = useState(defaultEndpoint);
  const [allowPrivateOverlay, setAllowPrivateOverlay] = useState(true);
  const [deviceLabel, setDeviceLabel] = useState("Mobile Companion");
  const [qrPayload, setQrPayload] = useState<QrPairingPayload | null>(null);
  const [qrSvg, setQrSvg] = useState("");
  const [devices, setDevices] = useState<PairedMobileDevice[]>([]);
  const [busy, setBusy] = useState(false);
  const [revokingId, setRevokingId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [reloadNonce, setReloadNonce] = useState(0);

  useEffect(() => {
    let cancelled = false;
    async function loadDevices() {
      try {
        const res = await apiFetch(apiUrl("/api/auth/qr-pairing/devices"));
        if (!res.ok || cancelled) return;
        const data = (await res.json()) as { devices?: PairedMobileDevice[] };
        if (!cancelled && Array.isArray(data.devices)) {
          setDevices(data.devices);
        }
      } catch {
        // Keep current list on transient network error
      }
    }
    void loadDevices();
    return () => {
      cancelled = true;
    };
  }, [reloadNonce]);

  const handleGenerate = useCallback(async () => {
    const target = endpoint.trim();
    if (!target) {
      setError(t("Enter a reachable gateway URL before generating a pairing code."));
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const res = await apiFetch(apiUrl("/api/auth/qr-pairing"), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          endpoint: target,
          allow_private_overlay: allowPrivateOverlay,
          device_label: deviceLabel.trim() || "Mobile Companion",
        }),
      });
      const data = (await res.json().catch(() => ({}))) as {
        qr_payload?: QrPairingPayload;
        qr_svg?: string;
        detail?: string;
      };
      if (!res.ok || !data.qr_payload) {
        setError(data.detail || t("Failed to generate mobile pairing code."));
        return;
      }
      setQrPayload(data.qr_payload);
      setQrSvg(typeof data.qr_svg === "string" ? data.qr_svg : "");
      setReloadNonce((n) => n + 1);
    } catch {
      setError(t("Failed to generate mobile pairing code."));
    } finally {
      setBusy(false);
    }
  }, [allowPrivateOverlay, deviceLabel, endpoint, t]);

  const handleRevoke = useCallback(
    async (deviceId: string) => {
      setRevokingId(deviceId);
      setError(null);
      try {
        const res = await apiFetch(
          apiUrl(`/api/auth/qr-pairing/devices/${encodeURIComponent(deviceId)}/revoke`),
          { method: "POST" },
        );
        if (!res.ok) {
          setError(t("Failed to revoke paired device."));
          return;
        }
        setReloadNonce((n) => n + 1);
      } catch {
        setError(t("Failed to revoke paired device."));
      } finally {
        setRevokingId(null);
      }
    },
    [t],
  );

  return (
    <SettingSection
      title={t("Mobile QR pairing")}
      description={t(
        "Generate a 60-second burn-after-use QR code to bind a mobile client over HTTPS, Tailscale, or a private overlay network.",
      )}
    >
      <div className="space-y-4 py-4">
        <div className="grid gap-3 sm:grid-cols-2">
          <div>
            <label
              className="mb-1.5 block text-[13px] font-medium"
              htmlFor="qr-pairing-endpoint"
            >
              {t("Gateway URL for mobile")}
            </label>
            <input
              id="qr-pairing-endpoint"
              type="text"
              className={inputClass}
              value={endpoint}
              placeholder={t("https://my-mac.tailnet.ts.net")}
              onChange={(event) => setEndpoint(event.target.value)}
            />
          </div>
          <div>
            <label
              className="mb-1.5 block text-[13px] font-medium"
              htmlFor="qr-pairing-device-label"
            >
              {t("Device label")}
            </label>
            <input
              id="qr-pairing-device-label"
              type="text"
              className={inputClass}
              value={deviceLabel}
              placeholder={t("iPad or phone name")}
              onChange={(event) => setDeviceLabel(event.target.value)}
            />
          </div>
        </div>

        <SettingRow
          title={t("Allow Tailscale and private LAN overlay")}
          description={t(
            "Permit CGNAT (100.64.0.0/10), *.ts.net, and RFC1918 endpoints for self-hosted personal gateways.",
          )}
          control={
            <Toggle
              checked={allowPrivateOverlay}
              onChange={setAllowPrivateOverlay}
            />
          }
        />

        <div className="flex flex-wrap items-center gap-3">
          <button
            type="button"
            disabled={busy}
            onClick={() => void handleGenerate()}
            className="inline-flex items-center gap-2 rounded-lg border border-[var(--border)] bg-[var(--card)] px-3.5 py-2 text-[12.5px] font-medium text-[var(--foreground)] transition-colors hover:border-[var(--ring)] disabled:opacity-50"
          >
            {busy ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden />
            ) : qrPayload ? (
              <RefreshCw className="h-3.5 w-3.5" aria-hidden />
            ) : (
              <QrCode className="h-3.5 w-3.5" aria-hidden />
            )}
            {qrPayload ? t("Regenerate 60s QR code") : t("Generate 60s QR code")}
          </button>
        </div>

        {error && (
          <p role="alert" className="text-[12px] text-red-600 dark:text-red-400">
            {error}
          </p>
        )}

        {qrPayload && (
          <div className="flex flex-col gap-3 rounded-xl border border-[var(--border)] bg-[var(--card)] p-4 sm:flex-row sm:items-center">
            {qrSvg ? (
              <div
                className="h-[144px] w-[144px] shrink-0 rounded-md bg-white p-1.5 [&_svg]:h-full [&_svg]:w-full"
                dangerouslySetInnerHTML={{ __html: qrSvg }}
                role="img"
                aria-label={t("Mobile pairing QR code")}
              />
            ) : null}
            <div className="min-w-0 space-y-1.5 text-[12px] text-[var(--muted-foreground)]">
              <p className="font-medium text-[var(--foreground)]">
                {t("Valid for 60 seconds and burned on first scan.")}
              </p>
              <p className="break-all font-mono text-[11px]">
                {JSON.stringify(qrPayload)}
              </p>
            </div>
          </div>
        )}

        <div className="space-y-2 pt-2">
          <h4 className="text-[12.5px] font-semibold text-[var(--foreground)]">
            {t("Paired mobile devices")}
          </h4>
          {devices.length === 0 ? (
            <p className="text-[12px] text-[var(--muted-foreground)]">
              {t("No paired mobile devices yet.")}
            </p>
          ) : (
            <ul className="space-y-2">
              {devices.map((device) => (
                <li
                  key={device.device_id}
                  className="flex items-center justify-between gap-3 rounded-lg border border-[var(--border)] px-3 py-2 text-[12px]"
                >
                  <div className="min-w-0">
                    <p className="truncate font-medium text-[var(--foreground)]">
                      {device.device_name || device.device_id}
                    </p>
                    <p className="truncate font-mono text-[11px] text-[var(--muted-foreground)]">
                      {device.endpoint}
                    </p>
                  </div>
                  <button
                    type="button"
                    disabled={revokingId === device.device_id}
                    onClick={() => void handleRevoke(device.device_id)}
                    className="inline-flex shrink-0 items-center gap-1 rounded-md border border-red-300 px-2.5 py-1 text-[11px] font-medium text-red-700 hover:bg-red-50 disabled:opacity-50 dark:border-red-800 dark:text-red-300 dark:hover:bg-red-950"
                  >
                    <ShieldOff className="h-3 w-3" aria-hidden />
                    {t("Revoke")}
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>
    </SettingSection>
  );
}
