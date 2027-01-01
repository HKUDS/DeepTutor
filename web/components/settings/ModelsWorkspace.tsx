"use client";

import ReasoningLevelSettings from "./ReasoningLevelSettings";
import { scrollToSettingsElement } from "@/features/settings/navigation/settings-scroll";
import Tooltip from "@/shared/ui/Tooltip";
import { stageRegistryAction, type RegistryEdit } from "@/lib/provider-registry";
import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { Check, Plus, SlidersHorizontal, Trash2 } from "lucide-react";
import { useTranslation } from "react-i18next";
import { formatConfiguredProviderName } from "@/lib/provider-branding";
import { searchEngine, withEngine } from "@/lib/search-engine";
import ProviderIcon from "@/components/common/ProviderIcon";
import {
  useSettings,
  type CatalogModel,
  type CatalogProfile,
  type ServiceName,
} from "@/features/settings/store/SettingsStore";
import {
  flattenModels,
  modelProvider,
  modelProviderRef,
  providerIdentity,
  providerProbeInput,
  updateProvider,
  SERVICE_TITLES,
  type ProviderSource,
  type RegistryModelRow,
} from "@/lib/provider-registry";
import { clearWindow } from "@/lib/context-window-settings";
import { voiceModelOptions } from "@/lib/voice-settings";
import { sourceBaseUrl } from "@/lib/provider-catalog";
import { AddModelPanel } from "./AddModelPanel";
import { DiscoveredModelsSync } from "./DiscoveredModelsSync";
import { ModelConnection } from "./ModelConnection";
import { VoiceDiscoveryField } from "./VoiceDiscoveryField";
import { VoiceModelFields } from "./VoiceModelFields";
import { VoicePreviewPanel } from "./VoicePreviewPanel";
import { ServicePreviewPanel } from "./ServicePreviewPanel";
import { ModelTestPanel } from "./ModelTestPanel";
import EmbeddingModelUsage from "./EmbeddingModelUsage";
import {
  EditableRegistryName,
  RegistryField,
  RegistryModelIdField,
  RegistryProbe,
  registryButton,
  registryDanger,
} from "./RegistryControls";
import { selectClass, subPanelClass } from "./shared";
import {
  WorkspaceDetailEmpty,
  WorkspaceRail,
  WorkspaceSplit,
  workspaceCardClass,
} from "./WorkspaceShell";

// Protocol labels keyed by the backend api_format value, mirroring
// ServiceConfigEditor so both editors name the same format the same way.
const PROTOCOL_LABELS: Record<string, string> = {
  auto: "Auto (recommended)",
  openai_chat: "OpenAI Chat Completions",
  openai_responses: "OpenAI Responses",
  anthropic: "Anthropic Messages",
};
type ModelPage = "llm" | "embedding" | "search" | "voice" | "multimodal";
const PAGE_SERVICES: Record<ModelPage, ServiceName[]> = {
  llm: ["llm", "task"],
  embedding: ["embedding"],
  search: ["search"],
  voice: ["tts", "stt"],
  multimodal: ["imagegen", "videogen"],
};
export function ModelsWorkspace({
  page,
  initialService,
}: {
  page: ModelPage;
  initialService?: ServiceName;
}) {
  const { t, i18n } = useTranslation();
  const uiLanguage = i18n?.resolvedLanguage ?? i18n?.language ?? "en";
  const {
    draft,
    providers,
    catalogEditable,
    focusModel,
    clearFocusModel,
    settingsLoading,
  } = useSettings();
  const services = PAGE_SERVICES[page];
  const rows = flattenModels(draft, services);
  const editorRef = useRef<HTMLDivElement>(null);
  const restoredPage = useRef<string | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);
  const [newService, setNewService] = useState<ServiceName>(
    initialService && services.includes(initialService) ? initialService : services[0],
  );
  const [newSource, setNewSource] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState("all");
  // The add panel and the selected row are what the URL says they are, so a
  // refresh cannot silently swap one surface for the other.
  const syncQuery = (updates: Record<string, string | null>) => {
    restoredPage.current = page;
    const params = new URLSearchParams(window.location.search);
    for (const [key, value] of Object.entries(updates)) {
      if (value !== null) params.set(key, value);
      else params.delete(key);
    }
    const query = params.toString();
    window.history.replaceState(
      null,
      "",
      `${window.location.pathname}${query ? `?${query}` : ""}`,
    );
  };
  useEffect(() => {
    if (restoredPage.current === page) return;
    const params = new URLSearchParams(window.location.search);
    if (params.get("add") === "1") {
      setAdding(true);
      const requested = params.get("service") as ServiceName | null;
      if (requested && services.includes(requested)) setNewService(requested);
      // An account may arrive after the initial empty catalog; the panel shows
      // it as soon as it exists.
      setNewSource(params.get("provider"));
      restoredPage.current = page;
    } else {
      const profileId = params.get("profile");
      if (!profileId) {
        restoredPage.current = page;
        return;
      }
      const modelId = params.get("model");
      const match =
        rows.find(
          (r) =>
            r.profile.id === profileId &&
            (!modelId || r.model?.id === modelId),
        ) || rows.find((r) => r.profile.id === profileId);
      if (match) {
        setSelected(match.key);
        restoredPage.current = page;
      }
    }
    // Resolve old profile links after the settings payload arrives.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [page, draft]);
  // Apply refused a blank model and named it here, so the owning page opens
  // that row even when the URL stays on the same route.
  useEffect(() => {
    if (!focusModel) return;
    const match = rows.find(
      (r) =>
        r.profile.id === focusModel.profileId &&
        r.model?.id === focusModel.modelId,
    );
    if (!match) return;
    setSelected(match.key);
    setAdding(false);
    clearFocusModel();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [focusModel, rows.length, clearFocusModel]);
  // Below xl the detail pane sits under the rail, so anything that changes what
  // it shows has to bring it into view.
  const revealDetail = () => {
    if (window.matchMedia("(max-width: 1279px)").matches)
      requestAnimationFrame(() =>
        scrollToSettingsElement(editorRef.current),
      );
  };
  const selectModel = (key: string) => {
    setSelected(key);
    setAdding(false);
    const row = rows.find((r) => r.key === key);
    if (row)
      syncQuery({
        add: null,
        service: null,
        provider: null,
        profile: row.profile.id,
        model: row.model?.id ?? null,
      });
    revealDetail();
  };
  const selectedRow = rows.find((r) => r.key === selected);
  const start = () => {
    setAdding(true);
    setNewSource(null);
    revealDetail();
    syncQuery({ add: "1", service: newService, provider: null, profile: null, model: null });
  };
  const cancelAdd = () => {
    setAdding(false);
    const row = rows.find((r) => r.key === selected);
    syncQuery(
      row
        ? {
            add: null,
            service: null,
            provider: null,
            profile: row.profile.id,
            model: row.model?.id ?? null,
          }
        : {
            add: null,
            service: null,
            provider: null,
            profile: null,
            model: null,
          },
    );
  };
  const added = ({ service, profileId, modelId }: { service: ServiceName; profileId: string; modelId?: string }) => {
    setSelected([service, profileId, ...(modelId ? [modelId] : [])].join(":"));
    setAdding(false);
    setNewSource(null);
    setQuery("");
    setFilter("all");
    syncQuery({
      add: null,
      service: null,
      provider: null,
      profile: profileId,
      model: modelId ?? null,
    });
  };
  if (!catalogEditable)
    return (
      <p className="text-sm text-[var(--muted-foreground)]">
        {t("Only administrators can manage models.")}
      </p>
    );
  const filtered = rows.filter(
    (row) =>
      (filter === "all" || row.service === filter) &&
      `${row.model?.name || row.profile.display_name || row.profile.name} ${row.model?.model || ""} ${modelProvider(draft, row.service, row.profile, row.model)?.name || ""}`
        .toLowerCase()
        .includes(query.toLowerCase()),
  );
  const addLabel = t(
    page === "search" ? "Add search configuration" : "Add model",
  );
  const addPanel = (
    <AddModelPanel
      services={PAGE_SERVICES[page].filter((item) => item !== "task")}
      service={newService}
      sourceId={newSource}
      initialModel={new URLSearchParams(window.location.search).get("model") ?? ""}
      onService={(value) => {
        setNewService(value);
        setNewSource(null);
        syncQuery({ service: value, provider: null, model: null });
      }}
      onSource={(id) => {
        setNewSource(id);
        syncQuery({ provider: id, model: null });
      }}
      onAdded={added}
      onCancel={rows.length ? cancelAdd : undefined}
    />
  );
  // With nothing configured there is no list to show beside the first step.
  if (!rows.length)
    return settingsLoading ? <div className="min-h-48" aria-busy="true" /> : addPanel;
  return (
    <div className="space-y-5">
      <WorkspaceSplit
        rail={
          <WorkspaceRail
            // The add action sits with the list it appends to. It used to head a
            // description row above the split that only repeated the page
            // description, costing a band of height and telling nobody anything.
            action={
              <button
                type="button"
                onClick={start}
                className={`${registryButton} w-full py-2`}
              >
                <Plus size={14} />
                {addLabel}
              </button>
            }
            search={{
              label: t(page === "search" ? "settings.serviceConfig.findSearch" : "Find model"),
              value: query,
              onChange: setQuery,
              placeholder: t(page === "search" ? "settings.serviceConfig.findSearch" : "Search by model or provider"),
            }}
            filter={
              page === "voice" || page === "multimodal" ? (
                <select
                  aria-label={t("Filter model type")}
                  className={`${selectClass} py-1.5 text-[13px]`}
                  value={filter}
                  onChange={(e) => setFilter(e.target.value)}
                >
                  <option value="all">{t("All model types")}</option>
                  {PAGE_SERVICES[page].map((s) => (
                    <option key={s} value={s}>
                      {t(SERVICE_TITLES[s])}
                    </option>
                  ))}
                </select>
              ) : undefined
            }
            empty={
              filtered.length
                ? undefined
                : rows.length
                  ? t(page === "search" ? "settings.serviceConfig.noSearchMatch" : "No models match your search.")
                  : t(page === "search" ? "settings.serviceConfig.noSearch" : "No models configured yet.")
            }
          >
            {filtered.map((row) => {
              const provider = modelProvider(
                draft,
                row.service,
                row.profile,
                row.model,
              );
              const bucket = draft.services[row.service];
              const isDefault =
                bucket.active_profile_id === row.profile.id &&
                (!row.model || bucket.active_model_id === row.model.id) &&
                (row.service !== "task" ||
                  (bucket.mode !== "inherit" && bucket.mode !== "reference"));
              const label =
                row.model?.name ||
                row.model?.model ||
                row.profile.display_name ||
                (row.model ? t("New model") : row.profile.name);
              const providerName = provider ? formatConfiguredProviderName(provider.provider, provider.name, uiLanguage) : t("Provider unavailable");
              const engine =
                row.service === "search"
                  ? searchEngine(row.profile, provider, providers.search, uiLanguage)
                  : undefined;
              const editing = !adding && row.key === selected;
              return (
                <button
                  key={row.key}
                  type="button"
                  aria-pressed={editing}
                  onClick={() => selectModel(row.key)}
                  className={workspaceCardClass(editing)}
                >
                  <span className="flex items-center gap-2">
                    <ProviderIcon
                      provider={engine?.id || provider?.provider || "custom"}
                      size={15}
                    />
                    <span className="min-w-0 flex-1 truncate text-[14px] font-medium">
                      {label}
                    </span>
                    {isDefault && (
                      <span
                        className="inline-flex shrink-0 items-center gap-0.5 text-[11px] text-[var(--primary)]"
                      >
                        <Check size={13} />
                        {t(row.service === "search" ? "settings.serviceConfig.defaultSearch" : "Default model")}
                      </span>
                    )}
                  </span>
                  <span className="mt-1 flex items-center gap-1.5 pl-[23px] text-[12px] text-[var(--muted-foreground)]">
                    {engine ? (
                      // Wraps rather than truncates: the engine comes last and is
                      // the part this line is here to say.
                      <span className="min-w-0 break-words">{withEngine(providerName, engine)}</span>
                    ) : (
                      <span className="max-w-[45%] truncate">{providerName}</span>
                    )}
                    {row.model?.model && (
                      <>
                        <span aria-hidden>·</span>
                        <span className="truncate">{row.model.model}</span>
                      </>
                    )}
                  </span>
                  {(page === "voice" || page === "multimodal" || row.service === "task") && (
                    <span className="mt-1.5 ml-[23px] inline-flex rounded-md bg-[color-mix(in_srgb,var(--muted)_70%,transparent)] px-1.5 py-0.5 text-[11px] text-[var(--muted-foreground)]">
                      {t(SERVICE_TITLES[row.service])}
                    </span>
                  )}
                </button>
              );
            })}
          </WorkspaceRail>
        }
        detail={
          <div ref={editorRef} className="min-w-0 scroll-mt-4">
            {/* One configuring surface at a time. The add form used to open as a
                band above the split while an existing model's editor kept
                rendering below it, so two things claimed to be "currently
                configuring". Cancel returns to whatever was open before. */}
            {adding ? (
              addPanel
            ) : selectedRow ? (
              <ModelEditor
                key={selectedRow.key}
                row={selectedRow}
                onRemoved={() => {
                  setSelected(null);
                  syncQuery({ profile: null, model: null });
                }}
              />
            ) : (
              <WorkspaceDetailEmpty
                icon={<SlidersHorizontal size={17} />}
                title={t("Nothing selected")}
                hint={t(
                  page === "search" ? "settings.serviceConfig.selectSearch" : "Select a model to view its settings and connection test.",
                )}
              />
            )}
          </div>
        }
      />
    </div>
  );
}

function ModelEditor({
  row,
  onRemoved,
}: {
  row: RegistryModelRow;
  onRemoved: () => void;
}) {
  const { t, i18n } = useTranslation();
  const uiLanguage = i18n?.resolvedLanguage ?? i18n?.language ?? "en";
  const { draft, providers, mutateCatalog, applying } = useSettings();
  const stage = (edit: RegistryEdit) =>
    mutateCatalog((next) => stageRegistryAction(next, edit));
  const { service, profile, model } = row;
  const provider = modelProvider(draft, service, profile, model);
  const engine =
    service === "search"
      ? searchEngine(profile, provider, providers.search, uiLanguage)
      : undefined;
  const speechProvider = (provider?.source.service_overrides?.[service]?.enabled && provider.source.service_overrides[service]?.binding) || model?.provider_ref?.binding || profile.provider_ref?.binding || provider?.provider || profile.binding || "custom";
  const speechOptions = providers[service]?.find(p => p.value === speechProvider)?.voice_options;
  const speechPreset = voiceModelOptions(speechOptions, model?.model ?? "");
  const [listed, setListed] = useState<{
    provider: string;
    models: { id: string; services?: ServiceName[] }[];
  } | null>(null);
  const name = model
    ? model.name || model.model || t("New model")
    : profile.display_name || profile.name;
  const managed = Boolean(
    model?.managed_by || profile.read_only || profile.managed_by,
  );
  // A blank ID cannot reach the provider; say so at the field instead of
  // letting Apply fail from another page with no visible culprit.
  const modelIdMissing = Boolean(model && !managed && !model.model.trim());
  const saved = draft.services[service].profiles.find(
    (p) => p.id === profile.id,
  );
  const savedModel =
    service === "search"
      ? Boolean(saved && !saved.provider_only)
      : saved?.models.some((m) => m.id === model?.id);
  const active =
    savedModel &&
    draft.services[service].active_profile_id === profile.id &&
    (!model || draft.services[service].active_model_id === model.id);
  const task = draft.services.task;
  const assignedToTask = Boolean(model && [task, ...Object.values(task.overrides ?? {})].some((choice) =>
    (service === "llm" && choice.mode === "reference" && choice.selection?.profile_id === profile.id && choice.selection?.model_id === model.id) ||
    (service === "task" && choice.mode === "profiles" && choice.active_profile_id === profile.id && choice.active_model_id === model.id)
  ));
  const update = (field: keyof CatalogModel, value: unknown) =>
    mutateCatalog((next) => {
      const target = next.services[service].profiles
        .find((p) => p.id === profile.id)
        ?.models.find((m) => m.id === model?.id);
      if (!target) return;
      if (field === "model" && (!target.name || target.name === target.model))
        target.name = String(value);
      if (field === "model" && (service === "tts" || service === "stt")) {
        const before = voiceModelOptions(speechOptions, target.model);
        const after = voiceModelOptions(speechOptions, String(value));
        if (after && after !== speechOptions?.fallback) {
          if (before?.formats.includes(target.response_format ?? "") && !after.formats.includes(target.response_format ?? ""))
            target.response_format = after.formats[0] ?? "";
          if (before?.languages.some(l => l.id === target.language) && !after.languages.some(l => l.id === target.language))
            target.language = "";
          if (!after.instructions) delete target.instructions;
          if (!after.speed) delete target.speed;
        }
      }
      if (
        service === "llm" &&
        field === "model" &&
        target.model !== value
      ) clearWindow(target);
      Object.assign(target, { [field]: value });
      if (field === "name" && managed) target.user_name = String(value);
    });
  const updateSearch = (field: string, value: unknown) =>
    mutateCatalog((next) => {
      const target = next.services.search.profiles.find(
        (p) => p.id === profile.id,
      );
      if (target) Object.assign(target, { [field]: value });
    });
  const protocolOption =
    providers[service]?.find((p) => p.value === provider?.provider) ??
    providers.llm?.find((p) => p.value === provider?.provider);
  const protocolFormats = protocolOption?.api_formats ?? [];
  const usesProfileProvider =
    providerIdentity(modelProviderRef(service, profile, model)) ===
    providerIdentity(modelProviderRef(service, profile, null));
  const showProtocol =
    (service === "llm" || service === "task") &&
    Boolean(model) &&
    !managed &&
    usesProfileProvider &&
    protocolFormats.length > 1;
  const profileProtocol = profile.api_format || "auto";
  const inheritedProtocol =
    provider?.source.api_format ||
    protocolOption?.default_api_format ||
    "auto";
  const effectiveProtocol =
    profileProtocol !== "auto" ? profileProtocol : inheritedProtocol;
  const updateProfileProtocol = (value: string) =>
    mutateCatalog((next) => {
      const target = next.services[service].profiles.find(
        (p) => p.id === profile.id,
      );
      if (!target) return;
      target.api_format = value as CatalogProfile["api_format"];
      // Keep wire_api in step the way the backend normalization will.
      target.wire_api =
        value === "openai_responses"
          ? "responses"
          : value === "openai_chat"
            ? "chat_completions"
            : "auto";
    });
  const list = (listed && listed.provider === provider?.id
      ? listed.models : provider?.source.discovery?.models || [])
      .filter(item => !item.services || item.services.includes(service === "task" ? "llm" : service));
  const remove = () => {
    stage({ kind: "model", service, profile_id: profile.id, model_id: model?.id, delete: true });
    onRemoved();
  };

  return (
    <section
      aria-label={t("Model settings")}
      // `border-[var(--primary)]/35` compiled to no rule at all, so this pane
      // was drawing preflight's default grey border and read as unstyled.
      className="min-w-0 overflow-clip rounded-2xl border border-[color-mix(in_srgb,var(--primary)_35%,var(--border))]"
    >
      {/* Opaque on purpose: it stays put over the scrolling body. */}
      <header className="sticky top-0 z-10 border-b border-[var(--border)] bg-[color-mix(in_srgb,var(--primary)_4%,var(--background))] px-4 py-5 sm:px-6">
        <div className="mb-2 flex flex-wrap items-center gap-2 text-[12px]">
          <span className="font-medium text-[var(--primary)]">
            {t("Currently configuring")}
          </span>
          <span className="text-[var(--muted-foreground)]">
            {t(SERVICE_TITLES[service])}
          </span>
          {!savedModel && (
            <span className="text-[var(--muted-foreground)]">
              · {t("Not saved")}
            </span>
          )}
        </div>
        <EditableRegistryName
          name={name}
          label={t(service === "search" ? "settings.serviceConfig.renameSearch" : "Rename model")}
          onChange={(value) =>
            model ? update("name", value) : updateSearch("display_name", value)
          }
        />
        {/* Beside the name it explains, and only where that name reaches chat. */}
        {service === "llm" && (
          <p className="mt-1 text-[13px] leading-relaxed text-[var(--muted-foreground)]">
            {t(
              "The display name is used in chat. Double-click the name above or use the edit button to rename it.",
            )}
          </p>
        )}
        <div className="mt-2 flex items-center gap-2 text-[13px] text-[var(--muted-foreground)]">
          <ProviderIcon provider={engine?.id || provider?.provider || "custom"} size={16} />
          <span className="break-all">
            {withEngine(
              provider ? formatConfiguredProviderName(provider.provider, provider.name, uiLanguage) : t("Provider unavailable"),
              engine,
            )}
          </span>
        </div>
        {model?.model && (
          <p className="mt-2 break-all font-mono text-[12px] text-[var(--muted-foreground)]">
            {model.model}
          </p>
        )}
      </header>
      <div className="space-y-6 p-4 sm:p-6">
        {service === "embedding" && model && <EmbeddingModelUsage key={JSON.stringify([profile.id, model.id])} profileId={profile.id} modelId={model.id} />}
        <ModelConnection key={JSON.stringify(["connection", profile.id, model?.id])} row={row} managed={managed} />
        <div className="grid gap-x-5 gap-y-4 lg:grid-cols-2">
          {model && (
            <div className="space-y-2">
              <RegistryModelIdField
                label={t(speechProvider === "volcengine_speech" && service === "tts" ? "Model / resource ID" : "Model ID")}
                value={model.model}
                options={[...new Set([...(speechOptions?.models.map(m => m.id) ?? []), ...list.map((item) => item.id)])]}
                disabled={managed}
                onChange={(value) => update("model", value)}
                placeholder={t("Choose a listed model or enter a model ID")}
                required={!managed}
                invalid={modelIdMissing}
              />
            </div>
          )}
          {showProtocol && (
            <div className="space-y-2">
              <label className="block space-y-1.5 text-[13px] font-medium">
                <span className="block">{t("API format")}</span>
                <select
                  aria-label={t("API format")}
                  className={selectClass}
                  value={profileProtocol}
                  onChange={(e) => updateProfileProtocol(e.target.value)}
                >
                  <option value="auto">
                    {t("Inherit from provider ({{format}})", {
                      format: t(
                        PROTOCOL_LABELS[inheritedProtocol] ??
                          inheritedProtocol,
                      ),
                    })}
                  </option>
                  {protocolFormats
                    .filter((format) => format !== "auto")
                    .map((format) => (
                      <option key={format} value={format}>
                        {t(PROTOCOL_LABELS[format] ?? format)}
                      </option>
                    ))}
                  {profileProtocol !== "auto" &&
                    !protocolFormats.includes(profileProtocol) && (
                      <option value={profileProtocol}>
                        {t(
                          PROTOCOL_LABELS[profileProtocol] ?? profileProtocol,
                        )}
                      </option>
                    )}
                </select>
              </label>
              <p className="text-[13px] leading-relaxed text-[var(--muted-foreground)]">
                {profileProtocol !== "auto"
                  ? t(
                      "Effective protocol: {{format}}, set on this profile.",
                      {
                        format: t(
                          PROTOCOL_LABELS[effectiveProtocol] ??
                            effectiveProtocol,
                        ),
                      },
                    )
                  : t(
                      "Effective protocol: {{format}}, inherited from the provider.",
                      {
                        format: t(
                          PROTOCOL_LABELS[effectiveProtocol] ??
                            effectiveProtocol,
                        ),
                      },
                    )}{" "}
                {profile.models.length > 1 &&
                  t("Applies to all {{count}} models in this profile.", {
                    count: profile.models.length,
                  })}
              </p>
            </div>
          )}
          {service === "search" && (
            <p className="text-[13px] leading-relaxed text-[var(--muted-foreground)]">
              {t(
                "Search APIs use an engine configuration rather than a model ID or context window.",
              )}
            </p>
          )}
        </div>
        {model && provider && !managed && service !== "search" && (
          <details open={service === "llm" || service === "task" || service === "embedding"}>
          <summary className="mb-3 cursor-pointer text-[13px] text-[var(--muted-foreground)]">{t("settings.serviceConfig.discovery")}</summary>
          <RegistryProbe
            input={providerProbeInput(provider, sourceBaseUrl(provider, providers))}
            discovery={provider.source.discovery}
            onResult={(result) => {
              setListed({ provider: provider.id, models: result.models });
              if (service === "llm" && result.status === "connected") {
                mutateCatalog((next) => updateProvider(next, provider.ref, "discovery", result));
              }
            }}
          />
          <DiscoveredModelsSync service={service} profile={profile} provider={provider} />
          </details>
        )}
        {service === "tts" && model && <VoiceDiscoveryField profileId={profile.id} modelId={model.id} value={model.voice || ""} update={value => update("voice", value)} disabled={managed} />}
        {model && (service === "tts" || service === "stt") ? (
          <VoiceModelFields service={service} provider={speechProvider} model={model}
            options={speechOptions} preset={speechPreset} update={update} disabled={managed} />
        ) : model && <ModelParameters responses={effectiveProtocol === "openai_responses" || (!profile.api_format && profile.wire_api === "responses")} binding={speechProvider} service={service} model={model} update={update} managed={managed} />}
        {service === "tts" && model ? <VoicePreviewPanel profileId={profile.id} modelId={model.id} maxChars={Math.min(500, speechPreset?.max_input_chars ?? 500)} /> : (service === "search" || service === "stt" || service === "imagegen" || service === "videogen") ? <ServicePreviewPanel service={service} profile={profile} model={model} /> : <ModelTestPanel service={service} profile={profile} model={model} />}
        {(service === "search" || service === "imagegen" || service === "videogen") && <p className="text-[13px] leading-relaxed text-[var(--muted-foreground)]">
          {t("settings.serviceConfig.tools")} {" "}
          <Link href="/settings/tools" className="underline underline-offset-4">{t("settings.serviceConfig.openTools")}</Link>
        </p>}
        <div className="flex flex-wrap items-center gap-2 border-t border-[var(--border)] pt-4">

          <button
            type="button"
            disabled={applying || !savedModel || Boolean(active) || modelIdMissing}
            onClick={() =>
              stage({
                kind: "default",
                service,
                profile_id: profile.id,
                model_id: model?.id,
              })
            }
            className={registryButton}
          >
            {active && <Check size={13} />}{" "}
            {t(active ? (service === "search" ? "settings.serviceConfig.defaultSearch" : "Default model") : "Set as default")}
          </button>
          <Tooltip label={assignedToTask ? t("Choose another background task model before removing this model.") : t(service === "search" ? "settings.serviceConfig.removeSearch" : "Remove model")} side="top">
            <button
              type="button"
              aria-label={t(service === "search" ? "settings.serviceConfig.removeSearch" : "Remove model")}
              disabled={applying || managed || assignedToTask}
              onClick={remove}
              className={`${registryDanger} ml-auto`}
            >
              <Trash2 size={14} />
            </button>
          </Tooltip>
        </div>
      </div>
    </section>
  );
}

function ModelParameters({
  responses,
  binding,
  service,
  model,
  update,
  managed,
}: {
  service: ServiceName;
  model: CatalogModel;
  update: (field: keyof CatalogModel, value: unknown) => void;
  managed: boolean;
  responses: boolean;
  binding: string;
}) {
  const { t } = useTranslation();
  const language = service === "llm" || service === "task";
  const fields: [keyof CatalogModel, string][] =
    service === "embedding"
      ? [
          ["dimension", "Dimensions"],
          ["supported_dimensions", "Supported dimensions"],
        ]
      : service === "tts"
        ? [
            ["voice", "Voice"],
            ["response_format", "Response format"],
          ]
        : service === "stt"
          ? [["language", "Language"]]
          : service === "imagegen"
            ? [
                ["size", "Image size"],
                ["quality", "Quality"],
                ["style", "Style"],
                ["response_format", "Response format"],
              ]
            : service === "videogen"
              ? [
                  ["aspect_ratio", "Aspect ratio"],
                  ["duration", "Duration (seconds)"],
                  ["resolution", "Resolution"],
                ]
              : [];
  return (
    <div className="space-y-4">
      {language && (
        <div className="space-y-4">
          <div className="max-w-md">
            {service === "task" ? (
              <div className="space-y-1.5">
                <p className="flex min-h-5 items-center text-[13px] font-medium">
                  {t("Reasoning effort")}
                </p>
                <select
                  aria-label={t("Reasoning effort")}
                  className={selectClass}
                  value={model.reasoning_effort || ""}
                  onChange={(e) => update("reasoning_effort", e.target.value)}
                >
                  <option value="">{t("Default")}</option>
                  {[
                    ...new Set([
                      ...(model.codex_supported_reasoning_levels || [
                        "none",
                        "minimal",
                        "low",
                        "medium",
                        "high",
                        "xhigh",
                        "max",
                      ]),
                      ...(model.reasoning_effort ? [model.reasoning_effort] : []),
                    ]),
                  ].map((v) => (
                    <option key={v} value={v}>
                      {v}
                    </option>
                  ))}
                </select>
              </div>
            ) : (
              <ReasoningLevelSettings
                responses={responses}
                binding={binding}
                model={model}
                onDefaultChange={(value) => update("reasoning_effort", value)}
                onLevelsChange={(levels) => update("enabled_reasoning_efforts", levels)}
              />
            )}
          </div>
          <details className={`p-3.5 ${subPanelClass}`}>
            <summary className="cursor-pointer select-none rounded text-[13px] font-medium marker:text-[var(--muted-foreground)]">
              {t("Model capabilities")}
            </summary>
            <div className="mt-3 grid gap-3 sm:grid-cols-2">
              {(["tools", "vision", "json_output", "reasoning"] as const).map(
                (key) => (
                  <label key={key} className="space-y-1.5 text-[13px]">
                    <span className="block">
                      {t(
                        {
                          tools: "Tool calling",
                          vision: "Vision",
                          json_output: "JSON output",
                          reasoning: "Reasoning",
                        }[key],
                      )}
                    </span>
                    <select
                      className={selectClass}
                      disabled={managed}
                      value={
                        model.capabilities?.[key] === undefined
                          ? "auto"
                          : String(model.capabilities[key])
                      }
                      onChange={(e) => {
                        const capabilities = { ...model.capabilities };
                        if (e.target.value === "auto") delete capabilities[key];
                        else capabilities[key] = e.target.value === "true";
                        update("capabilities", capabilities);
                      }}
                    >
                      <option value="auto">{t("Auto")}</option>
                      <option value="true">{t("Supported")}</option>
                      <option value="false">{t("Not supported")}</option>
                    </select>
                  </label>
                ),
              )}
            </div>
          </details>
        </div>
      )}
      {!!fields.length && (
        <div className="grid gap-4 sm:grid-cols-2">
          {fields.map(([field, label]) => (
            <RegistryField
              key={field}
              label={t(label)}
              value={String(model[field] ?? "")}
              onChange={(v) => update(field, v)}
              placeholder={t("Default")}
            />
          ))}
        </div>
      )}
      {service === "embedding" && (
        <label className="block space-y-1.5 text-[13px] font-medium">
          <span className="block">{t("Send dimensions in embedding requests")}</span>
          <select
            className={selectClass}
            value={
              typeof model.send_dimensions === "boolean"
                ? String(model.send_dimensions)
                : "auto"
            }
            onChange={(e) =>
              update(
                "send_dimensions",
                e.target.value === "auto" ? null : e.target.value === "true",
              )
            }
          >
            <option value="auto">{t("Auto")}</option>
            <option value="true">{t("Enabled")}</option>
            <option value="false">{t("Disabled")}</option>
          </select>
        </label>
      )}
      {managed && (
        <p className="text-[13px] text-[var(--muted-foreground)]">
          {t(
            "This signed-in provider manages model IDs, context, and capabilities. You can rename the model and choose its reasoning effort.",
          )}
        </p>
      )}
    </div>
  );
}
