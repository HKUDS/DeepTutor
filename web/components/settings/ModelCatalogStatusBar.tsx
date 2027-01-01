"use client";

import { useCallback, useEffect, useState } from "react";
import { AlertCircle, CheckCircle2, Database, RefreshCw } from "lucide-react";
import { useTranslation } from "react-i18next";

import { useSettings } from "@/features/settings/store/SettingsStore";
import { apiFetch, apiUrl } from "@/lib/api";
import { registryButton } from "./RegistryControls";
import { subPanelClass } from "./shared";

export type ModelCatalogStatus = {
  source: "bundled" | "remote";
  url: string;
  snapshot_date: string;
  fetched_at?: string | null;
  provider_count: number;
  model_count: number;
  last_error?: string | null;
};

export function ModelCatalogStatusBar() {
  const { t, i18n } = useTranslation();
  const { catalogEditable, hasUnsavedChanges, reloadSettings } = useSettings();
  const [status, setStatus] = useState<ModelCatalogStatus | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [justRefreshed, setJustRefreshed] = useState(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  const locale = i18n?.resolvedLanguage ?? i18n?.language ?? "en";

  useEffect(() => {
    if (!catalogEditable) return;
    let cancelled = false;
    (async () => {
      try {
        const res = await apiFetch(apiUrl("/api/settings/model-catalog/status"));
        if (!res.ok || cancelled) return;
        const data = (await res.json()) as ModelCatalogStatus;
        if (!cancelled) setStatus(data);
      } catch {
        // Non-blocking footer metadata; keep UI quiet on initial status load failure.
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [catalogEditable]);

  const handleRefresh = useCallback(async () => {
    if (refreshing) return;
    setRefreshing(true);
    setJustRefreshed(false);
    setErrorMessage(null);
    try {
      const res = await apiFetch(apiUrl("/api/settings/model-catalog/refresh"), {
        method: "POST",
      });
      if (!res.ok) {
        let detail = "";
        try {
          const payload = (await res.json()) as { detail?: string };
          detail = typeof payload?.detail === "string" ? payload.detail : "";
        } catch {
          detail = "";
        }
        setErrorMessage(detail || t("settings.modelCatalog.refreshFailed"));
        return;
      }
      const updated = (await res.json()) as ModelCatalogStatus;
      setStatus(updated);
      setJustRefreshed(true);
      if (!hasUnsavedChanges) {
        await reloadSettings();
      }
    } catch {
      setErrorMessage(t("settings.modelCatalog.refreshFailed"));
    } finally {
      setRefreshing(false);
    }
  }, [hasUnsavedChanges, refreshing, reloadSettings, t]);

  if (!catalogEditable) return null;

  const formattedProviders = status
    ? status.provider_count.toLocaleString(locale)
    : "0";
  const formattedModels = status
    ? status.model_count.toLocaleString(locale)
    : "0";
  const rawSourceText = status
    ? status.source === "remote"
      ? t("settings.modelCatalog.remoteSource", {
          date: status.snapshot_date || "",
        })
      : t("settings.modelCatalog.bundledSource", {
          date: status.snapshot_date || "",
        })
    : null;
  const sourceText =
    rawSourceText && !status?.snapshot_date
      ? rawSourceText.replace(/\s*[（(]\s*[)）]/g, "").trim()
      : rawSourceText;

  return (
    <section
      aria-label={t("settings.modelCatalog.title")}
      data-testid="model-catalog-status-bar"
      className={`mt-6 flex flex-wrap items-center justify-between gap-3 px-4 py-3 ${subPanelClass}`}
    >
      <div className="min-w-0 flex-1 space-y-1">
        <div className="flex flex-wrap items-center gap-2 text-[13px]">
          <Database className="h-3.5 w-3.5 shrink-0 text-[var(--muted-foreground)]" />
          <span className="font-medium text-[var(--foreground)]">
            {t("settings.modelCatalog.title")}
          </span>
          <span className="rounded bg-[color-mix(in_srgb,var(--foreground)_7%,transparent)] px-1.5 py-0.5 font-mono text-[11px] text-[var(--muted-foreground)]">
            models.dev
          </span>
          {sourceText && (
            <span className="inline-flex items-center gap-1.5 text-[12px] text-[var(--muted-foreground)]">
              <span
                aria-hidden
                className={`h-1.5 w-1.5 rounded-full ${
                  status?.source === "remote"
                    ? "bg-emerald-500"
                    : "bg-[color-mix(in_srgb,var(--muted-foreground)_65%,transparent)]"
                }`}
              />
              {sourceText}
            </span>
          )}
        </div>
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[12px] text-[var(--muted-foreground)]">
          <span>
            {status
              ? t("settings.modelCatalog.counts", {
                  providers: formattedProviders,
                  models: formattedModels,
                })
              : t("settings.modelCatalog.description")}
          </span>
          {justRefreshed && !errorMessage && (
            <span className="inline-flex items-center gap-1 text-emerald-600 dark:text-emerald-400">
              <CheckCircle2 className="h-3.5 w-3.5 shrink-0" />
              {t("settings.modelCatalog.refreshed")}
            </span>
          )}
          {errorMessage && (
            <span
              role="alert"
              className="inline-flex items-center gap-1 text-red-600 dark:text-red-400"
            >
              <AlertCircle className="h-3.5 w-3.5 shrink-0" />
              {errorMessage}
            </span>
          )}
        </div>
      </div>
      <button
        type="button"
        onClick={handleRefresh}
        disabled={refreshing}
        data-testid="refresh-model-catalog-button"
        className={`${registryButton} inline-flex shrink-0 items-center gap-1.5`}
      >
        <RefreshCw
          className={`h-3.5 w-3.5 shrink-0 ${refreshing ? "animate-spin" : ""}`}
        />
        <span>
          {refreshing
            ? t("settings.modelCatalog.refreshing")
            : t("settings.modelCatalog.refresh")}
        </span>
      </button>
    </section>
  );
}
