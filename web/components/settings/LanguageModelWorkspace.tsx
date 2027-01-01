"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import {
  CheckCircle2,
  Loader2,
  Pencil,
  Plug,
  Plus,
  Server,
  Trash2,
  XCircle,
} from "lucide-react";
import { useTranslation } from "react-i18next";

import ProviderIcon from "@/components/common/ProviderIcon";
import { useSettings } from "@/features/settings/store/SettingsStore";
import { formatConfiguredProviderName } from "@/lib/provider-branding";
import { sourceBaseUrl } from "@/lib/provider-catalog";
import {
  buildDiagnosticLlmCatalog,
  runProviderConnectionTest,
} from "@/lib/provider-connection-test";
import {
  flattenModels,
  isProviderSourceEnabled,
  modelProvider,
  providerModels,
  providerProbeInput,
  providerRegistry,
  SERVICE_TITLES,
  type ProviderSource,
  type RegistryModelRow,
} from "@/lib/provider-registry";
import Tooltip from "@/shared/ui/Tooltip";
import { ProviderSetupModal } from "./ProviderSetupModal";
import { registryButton } from "./RegistryControls";
import { SettingsMenuSelect, type MenuSelectOption } from "./SettingsMenuSelect";
import { Toggle } from "./Toggle";
import { VendorAccountsSection } from "./VendorAccountsSection";

const OAUTH_PROVIDERS = new Set(["openai_codex", "github_copilot", "codebuddy"]);

type ModalState =
  | { open: false }
  | {
      open: true;
      source: ProviderSource | null;
      initialVendor?: string | null;
      initialFocusModelId?: string | null;
    };

/**
 * Language Models workspace organized around three tonal-tile sections:
 *   1. Defaults — active chat model tile with a quiet "Change ⌄" menu trigger
 *   2. AI Services — provider-grouped tiles with inline connection testing and enable switches
 *   3. Vendor Accounts — subscription / OAuth account connections
 */
export function LanguageModelWorkspace() {
  const { t, i18n } = useTranslation();
  const uiLanguage = i18n?.resolvedLanguage ?? i18n?.language ?? "en";
  const {
    catalog,
    providers,
    catalogEditable,
    settingsLoading,
    applying,
    saveRegistry,
    focusModel,
    clearFocusModel,
  } = useSettings();

  const [modal, setModal] = useState<ModalState>({ open: false });
  const [removingId, setRemovingId] = useState<string | null>(null);
  const [testingId, setTestingId] = useState<string | null>(null);
  const [togglingId, setTogglingId] = useState<string | null>(null);
  const [probeResults, setProbeResults] = useState<
    Record<string, { ok: boolean; text: string; detail?: string }>
  >({});
  const restoredUrlRef = useRef(false);

  const allSources = useMemo(() => providerRegistry(catalog), [catalog]);
  const apiServiceSources = useMemo(
    () =>
      allSources.filter((src) => {
        const managed =
          "managed_by" in src.source && Boolean(src.source.managed_by);
        const codexBound =
          "codex_account_binding" in src.source &&
          Boolean(src.source.codex_account_binding);
        return !managed && !codexBound && !OAUTH_PROVIDERS.has(src.provider);
      }),
    [allSources],
  );

  // Sync incoming deep-link query params (?add=1&vendor=..., ?provider=..., ?profile=...&model=...)
  useEffect(() => {
    if (restoredUrlRef.current || settingsLoading || !catalogEditable) return;
    restoredUrlRef.current = true;
    const params = new URLSearchParams(window.location.search);
    const providerParam = params.get("provider");
    const vendorParam = params.get("vendor");
    const profileParam = params.get("profile");
    const modelParam = params.get("model");
    const addParam = params.get("add");

    if (providerParam) {
      const found = allSources.find((s) => s.id === providerParam);
      if (found) {
        setModal({ open: true, source: found });
        return;
      }
    }
    if (profileParam) {
      const llmRows = flattenModels(catalog, ["llm", "task"]);
      const row =
        llmRows.find(
          (r) =>
            r.profile.id === profileParam &&
            (!modelParam || r.model?.id === modelParam),
        ) ?? llmRows.find((r) => r.profile.id === profileParam);
      if (row) {
        const owner = modelProvider(catalog, row.service, row.profile, row.model);
        if (owner && !OAUTH_PROVIDERS.has(owner.provider)) {
          setModal({
            open: true,
            source: owner,
            initialFocusModelId: row.model?.id ?? null,
          });
          return;
        }
      }
    }
    if (addParam === "1" || vendorParam) {
      setModal({
        open: true,
        source: null,
        initialVendor: vendorParam,
      });
    }
  }, [allSources, catalog, catalogEditable, settingsLoading]);

  // Honor SettingsStore incomplete-model focus requests
  useEffect(() => {
    if (!focusModel) return;
    const llmRows = flattenModels(catalog, ["llm", "task"]);
    const match = llmRows.find(
      (r) =>
        r.profile.id === focusModel.profileId &&
        r.model?.id === focusModel.modelId,
    );
    if (!match) return;
    const owner = modelProvider(
      catalog,
      match.service,
      match.profile,
      match.model,
    );
    if (owner) {
      setModal({
        open: true,
        source: owner,
        initialFocusModelId: match.model?.id ?? null,
      });
    }
    clearFocusModel();
  }, [catalog, clearFocusModel, focusModel]);

  const clearModalUrlParams = () => {
    const params = new URLSearchParams(window.location.search);
    for (const key of ["add", "vendor", "provider", "profile", "model", "service", "step"]) {
      params.delete(key);
    }
    const qs = params.toString();
    window.history.replaceState(
      null,
      "",
      `${window.location.pathname}${qs ? `?${qs}` : ""}`,
    );
  };

  const closeModal = () => {
    setModal({ open: false });
    clearModalUrlParams();
  };

  if (!catalogEditable) {
    return (
      <p className="text-sm text-[var(--muted-foreground)]">
        {t("Only administrators can manage models.")}
      </p>
    );
  }
  if (settingsLoading) {
    return <div className="min-h-48 animate-pulse rounded-xl bg-[var(--muted)]/30" aria-busy="true" />;
  }

  // ─── 1. Default Chat Model (only enabled providers are selectable) ────────
  const llmRows = flattenModels(catalog, ["llm"]).filter(
    (r) =>
      Boolean(r.model?.model) &&
      isProviderSourceEnabled(modelProvider(catalog, "llm", r.profile, r.model)),
  );
  const activeLlm = llmRows.find(
    (r) =>
      r.profile.id === catalog.services.llm.active_profile_id &&
      r.model?.id === catalog.services.llm.active_model_id,
  );
  const activeLlmProvider = activeLlm
    ? modelProvider(catalog, "llm", activeLlm.profile, activeLlm.model)
    : undefined;
  const activeProviderLabel = activeLlmProvider
    ? formatConfiguredProviderName(
        activeLlmProvider.provider,
        activeLlmProvider.name,
        uiLanguage,
      )
    : "";
  const activeModelLabel =
    activeLlm?.model?.name || activeLlm?.model?.model || "";

  const formatRowOption = (row: RegistryModelRow): MenuSelectOption => {
    const prov = modelProvider(catalog, row.service, row.profile, row.model);
    const provName = prov
      ? formatConfiguredProviderName(prov.provider, prov.name, uiLanguage)
      : t("Provider unavailable");
    const modelName = row.model?.name || row.model?.model || "";
    return {
      id: row.key,
      label: `${modelName} · ${provName}`,
      subtitle:
        row.model?.model && row.model.model !== modelName
          ? row.model.model
          : undefined,
      icon: <ProviderIcon provider={prov?.provider || "custom"} size={14} />,
    };
  };

  const llmOptions: MenuSelectOption[] = llmRows.map(formatRowOption);

  const handlePickDefaultLlm = async (rowKey: string) => {
    const picked = llmRows.find((item) => item.key === rowKey);
    if (!picked) return;
    await saveRegistry({
      kind: "default",
      service: "llm",
      profile_id: picked.profile.id,
      model_id: picked.model?.id,
    });
  };

  // ─── 2. Provider Row Actions (Real Connection Test + Enable Toggle) ───────
  const formatLatency = (ms: number) =>
    ms >= 1000 ? `${(ms / 1000).toFixed(1)}s` : `${ms}ms`;

  const testProviderConnection = async (source: ProviderSource) => {
    setTestingId(source.id);
    try {
      const input = providerProbeInput(source, sourceBaseUrl(source, providers));
      const chatRows = providerModels(catalog, source.id).filter(
        (r) => r.service === "llm" && r.model?.model,
      );
      const preferredRow =
        chatRows.find(
          (r) =>
            r.profile.id === catalog.services.llm.active_profile_id &&
            r.model?.id === catalog.services.llm.active_model_id,
        ) ?? chatRows[0];

      let diagnosticCatalog = null;
      let testedModelName: string | undefined;
      if (preferredRow?.model) {
        diagnosticCatalog = buildDiagnosticLlmCatalog({
          catalog,
          source,
          model: {
            wireId: preferredRow.model.model,
            displayName: preferredRow.model.name,
            reasoningEffort: preferredRow.model.reasoning_effort,
            capabilities: preferredRow.model.capabilities,
          },
        });
        testedModelName = preferredRow.model.name || preferredRow.model.model;
      }

      const outcome = await runProviderConnectionTest({
        diagnosticCatalog,
        testedModelName,
        probeInput: input,
      });
      const duration = formatLatency(outcome.latencyMs);
      setProbeResults((prev) => ({
        ...prev,
        [source.id]: outcome.ok
          ? {
              ok: true,
              text: outcome.model
                ? t("modelHub.testModelOk", {
                    model: outcome.model,
                    latency: duration,
                  })
                : outcome.modelCount !== undefined
                  ? t("modelHub.testConnectedCount", { count: outcome.modelCount })
                  : t("modelHub.testReachable"),
            }
          : {
              ok: false,
              text:
                outcome.status === "auth_error"
                  ? t("modelHub.probeAuthFailed")
                  : outcome.status === "unavailable"
                    ? t("modelHub.probeFailedManualHint")
                    : t("modelHub.testFailed"),
              detail: outcome.error,
            },
      }));
    } finally {
      setTestingId(null);
    }
  };

  const toggleProviderEnabled = async (source: ProviderSource) => {
    const nextEnabled = !isProviderSourceEnabled(source);
    setTogglingId(source.id);
    try {
      await saveRegistry({
        kind: "provider",
        ref: source.ref,
        fields: { enabled: nextEnabled },
      });
    } finally {
      setTogglingId(null);
    }
  };

  const removeProvider = async (source: ProviderSource) => {
    const ok = await saveRegistry({
      kind: "provider",
      ref: source.ref,
      delete: true,
      cascade: true,
    });
    if (ok) setRemovingId(null);
  };

  const iconBtnClass =
    "inline-flex size-7 shrink-0 items-center justify-center rounded-lg text-[var(--muted-foreground)] outline-none transition-colors hover:bg-[color-mix(in_srgb,var(--foreground)_7%,transparent)] hover:text-[var(--foreground)] focus-visible:ring-2 focus-visible:ring-[var(--ring)] disabled:opacity-40";
  const primaryPillClass =
    "inline-flex h-7 items-center gap-1.5 rounded-full bg-[var(--foreground)] px-3 text-[12px] font-medium text-[var(--background)] shadow-sm transition-opacity hover:opacity-90 disabled:opacity-40";

  return (
    <div className="space-y-5">
      {/* SECTION 1: Defaults */}
      <section className="space-y-2">
        <div className="flex min-h-7 items-center">
          <h2 className="text-[13.5px] font-semibold tracking-tight text-[var(--foreground)]">
            {t("modelHub.defaultsSection")}
          </h2>
        </div>
        <div className="flex items-center justify-between gap-4 rounded-xl bg-[color-mix(in_srgb,var(--muted)_34%,var(--background))] px-4 py-3 ring-1 ring-inset ring-[color-mix(in_srgb,var(--foreground)_4.5%,transparent)]">
          <div className="min-w-0 flex-1">
            <div className="text-[12px] text-[var(--muted-foreground)]">
              {t("Default model")}
            </div>
            {activeLlm ? (
              <div className="mt-0.5 flex flex-wrap items-center gap-1.5 text-[13.5px]">
                <ProviderIcon
                  provider={activeLlmProvider?.provider || "custom"}
                  size={14}
                />
                {activeProviderLabel && (
                  <>
                    <span className="font-medium text-[var(--foreground)]">
                      {activeProviderLabel}
                    </span>
                    <span aria-hidden className="text-[var(--muted-foreground)]/60">
                      ·
                    </span>
                  </>
                )}
                <span className="truncate font-mono text-[13px] text-[var(--muted-foreground)]">
                  {activeModelLabel}
                </span>
              </div>
            ) : (
              <div className="mt-0.5 text-[13px] text-[var(--muted-foreground)]">
                {t("Not configured")}
              </div>
            )}
          </div>

          {llmRows.length > 0 ? (
            <SettingsMenuSelect
              variant="ghost"
              label={t("Default model")}
              triggerText={t("modelHub.changeAction")}
              value={activeLlm?.key ?? ""}
              disabled={applying}
              options={llmOptions}
              onChange={(key) => void handlePickDefaultLlm(key)}
            />
          ) : (
            <button
              type="button"
              onClick={() => setModal({ open: true, source: null })}
              className={primaryPillClass}
            >
              <Plus size={13.5} strokeWidth={1.8} />
              <span>{t("modelHub.addServiceButton")}</span>
            </button>
          )}
        </div>
      </section>

      {/* SECTION 2: AI Services */}
      <section className="space-y-2">
        <div className="flex min-h-7 items-center justify-between gap-3">
          <div className="flex items-center gap-2">
            <h2 className="text-[13.5px] font-semibold tracking-tight text-[var(--foreground)]">
              {t("modelHub.aiServicesTitle")}
            </h2>
            {apiServiceSources.length > 0 && (
              <span className="inline-flex h-[18px] min-w-[18px] items-center justify-center rounded-full bg-[color-mix(in_srgb,var(--foreground)_7%,transparent)] px-1.5 text-[11px] font-medium tabular-nums text-[var(--muted-foreground)]">
                {apiServiceSources.length}
              </span>
            )}
          </div>
          <button
            type="button"
            disabled={applying}
            onClick={() => setModal({ open: true, source: null })}
            className={primaryPillClass}
          >
            <Plus size={13} strokeWidth={1.8} />
            <span>{t("modelHub.addServiceButton")}</span>
          </button>
        </div>

        {apiServiceSources.length === 0 ? (
          <div className="flex flex-col items-center justify-center gap-2 rounded-xl bg-[color-mix(in_srgb,var(--muted)_28%,var(--background))] px-4 py-8 text-center ring-1 ring-inset ring-[color-mix(in_srgb,var(--foreground)_4.5%,transparent)]">
            <div className="flex size-9 items-center justify-center rounded-full bg-[color-mix(in_srgb,var(--foreground)_6%,transparent)] text-[var(--muted-foreground)]">
              <Server size={16} strokeWidth={1.5} />
            </div>
            <div className="text-[13.5px] font-medium">
              {t("modelHub.noServicesTitle")}
            </div>
            <p className="max-w-sm text-[12px] leading-relaxed text-[var(--muted-foreground)]">
              {t("modelHub.noServicesDesc")}
            </p>
          </div>
        ) : (
          <ul className="space-y-1.5">
            {apiServiceSources.map((source) => {
              const name = formatConfiguredProviderName(
                source.provider,
                source.name,
                uiLanguage,
              );
              const used = providerModels(catalog, source.id);
              const chatModels = used.filter(
                (r) => r.service === "llm" && r.model?.model,
              );
              const otherKinds = [
                ...new Set(
                  used
                    .filter((r) => r.service !== "llm" && r.service !== "task")
                    .map((r) => r.service),
                ),
              ];
              const isEnabled = isProviderSourceEnabled(source);
              const isDefaultProvider =
                isEnabled && activeLlmProvider?.id === source.id;
              const probeState = probeResults[source.id];
              const isTesting = testingId === source.id;
              const isToggling = togglingId === source.id;
              const rowBusy = applying || isTesting || isToggling;
              const isRemoving = removingId === source.id;
              const modelPreview = chatModels
                .slice(0, 3)
                .map((r) => r.model?.name || r.model?.model)
                .filter(Boolean)
                .join(", ");

              return (
                <li
                  key={source.id}
                  className="rounded-xl bg-[color-mix(in_srgb,var(--muted)_34%,var(--background))] px-4 py-3 ring-1 ring-inset ring-[color-mix(in_srgb,var(--foreground)_4.5%,transparent)] transition-colors hover:bg-[color-mix(in_srgb,var(--muted)_50%,var(--background))]"
                >
                  <div className="flex items-center justify-between gap-3">
                    {/* Left: Softly Raised 28x28 Icon Tile + Single-Line/Clean Two-Line Copy */}
                    <div
                      onClick={() => setModal({ open: true, source })}
                      className={`flex min-w-0 flex-1 cursor-pointer items-center gap-3 transition-opacity ${
                        isEnabled ? "" : "opacity-50"
                      }`}
                    >
                      <div className="flex size-7 shrink-0 items-center justify-center rounded-lg bg-[var(--background)] shadow-[0_1px_2px_rgba(0,0,0,0.05)] ring-1 ring-[color-mix(in_srgb,var(--foreground)_6%,transparent)]">
                        <ProviderIcon provider={source.provider} size={15} />
                      </div>
                      <div className="min-w-0 flex-1">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className="truncate text-[13.5px] font-medium text-[var(--foreground)]">
                            {name}
                          </span>
                          {!isEnabled && (
                            <span className="rounded bg-[color-mix(in_srgb,var(--foreground)_8%,transparent)] px-1.5 py-0.5 text-[11px] text-[var(--muted-foreground)]">
                              {t("modelHub.disabledBadge")}
                            </span>
                          )}
                          {isDefaultProvider && (
                            <span className="rounded bg-emerald-500/12 px-1.5 py-0.5 text-[11px] font-medium text-emerald-700 dark:text-emerald-400">
                              {t("modelHub.defaultBadge")}
                            </span>
                          )}
                          <span className="text-[12px] tabular-nums text-[var(--muted-foreground)]">
                            · {t("{{count}} configured models", { count: used.length })}
                          </span>
                          {probeState && (
                            <span
                              className={`inline-flex max-w-[20rem] items-center gap-1 truncate rounded px-1.5 py-0.5 text-[11px] font-medium ${
                                probeState.ok
                                  ? "bg-emerald-500/12 text-emerald-700 dark:text-emerald-400"
                                  : "bg-red-500/12 text-red-600 dark:text-red-400"
                              }`}
                            >
                              {probeState.ok ? (
                                <CheckCircle2 size={11} strokeWidth={1.6} className="shrink-0" />
                              ) : (
                                <XCircle size={11} strokeWidth={1.6} className="shrink-0" />
                              )}
                              <span className="truncate">
                                {probeState.detail
                                  ? `${probeState.text}: ${probeState.detail}`
                                  : probeState.text}
                              </span>
                            </span>
                          )}
                        </div>
                        {(modelPreview || otherKinds.length > 0) && (
                          <div className="mt-0.5 flex items-center gap-1.5 truncate text-[12px] text-[var(--muted-foreground)]">
                            {modelPreview && (
                              <span className="truncate font-mono text-[11.5px]">
                                {modelPreview}
                                {chatModels.length > 3
                                  ? ` +${chatModels.length - 3}`
                                  : ""}
                              </span>
                            )}
                            {otherKinds.map((kind) => (
                              <span
                                key={kind}
                                className="shrink-0 rounded bg-[color-mix(in_srgb,var(--foreground)_6%,transparent)] px-1.5 py-0.2 text-[10.5px]"
                              >
                                {t(SERVICE_TITLES[kind])}
                              </span>
                            ))}
                          </div>
                        )}
                      </div>
                    </div>

                    {/* Right: Quiet Text Action + 1.5px Precision Icons + Hairline + Enable Switch */}
                    <div className="flex shrink-0 items-center gap-0.5">
                      {isEnabled && !isDefaultProvider && chatModels.length > 0 && (
                        <button
                          type="button"
                          disabled={rowBusy}
                          onClick={() =>
                            void saveRegistry({
                              kind: "default",
                              service: "llm",
                              profile_id: chatModels[0].profile.id,
                              model_id: chatModels[0].model?.id,
                            })
                          }
                          className="mr-1.5 rounded-md px-2 py-1 text-[12px] text-[var(--muted-foreground)] transition-colors hover:bg-[color-mix(in_srgb,var(--foreground)_7%,transparent)] hover:text-[var(--foreground)] disabled:opacity-40"
                        >
                          {t("Set as default")}
                        </button>
                      )}

                      <Tooltip label={t("Edit")} side="top">
                        <button
                          type="button"
                          disabled={rowBusy}
                          aria-label={`${t("Edit")} · ${name}`}
                          onClick={() => setModal({ open: true, source })}
                          className={iconBtnClass}
                        >
                          <Pencil size={14} strokeWidth={1.5} />
                        </button>
                      </Tooltip>

                      <Tooltip label={t("Test provider connection")} side="top">
                        <button
                          type="button"
                          disabled={rowBusy}
                          aria-label={`${t("Test provider connection")} · ${name}`}
                          onClick={() => void testProviderConnection(source)}
                          className={iconBtnClass}
                        >
                          {isTesting ? (
                            <Loader2 size={14} strokeWidth={1.5} className="animate-spin" />
                          ) : (
                            <Plug size={14} strokeWidth={1.5} />
                          )}
                        </button>
                      </Tooltip>

                      <Tooltip label={t("Remove provider")} side="top">
                        <button
                          type="button"
                          disabled={rowBusy}
                          aria-expanded={isRemoving}
                          aria-label={`${t("Remove provider")} · ${name}`}
                          onClick={() =>
                            setRemovingId((cur) =>
                              cur === source.id ? null : source.id,
                            )
                          }
                          className={`${iconBtnClass} hover:text-red-500`}
                        >
                          <Trash2 size={14} strokeWidth={1.5} />
                        </button>
                      </Tooltip>

                      <span
                        aria-hidden
                        className="mx-1.5 h-3.5 w-px bg-[color-mix(in_srgb,var(--border)_45%,transparent)]"
                      />

                      <div className="flex items-center">
                        <Toggle
                          checked={isEnabled}
                          disabled={rowBusy}
                          label={`${t("modelHub.toggleProvider")} · ${name}`}
                          onChange={() => void toggleProviderEnabled(source)}
                        />
                      </div>
                    </div>
                  </div>

                  {/* Inline Delete Confirmation */}
                  {isRemoving && (
                    <div
                      role="alertdialog"
                      aria-label={t("Remove provider")}
                      className="mt-2.5 rounded-lg bg-red-500/[0.06] p-3 text-[12.5px] ring-1 ring-inset ring-red-500/20"
                    >
                      <p>
                        {used.length
                          ? t("quickSetup.home.removeWithModels", {
                              provider: name,
                              count: used.length,
                            })
                          : t("quickSetup.home.removeUnused", { provider: name })}
                      </p>
                      <div className="mt-2.5 flex flex-wrap gap-2">
                        <button
                          type="button"
                          disabled={applying}
                          onClick={() => void removeProvider(source)}
                          className={`${registryButton} border-red-500/35 py-1 text-[12px] text-red-600 dark:text-red-400`}
                        >
                          {t("Remove provider")}
                        </button>
                        <button
                          type="button"
                          disabled={applying}
                          onClick={() => setRemovingId(null)}
                          className={`${registryButton} py-1 text-[12px]`}
                        >
                          {t("Cancel")}
                        </button>
                      </div>
                    </div>
                  )}
                </li>
              );
            })}
          </ul>
        )}
      </section>

      {/* SECTION 3: Vendor Accounts */}
      <VendorAccountsSection />

      {/* Add / Edit AI Service Two-Pane Modal */}
      <ProviderSetupModal
        isOpen={modal.open}
        source={modal.open ? modal.source : null}
        initialVendor={modal.open ? modal.initialVendor : null}
        initialFocusModelId={modal.open ? modal.initialFocusModelId : null}
        onClose={closeModal}
      />
    </div>
  );
}
