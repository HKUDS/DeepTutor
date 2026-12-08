"use client";

import { useCallback, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import {
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  History,
  Loader2,
  Send,
  Star,
  Unlink,
  X,
} from "lucide-react";
import ChannelIcon from "@/components/partners/ChannelIcon";
import WeixinQrLogin from "@/components/partners/WeixinQrLogin";
import ChannelOnboardingPanel from "@/components/partners/ChannelOnboardingPanel";
import {
  deliveryErrorMessage,
  dismissCompanionFailures,
  getCompanionChannels,
  getPartner,
  sendCompanionTestDelivery,
  unbindCompanionChannel,
  updateCompanionPrimaryChannel,
  updatePartner,
  type CompanionChannelsSummary,
  type CompanionImChannel,
  type ProactiveDeliveryResult,
} from "@/lib/partners-api";

export { deliveryErrorMessage };

export default function CompanionChannelsPanel({
  partnerId,
  onToast,
}: {
  partnerId: string;
  onToast: (message: string) => void;
}) {
  const { t } = useTranslation();
  const [summary, setSummary] = useState<CompanionChannelsSummary | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [capInput, setCapInput] = useState("5");
  const [savingCap, setSavingCap] = useState(false);
  const [switchingPrimary, setSwitchingPrimary] = useState<string | null>(null);
  const [confirmUnbind, setConfirmUnbind] = useState<CompanionImChannel | null>(
    null,
  );
  const [unbinding, setUnbinding] = useState<CompanionImChannel | null>(null);
  const [testing, setTesting] = useState(false);
  const [lastTestResult, setLastTestResult] =
    useState<ProactiveDeliveryResult | null>(null);
  const [dismissingFailures, setDismissingFailures] = useState(false);
  const [showLogs, setShowLogs] = useState(false);

  // Manual Feishu fallback form
  const [showManualFeishu, setShowManualFeishu] = useState(false);
  const [feishuAppId, setFeishuAppId] = useState("");
  const [feishuAppSecret, setFeishuAppSecret] = useState("");
  const [feishuOpenId, setFeishuOpenId] = useState("");
  const [savingManualFeishu, setSavingManualFeishu] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await getCompanionChannels(partnerId);
      setSummary(data);
      setCapInput(String(data.disturbance_cap ?? 5));
    } catch (err) {
      setError(
        err instanceof Error ? err.message : "companion.channels.loadError",
      );
    } finally {
      setLoading(false);
    }
  }, [partnerId]);

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    if (!lastTestResult) return;
    const timer = setTimeout(() => setLastTestResult(null), 5_000);
    return () => clearTimeout(timer);
  }, [lastTestResult]);

  const handleDismissFailures = async () => {
    setDismissingFailures(true);
    try {
      await dismissCompanionFailures(partnerId);
      setSummary((prev) => (prev ? { ...prev, recent_failures: [] } : prev));
    } catch {
      // Keep quiet; user can retry.
    } finally {
      setDismissingFailures(false);
    }
  };

  const handleSetPrimary = async (channel: "" | CompanionImChannel) => {
    setSwitchingPrimary(channel || "web");
    try {
      const next = await updateCompanionPrimaryChannel(partnerId, {
        primary_channel: channel,
      });
      setSummary(next);
      onToast(t("companion.channels.primaryUpdated"));
    } catch (err) {
      onToast(
        err instanceof Error ? err.message : t("companion.channels.updateError"),
      );
    } finally {
      setSwitchingPrimary(null);
    }
  };

  const handleSaveCap = async () => {
    const parsed = Number.parseInt(capInput, 10);
    if (!Number.isFinite(parsed) || parsed < 1 || parsed > 50) {
      onToast(t("companion.channels.capRangeError"));
      return;
    }
    setSavingCap(true);
    try {
      const next = await updateCompanionPrimaryChannel(partnerId, {
        disturbance_cap: parsed,
      });
      setSummary(next);
      setCapInput(String(next.disturbance_cap));
      onToast(t("companion.channels.capSaved"));
    } catch (err) {
      onToast(
        err instanceof Error ? err.message : t("companion.channels.updateError"),
      );
    } finally {
      setSavingCap(false);
    }
  };

  const handleUnbind = async (channel: CompanionImChannel) => {
    setUnbinding(channel);
    try {
      const next = await unbindCompanionChannel(partnerId, channel);
      setSummary(next);
      setConfirmUnbind(null);
      onToast(t("companion.channels.unboundSuccess"));
    } catch (err) {
      onToast(
        err instanceof Error ? err.message : t("companion.channels.unbindError"),
      );
    } finally {
      setUnbinding(null);
    }
  };

  const handleManualFeishuSave = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!feishuAppId.trim() || !feishuAppSecret.trim()) {
      onToast(t("companion.channels.feishuCredentialsRequired"));
      return;
    }
    setSavingManualFeishu(true);
    try {
      const openId = feishuOpenId.trim();
      // PATCH replaces the whole channels map, so send every existing channel
      // (with raw secrets — the default GET masks them) alongside Feishu.
      const current = await getPartner(partnerId, { includeSecrets: true });
      const existing =
        current.channels && !Array.isArray(current.channels)
          ? current.channels
          : {};
      await updatePartner(partnerId, {
        channels: {
          ...existing,
          feishu: {
            enabled: true,
            app_id: feishuAppId.trim(),
            app_secret: feishuAppSecret.trim(),
            allow_from: openId ? [openId] : ["*"],
            ...(openId ? { recipient_id: openId } : {}),
          },
        },
      });
      setFeishuAppSecret("");
      setShowManualFeishu(false);
      onToast(t("companion.channels.feishuSaved"));
      await load();
    } catch (err) {
      onToast(
        err instanceof Error ? err.message : t("companion.channels.updateError"),
      );
    } finally {
      setSavingManualFeishu(false);
    }
  };

  const handleTestDelivery = async () => {
    setTesting(true);
    setLastTestResult(null);
    try {
      const result = await sendCompanionTestDelivery(partnerId);
      setLastTestResult(result);
      if (result.status === "delivered") {
        onToast(t("companion.channels.testDelivered"));
      } else if (result.status === "web_only") {
        onToast(t("companion.channels.testWebOnly"));
      } else {
        onToast(deliveryErrorMessage(result.error_code, t));
      }
      await load();
    } catch (err) {
      onToast(
        err instanceof Error ? err.message : t("companion.channels.testError"),
      );
    } finally {
      setTesting(false);
    }
  };

  if (loading && !summary) {
    return (
      <div className="flex items-center gap-2 py-8 text-[13px] text-[var(--muted-foreground)]">
        <Loader2 className="h-4 w-4 animate-spin" aria-hidden />
        {t("Loading...")}
      </div>
    );
  }

  if (!summary) {
    return (
      <div className="rounded-xl border border-red-500/30 bg-red-500/5 p-4 text-[13px] text-red-600 dark:text-red-400">
        {error === "companion.channels.loadError"
          ? t("companion.channels.loadError")
          : error || t("companion.channels.loadError")}
      </div>
    );
  }

  const weixin = summary.channels.weixin;
  const feishu = summary.channels.feishu;
  const weixinConnStatus =
    weixin.connection_status || (weixin.running ? "running" : "stopped");
  const weixinHasError =
    weixinConnStatus === "error" ||
    weixinConnStatus === "action_required" ||
    Boolean(weixin.error_message);
  const feishuConnStatus =
    feishu.connection_status || (feishu.running ? "running" : "stopped");
  const feishuHasError =
    feishuConnStatus === "error" ||
    feishuConnStatus === "action_required" ||
    Boolean(feishu.error_message);
  const feishuAppIdInputId = `feishu-app-id-${partnerId}`;
  const feishuAppSecretInputId = `feishu-app-secret-${partnerId}`;
  const feishuOpenIdInputId = `feishu-open-id-${partnerId}`;

  return (
    <div className="space-y-4">
      {error ? (
        <div
          role="alert"
          className="flex items-center justify-between gap-2 rounded-xl border border-red-500/30 bg-red-500/5 px-3.5 py-2.5 text-[12.5px] text-red-600 dark:text-red-400"
        >
          <span>
            {error === "companion.channels.loadError"
              ? t("companion.channels.loadError")
              : error}
          </span>
          <button
            type="button"
            onClick={() => void load()}
            className="shrink-0 rounded-md border border-red-500/30 px-2 py-0.5 text-[11.5px] hover:bg-red-500/10"
          >
            {t("Retry")}
          </button>
        </div>
      ) : null}

      {/* WeChat card */}
      <section
        data-testid="companion-channel-weixin"
        className="rounded-xl border border-[var(--border)] bg-[var(--card)] p-4"
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2.5">
            <ChannelIcon name="weixin" size={20} />
            <div>
              <div className="flex items-center gap-2">
                <span className="text-[13.5px] font-medium text-[var(--foreground)]">
                  {t("companion.channels.weixin")}
                </span>
                {summary.primary_channel === "weixin" ? (
                  <span className="inline-flex items-center gap-1 rounded-full bg-emerald-500/15 px-2 py-0.5 text-[10.5px] font-medium text-emerald-700 dark:text-emerald-300">
                    <Star className="h-3 w-3" aria-hidden />
                    {t("companion.channels.primaryBadge")}
                  </span>
                ) : null}
                {weixin.bound ? (
                  weixinHasError ? (
                    <span className="inline-flex items-center gap-1 rounded-full bg-red-500/15 px-2 py-0.5 text-[10.5px] font-medium text-red-700 dark:text-red-300">
                      <AlertTriangle className="h-3 w-3" aria-hidden />
                      {t("companion.channels.errorBadge")}
                    </span>
                  ) : weixinConnStatus === "connecting" ? (
                    <span className="inline-flex items-center gap-1 rounded-full bg-amber-500/15 px-2 py-0.5 text-[10.5px] text-amber-700 dark:text-amber-300">
                      <Loader2 className="h-3 w-3 animate-spin" aria-hidden />
                      {t("companion.channels.connectingBadge")}
                    </span>
                  ) : (
                    <span className="inline-flex items-center gap-1 rounded-full bg-[var(--muted)] px-2 py-0.5 text-[10.5px] text-[var(--muted-foreground)]">
                      <CheckCircle2 className="h-3 w-3 text-emerald-500" aria-hidden />
                      {t("companion.channels.boundBadge")}
                    </span>
                  )
                ) : null}
              </div>
              {weixin.recipient_masked ? (
                <div className="text-[11px] text-[var(--muted-foreground)]">
                  {t("companion.channels.recipientIdPrefix")}{" "}
                  {weixin.recipient_masked}
                </div>
              ) : null}
            </div>
          </div>

          <div className="flex items-center gap-2">
            {weixin.bound && summary.primary_channel !== "weixin" ? (
              <button
                type="button"
                onClick={() => void handleSetPrimary("weixin")}
                disabled={switchingPrimary === "weixin"}
                className="rounded-lg border border-[var(--border)] px-2.5 py-1 text-[11.5px] font-medium text-[var(--foreground)] hover:bg-[var(--muted)] disabled:opacity-50"
              >
                {t("companion.channels.setPrimary")}
              </button>
            ) : null}
            {weixin.bound ? (
              confirmUnbind === "weixin" ? (
                <div className="flex items-center gap-1.5">
                  <button
                    type="button"
                    onClick={() => void handleUnbind("weixin")}
                    disabled={unbinding === "weixin"}
                    className="rounded-lg bg-red-600 px-2.5 py-1 text-[11.5px] font-medium text-white hover:bg-red-700 disabled:opacity-50"
                  >
                    {t("companion.channels.confirmUnbind")}
                  </button>
                  <button
                    type="button"
                    onClick={() => setConfirmUnbind(null)}
                    className="rounded-lg border border-[var(--border)] px-2 py-1 text-[11.5px] text-[var(--muted-foreground)]"
                  >
                    {t("Cancel")}
                  </button>
                </div>
              ) : (
                <button
                  type="button"
                  onClick={() => setConfirmUnbind("weixin")}
                  className="inline-flex items-center gap-1 rounded-lg border border-[var(--border)] px-2.5 py-1 text-[11.5px] text-[var(--muted-foreground)] hover:border-red-500/40 hover:text-red-600"
                >
                  <Unlink className="h-3 w-3" aria-hidden />
                  {t("companion.channels.unbind")}
                </button>
              )
            ) : null}
          </div>
        </div>

        {weixinHasError ? (
          <div className="mt-3 rounded-lg border border-red-500/30 bg-red-500/10 px-3 py-2 text-[12px] text-red-700 dark:text-red-300">
            {weixin.error_message || t("companion.channels.connectionErrorHint")}
          </div>
        ) : weixin.session_expired ? (
          <div className="mt-3 rounded-lg border border-red-500/30 bg-red-500/10 px-3 py-2 text-[12px] text-red-700 dark:text-red-300">
            {t("companion.deliveryError.weixinSessionExpired")}
          </div>
        ) : weixin.bound && weixin.needs_activation_message ? (
          <div className="mt-3 rounded-lg border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-[12px] text-amber-800 dark:text-amber-200">
            {t("companion.channels.weixinActivationHint")}
          </div>
        ) : null}

        {!weixin.bound || weixin.session_expired ? (
          <div className="mt-3">
            <WeixinQrLogin partnerId={partnerId} onConfirmed={() => void load()} />
          </div>
        ) : null}
      </section>

      {/* Feishu card */}
      <section
        data-testid="companion-channel-feishu"
        className="rounded-xl border border-[var(--border)] bg-[var(--card)] p-4"
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2.5">
            <ChannelIcon name="feishu" size={20} />
            <div>
              <div className="flex items-center gap-2">
                <span className="text-[13.5px] font-medium text-[var(--foreground)]">
                  {t("companion.channels.feishu")}
                </span>
                {summary.primary_channel === "feishu" ? (
                  <span className="inline-flex items-center gap-1 rounded-full bg-emerald-500/15 px-2 py-0.5 text-[10.5px] font-medium text-emerald-700 dark:text-emerald-300">
                    <Star className="h-3 w-3" aria-hidden />
                    {t("companion.channels.primaryBadge")}
                  </span>
                ) : null}
                {feishu.bound ? (
                  feishuHasError ? (
                    <span className="inline-flex items-center gap-1 rounded-full bg-red-500/15 px-2 py-0.5 text-[10.5px] font-medium text-red-700 dark:text-red-300">
                      <AlertTriangle className="h-3 w-3" aria-hidden />
                      {t("companion.channels.errorBadge")}
                    </span>
                  ) : feishuConnStatus === "connecting" ? (
                    <span className="inline-flex items-center gap-1 rounded-full bg-amber-500/15 px-2 py-0.5 text-[10.5px] text-amber-700 dark:text-amber-300">
                      <Loader2 className="h-3 w-3 animate-spin" aria-hidden />
                      {t("companion.channels.connectingBadge")}
                    </span>
                  ) : (
                    <span className="inline-flex items-center gap-1 rounded-full bg-[var(--muted)] px-2 py-0.5 text-[10.5px] text-[var(--muted-foreground)]">
                      <CheckCircle2 className="h-3 w-3 text-emerald-500" aria-hidden />
                      {t("companion.channels.boundBadge")}
                    </span>
                  )
                ) : null}
              </div>
              {feishu.recipient_masked ? (
                <div className="text-[11px] text-[var(--muted-foreground)]">
                  {t("companion.channels.recipientIdPrefix")}{" "}
                  {feishu.recipient_masked}
                </div>
              ) : null}
            </div>
          </div>

          <div className="flex items-center gap-2">
            {feishu.bound && summary.primary_channel !== "feishu" ? (
              <button
                type="button"
                onClick={() => void handleSetPrimary("feishu")}
                disabled={switchingPrimary === "feishu"}
                className="rounded-lg border border-[var(--border)] px-2.5 py-1 text-[11.5px] font-medium text-[var(--foreground)] hover:bg-[var(--muted)] disabled:opacity-50"
              >
                {t("companion.channels.setPrimary")}
              </button>
            ) : null}
            {feishu.bound ? (
              confirmUnbind === "feishu" ? (
                <div className="flex items-center gap-1.5">
                  <button
                    type="button"
                    onClick={() => void handleUnbind("feishu")}
                    disabled={unbinding === "feishu"}
                    className="rounded-lg bg-red-600 px-2.5 py-1 text-[11.5px] font-medium text-white hover:bg-red-700 disabled:opacity-50"
                  >
                    {t("companion.channels.confirmUnbind")}
                  </button>
                  <button
                    type="button"
                    onClick={() => setConfirmUnbind(null)}
                    className="rounded-lg border border-[var(--border)] px-2 py-1 text-[11.5px] text-[var(--muted-foreground)]"
                  >
                    {t("Cancel")}
                  </button>
                </div>
              ) : (
                <button
                  type="button"
                  onClick={() => setConfirmUnbind("feishu")}
                  className="inline-flex items-center gap-1 rounded-lg border border-[var(--border)] px-2.5 py-1 text-[11.5px] text-[var(--muted-foreground)] hover:border-red-500/40 hover:text-red-600"
                >
                  <Unlink className="h-3 w-3" aria-hidden />
                  {t("companion.channels.unbind")}
                </button>
              )
            ) : null}
          </div>
        </div>

        {feishuHasError ? (
          <div className="mt-3 rounded-lg border border-red-500/30 bg-red-500/10 px-3 py-2 text-[12px] text-red-700 dark:text-red-300">
            {feishu.error_message || t("companion.channels.connectionErrorHint")}
          </div>
        ) : feishu.bound && feishu.needs_activation_message ? (
          <div className="mt-3 rounded-lg border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-[12px] text-amber-800 dark:text-amber-200">
            {t("companion.channels.feishuActivationHint")}
          </div>
        ) : null}

        {!feishu.bound ? (
          <>
            <div className="mt-3">
              <ChannelOnboardingPanel
                partnerId={partnerId}
                channel="feishu"
                onApplied={load}
                onToast={onToast}
              />
            </div>

            <div className="mt-3 border-t border-[var(--border)] pt-2.5">
              <button
                type="button"
                onClick={() => setShowManualFeishu((prev) => !prev)}
                className="inline-flex items-center gap-1 text-[11.5px] text-[var(--muted-foreground)] hover:text-[var(--foreground)]"
              >
                {showManualFeishu ? (
                  <ChevronUp className="h-3.5 w-3.5" aria-hidden />
                ) : (
                  <ChevronDown className="h-3.5 w-3.5" aria-hidden />
                )}
                {t("companion.channels.feishuManualToggle")}
              </button>

              {showManualFeishu ? (
                <form
                  onSubmit={(event) => void handleManualFeishuSave(event)}
                  className="mt-2.5 space-y-2.5 rounded-lg border border-[var(--border)] bg-[var(--background)] p-3"
                >
                  <div>
                    <label
                      htmlFor={feishuAppIdInputId}
                      className="block text-[11.5px] text-[var(--muted-foreground)]"
                    >
                      {t("companion.channels.feishuAppIdLabel")}
                    </label>
                    <input
                      id={feishuAppIdInputId}
                      type="text"
                      value={feishuAppId}
                      onChange={(event) => setFeishuAppId(event.target.value)}
                      placeholder={t("companion.channels.feishuAppIdPlaceholder")}
                      className="mt-1 w-full rounded-md border border-[var(--border)] bg-[var(--card)] px-2.5 py-1.5 text-[12px]"
                    />
                  </div>
                  <div>
                    <label
                      htmlFor={feishuAppSecretInputId}
                      className="block text-[11.5px] text-[var(--muted-foreground)]"
                    >
                      {t("companion.channels.feishuAppSecretLabel")}
                    </label>
                    <input
                      id={feishuAppSecretInputId}
                      type="password"
                      value={feishuAppSecret}
                      onChange={(event) => setFeishuAppSecret(event.target.value)}
                      className="mt-1 w-full rounded-md border border-[var(--border)] bg-[var(--card)] px-2.5 py-1.5 text-[12px]"
                    />
                  </div>
                  <div>
                    <label
                      htmlFor={feishuOpenIdInputId}
                      className="block text-[11.5px] text-[var(--muted-foreground)]"
                    >
                      {t("companion.channels.feishuOpenIdOptional")}
                    </label>
                    <input
                      id={feishuOpenIdInputId}
                      type="text"
                      value={feishuOpenId}
                      onChange={(event) => setFeishuOpenId(event.target.value)}
                      placeholder={t("companion.channels.feishuOpenIdPlaceholder")}
                      className="mt-1 w-full rounded-md border border-[var(--border)] bg-[var(--card)] px-2.5 py-1.5 text-[12px]"
                    />
                  </div>
                  <button
                    type="submit"
                    disabled={savingManualFeishu}
                    className="rounded-lg bg-[var(--primary)] px-3 py-1.5 text-[12px] font-medium text-[var(--primary-foreground)] disabled:opacity-50"
                  >
                    {savingManualFeishu ? t("Saving...") : t("Save")}
                  </button>
                </form>
              ) : null}
            </div>
          </>
        ) : null}
      </section>

      {/* Delivery policy & test delivery */}
      <div
        data-testid="companion-delivery-settings"
        className="rounded-xl border border-[var(--border)] bg-[var(--card)] p-4"
      >
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h3 className="text-[14px] font-semibold text-[var(--foreground)]">
              {t("companion.channels.title")}
            </h3>
            <p className="mt-1 text-[12px] text-[var(--muted-foreground)]">
              {t("companion.channels.subtitle")}
            </p>
          </div>
          <div className="flex items-center gap-2">
            {summary.primary_channel ? (
              <button
                type="button"
                onClick={() => void handleSetPrimary("")}
                disabled={switchingPrimary === "web"}
                className="rounded-lg border border-[var(--border)] bg-[var(--background)] px-2.5 py-1.5 text-[12px] text-[var(--muted-foreground)] transition-colors hover:bg-[var(--muted)] hover:text-[var(--foreground)] disabled:opacity-50"
              >
                {t("companion.channels.useWebOnly")}
              </button>
            ) : null}
            <button
              type="button"
              onClick={() => void handleTestDelivery()}
              disabled={testing}
              className="inline-flex items-center gap-1.5 rounded-lg border border-[var(--border)] bg-[var(--background)] px-3 py-1.5 text-[12px] font-medium text-[var(--foreground)] transition-colors hover:bg-[var(--muted)] disabled:opacity-50"
            >
              {testing ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden />
              ) : (
                <Send className="h-3.5 w-3.5" aria-hidden />
              )}
              {t("companion.channels.testButton")}
            </button>
          </div>
        </div>

        {lastTestResult ? (
          <div
            className={`mt-3 flex items-center justify-between gap-2 rounded-lg border px-3 py-2 text-[12px] ${
              lastTestResult.status === "delivered" ||
              lastTestResult.status === "web_only"
                ? "border-emerald-500/30 bg-emerald-500/5 text-emerald-700 dark:text-emerald-300"
                : "border-amber-500/30 bg-amber-500/5 text-amber-700 dark:text-amber-300"
            }`}
          >
            <span>
              {lastTestResult.status === "delivered"
                ? t("companion.channels.testDelivered")
                : lastTestResult.status === "web_only"
                  ? t("companion.channels.testWebOnly")
                  : deliveryErrorMessage(lastTestResult.error_code, t)}
            </span>
            <button
              type="button"
              onClick={() => setLastTestResult(null)}
              aria-label={t("companion.channels.dismissAlert")}
              className="shrink-0 rounded p-0.5 opacity-70 transition-opacity hover:opacity-100"
            >
              <X className="h-3.5 w-3.5" aria-hidden />
            </button>
          </div>
        ) : null}

        <div className="mt-4 flex flex-wrap items-center justify-between gap-3 border-t border-[var(--border)] pt-3">
          <div>
            <div className="text-[12.5px] font-medium text-[var(--foreground)]">
              {t("companion.channels.dailyCapLabel")}
            </div>
            <div className="text-[11.5px] text-[var(--muted-foreground)]">
              {t("companion.channels.dailyCapHint")}
            </div>
          </div>
          <div className="flex items-center gap-2">
            <input
              type="number"
              min={1}
              max={50}
              aria-label={t("companion.channels.dailyCapLabel")}
              value={capInput}
              onChange={(event) => setCapInput(event.target.value)}
              className="w-20 rounded-lg border border-[var(--border)] bg-[var(--background)] px-2.5 py-1 text-[12.5px] text-[var(--foreground)]"
            />
            <button
              type="button"
              onClick={() => void handleSaveCap()}
              disabled={savingCap}
              className="rounded-lg bg-[var(--primary)] px-3 py-1 text-[12px] font-medium text-[var(--primary-foreground)] transition-opacity hover:opacity-90 disabled:opacity-50"
            >
              {savingCap ? t("Saving...") : t("Save")}
            </button>
          </div>
        </div>
      </div>

      {/* Active unrecovered delivery failures (dismissible, max 1 latest per channel) */}
      {summary.recent_failures.length > 0 ? (
        <div
          role="alert"
          data-testid="companion-recent-failures"
          className="rounded-xl border border-amber-500/40 bg-amber-500/10 p-3.5 text-[12px] text-amber-800 dark:text-amber-200"
        >
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-2 font-medium">
              <AlertTriangle className="h-4 w-4 shrink-0" aria-hidden />
              {t("companion.channels.recentFailureTitle")}
            </div>
            <button
              type="button"
              onClick={() => void handleDismissFailures()}
              disabled={dismissingFailures}
              aria-label={t("companion.channels.dismissAlert")}
              className="inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-[11px] opacity-75 transition-opacity hover:bg-amber-500/15 hover:opacity-100 disabled:opacity-40"
            >
              <X className="h-3.5 w-3.5" aria-hidden />
              {t("companion.channels.dismissAlert")}
            </button>
          </div>
          <ul className="mt-2 space-y-1">
            {summary.recent_failures.map((item, idx) => (
              <li key={item.message_id || idx} className="flex flex-wrap gap-1.5">
                <span className="font-medium">
                  {item.target_channel === "weixin"
                    ? t("companion.channels.weixin")
                    : item.target_channel === "feishu"
                      ? t("companion.channels.feishu")
                      : item.target_channel}
                </span>
                <span>—</span>
                <span>{deliveryErrorMessage(item.error_code, t)}</span>
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      {/* Collapsible recent delivery history drawer */}
      {(summary.recent_logs?.length ?? 0) > 0 ? (
        <div
          data-testid="companion-delivery-history"
          className="rounded-xl border border-[var(--border)] bg-[var(--card)]/60 px-4 py-2.5"
        >
          <button
            type="button"
            onClick={() => setShowLogs((prev) => !prev)}
            className="flex w-full items-center justify-between gap-2 text-[12px] text-[var(--muted-foreground)] transition-colors hover:text-[var(--foreground)]"
          >
            <span className="inline-flex items-center gap-1.5">
              <History className="h-3.5 w-3.5" aria-hidden />
              {t("companion.channels.deliveryHistoryToggle")} (
              {summary.recent_logs?.length ?? 0})
            </span>
            {showLogs ? (
              <ChevronUp className="h-3.5 w-3.5" aria-hidden />
            ) : (
              <ChevronDown className="h-3.5 w-3.5" aria-hidden />
            )}
          </button>

          {showLogs ? (
            <ul className="mt-2.5 divide-y divide-[var(--border)] border-t border-[var(--border)] pt-2 text-[11.5px]">
              {(summary.recent_logs ?? []).map((item, idx) => {
                const isFailed = item.status === "failed";
                const isDelivered = item.status === "delivered";
                const channelLabel =
                  item.target_channel === "weixin"
                    ? t("companion.channels.weixin")
                    : item.target_channel === "feishu"
                      ? t("companion.channels.feishu")
                      : t("companion.channels.webChannel");
                const timeLabel = item.attempted_at
                  ? new Date(item.attempted_at).toLocaleString()
                  : "";
                return (
                  <li
                    key={item.message_id || idx}
                    className="flex flex-wrap items-center justify-between gap-2 py-1.5"
                  >
                    <div className="flex min-w-0 items-center gap-2">
                      <span
                        className={`h-2 w-2 shrink-0 rounded-full ${
                          isDelivered
                            ? "bg-emerald-500"
                            : isFailed
                              ? "bg-amber-500"
                              : "bg-[var(--muted-foreground)]/50"
                        }`}
                      />
                      <span className="font-medium text-[var(--foreground)]">
                        {channelLabel}
                      </span>
                      <span className="text-[var(--muted-foreground)]">
                        {isDelivered
                          ? t("companion.channels.statusDelivered")
                          : isFailed
                            ? deliveryErrorMessage(item.error_code, t)
                            : t("companion.channels.statusWebOnly")}
                      </span>
                    </div>
                    {timeLabel ? (
                      <span className="shrink-0 text-[10.5px] text-[var(--muted-foreground)]">
                        {timeLabel}
                      </span>
                    ) : null}
                  </li>
                );
              })}
            </ul>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}
