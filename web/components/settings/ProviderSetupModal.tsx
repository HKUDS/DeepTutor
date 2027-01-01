"use client";

import { useCallback, useEffect, useId, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import {
  Check,
  CheckCircle2,
  ExternalLink,
  Eye,
  EyeOff,
  Loader2,
  Plug,
  Plus,
  RefreshCw,
  Search,
  Sparkles,
  Trash2,
  X,
  XCircle,
} from "lucide-react";
import { useTranslation } from "react-i18next";

import ProviderIcon from "@/components/common/ProviderIcon";
import { useSettings } from "@/features/settings/store/SettingsStore";
import { apiFetch, apiUrl } from "@/lib/api";
import type {
  ApiFormat,
  Catalog,
  CatalogModel,
  Discovery,
  ModelCapabilities,
  ModelCapabilityKey,
} from "@/lib/model-catalog-types";
import {
  formatConfiguredProviderName,
  formatProviderLabel,
  providerBadge,
} from "@/lib/provider-branding";
import {
  connectionFields,
  connectionProblem,
  defaultBaseUrl,
  modelChoices,
  newCatalogModel,
  newConnectionValues,
  providerCatalog,
  serviceOption,
  sourceOption,
  sourceValues,
  suggestedModels,
  type ConnectionValues,
  type ProviderCatalogOption,
} from "@/lib/provider-catalog";
import type { ProviderProbeInput } from "@/lib/provider-probe";
import {
  buildDiagnosticLlmCatalog,
  runProviderConnectionTest,
} from "@/lib/provider-connection-test";
import {
  modelProviderRef,
  providerAdapter,
  providerIdentity,
  providerModels,
  type ProviderSource,
} from "@/lib/provider-registry";
import {
  findQuickPreset,
  keyPageUrl,
  regionOfUrl,
  regionUrl,
  vendorForKey,
} from "@/lib/quick-setup-presets";
import { randomUuid } from "@/lib/random-uuid";
import { CONNECTION_PROBLEMS } from "./RegistryControls";
import { SettingsMenuSelect } from "./SettingsMenuSelect";
import { stringifyExtraHeaders } from "./shared";
import { useProviderProbe } from "./useProviderProbe";

const MODELGO_API_KEY_URL =
  "https://modelgo.ai/?utm_source=deeptutor&utm_medium=sponsorship&utm_content=app&campaign_id=deeptutor&ad_group_id=app01";

/** Obscure 3rd-party relays omitted from the primary Add AI Service chooser (users connect relays via Custom endpoint #1). */
const HIDDEN_RELAY_PROVIDERS = new Set([
  "unifically",
  "y_api",
  "llmtr",
  "cloudgpu",
  "runcrate",
  "standardcompute",
  "cheaperinference",
  "api_route",
  "futureinfra",
  "onomeo",
  "sidehop",
]);

const THINKING_EFFORT_KEYS = [
  { id: "", labelKey: "Default" },
  { id: "none", labelKey: "modelHub.effort.none" },
  { id: "minimal", labelKey: "modelHub.effort.minimal" },
  { id: "low", labelKey: "modelHub.effort.low" },
  { id: "medium", labelKey: "modelHub.effort.medium" },
  { id: "high", labelKey: "modelHub.effort.high" },
  { id: "xhigh", labelKey: "modelHub.effort.xhigh" },
  { id: "max", labelKey: "modelHub.effort.max" },
] as const;

const PROTOCOL_OPTIONS: { id: ApiFormat; labelKey: string }[] = [
  { id: "auto", labelKey: "Auto" },
  { id: "openai_chat", labelKey: "OpenAI Chat Completions" },
  { id: "openai_responses", labelKey: "OpenAI Responses" },
  { id: "anthropic", labelKey: "Anthropic Messages" },
];

const CAPABILITY_ITEMS: { key: ModelCapabilityKey; labelKey: string }[] = [
  { key: "vision", labelKey: "Image input" },
  { key: "tools", labelKey: "Tool calling" },
  { key: "json_output", labelKey: "JSON output" },
  { key: "reasoning", labelKey: "Reasoning controls" },
];

const CONTEXT_WINDOW_PRESETS: { tokens: number; label: string }[] = [
  { tokens: 16_000, label: "16K" },
  { tokens: 32_000, label: "32K" },
  { tokens: 64_000, label: "64K" },
  { tokens: 128_000, label: "128K" },
  { tokens: 200_000, label: "200K" },
  { tokens: 256_000, label: "256K" },
  { tokens: 512_000, label: "512K" },
  { tokens: 1_000_000, label: "1M" },
  { tokens: 2_000_000, label: "2M" },
];

const STANDARD_PRESET_TOKEN_COUNTS = new Set([
  16_000,
  16_384,
  32_000,
  32_768,
  64_000,
  65_536,
  128_000,
  131_072,
  200_000,
  256_000,
  262_144,
  512_000,
  524_288,
  1_000_000,
  1_048_576,
  2_000_000,
  2_097_152,
]);

type CapabilityDefaults = {
  tools: boolean;
  vision: boolean;
  json_output: boolean;
  context_window?: number | null;
};

type DraftModelItem = {
  catalogId: string;
  /** Original profile for an existing model, so shared providers keep each model in place. */
  profileId?: string;
  wireId: string;
  displayName: string;
  /** Manual override typed by the user; empty string means follow read-out metadata/catalog window. */
  contextWindow: string;
  reasoningEffort: string;
  capabilities: ModelCapabilities;
  preserved?: Partial<CatalogModel>;
};

type DefaultModelSelection = {
  catalogId: string;
  profileId?: string;
};

function matchesDefaultSelection(
  item: Pick<DraftModelItem, "catalogId" | "profileId">,
  selection: DefaultModelSelection | null,
): boolean {
  if (!selection) return false;
  if (item.catalogId !== selection.catalogId) return false;
  if (selection.profileId && item.profileId) {
    return item.profileId === selection.profileId;
  }
  return true;
}

/** Keep key pools as arrays; String(array) would turn ["***","***"] into "***,***". */
function preservedApiKey(value: unknown): string {
  return (Array.isArray(value) ? value : String(value ?? "")) as unknown as string;
}

/** One password field per key so a saved pool stays an array the server can restore. */
function ApiKeyPoolInputs({
  keys,
  idPrefix,
  showKey,
  disabled,
  placeholder,
  fieldClass,
  onChange,
}: {
  keys: string[];
  idPrefix: string;
  showKey: boolean;
  disabled?: boolean;
  placeholder: string;
  fieldClass: string;
  onChange: (index: number, value: string) => void;
}) {
  const { t } = useTranslation();
  return (
    <div className="space-y-1.5">
      {keys.map((key, index) => (
        <div className="relative" key={index}>
          <input
            id={`${idPrefix}-${index}`}
            type={showKey && key !== "***" ? "text" : "password"}
            autoComplete="off"
            disabled={disabled}
            value={key}
            aria-label={t("API key {{number}}", { number: index + 1 })}
            placeholder={placeholder}
            onChange={(e) => onChange(index, e.target.value)}
            className={`${fieldClass} pr-3 font-mono placeholder:font-sans`}
          />
        </div>
      ))}
    </div>
  );
}

function modelAssignedToTask(
  catalog: Catalog,
  profileId: string,
  modelId: string,
): boolean {
  const task = catalog.services.task as unknown as {
    mode?: string;
    selection?: { profile_id?: string; model_id?: string };
    active_profile_id?: string;
    active_model_id?: string;
    overrides?: Record<
      string,
      {
        mode?: string;
        selection?: { profile_id?: string; model_id?: string };
        active_profile_id?: string;
        active_model_id?: string;
      }
    >;
  };
  const choices = [task, ...Object.values(task.overrides ?? {})];
  return choices.some(
    (choice) =>
      (choice?.mode === "reference" &&
        choice.selection?.profile_id === profileId &&
        choice.selection?.model_id === modelId) ||
      (choice?.mode === "profiles" &&
        choice.active_profile_id === profileId &&
        choice.active_model_id === modelId),
  );
}

function formatTokenBadge(tokens?: number | string): string | null {
  const num = typeof tokens === "string" ? Number(tokens) : tokens;
  if (!num || !Number.isFinite(num) || num <= 0) return null;
  if (num >= 1_000_000) {
    const m = num / 1_048_576 >= 0.95 ? num / 1_048_576 : num / 1_000_000;
    return `${Number(m.toFixed(1))}M`;
  }
  if (num >= 1000) {
    const k = num % 1024 === 0 ? num / 1024 : Math.round(num / 1000);
    return `${k}K`;
  }
  return String(num);
}

function buildContextWindowOptions(
  readOutWindow: number | undefined | null,
  defaultBadgeText: string,
  customLabelText: string,
): {
  options: { id: string; label: string; badge?: string }[];
  readOutOptionId: string;
} {
  const validReadOut =
    readOutWindow && Number.isFinite(readOutWindow) && readOutWindow > 0
      ? Math.round(readOutWindow)
      : undefined;
  const readOutBadge = validReadOut ? formatTokenBadge(validReadOut) : null;

  type TierEntry = { tokens: number; id: string; label: string; isDefault?: boolean };
  const entries: TierEntry[] = [];
  let matchedReadOut = false;

  for (const preset of CONTEXT_WINDOW_PRESETS) {
    if (validReadOut && readOutBadge === preset.label) {
      entries.push({
        tokens: validReadOut,
        id: String(validReadOut),
        label: preset.label,
        isDefault: true,
      });
      matchedReadOut = true;
    } else {
      entries.push({
        tokens: preset.tokens,
        id: String(preset.tokens),
        label: preset.label,
      });
    }
  }

  if (validReadOut && !matchedReadOut) {
    entries.push({
      tokens: validReadOut,
      id: String(validReadOut),
      label: readOutBadge ?? String(validReadOut),
      isDefault: true,
    });
    entries.sort((a, b) => a.tokens - b.tokens);
  }

  const options = entries.map((entry) => ({
    id: entry.id,
    label: entry.label,
    ...(entry.isDefault ? { badge: defaultBadgeText } : {}),
  }));
  options.push({ id: "custom", label: customLabelText });

  return {
    options,
    readOutOptionId: validReadOut ? String(validReadOut) : "",
  };
}

function hostSummary(url: string): string {
  const trimmed = url.trim();
  if (!trimmed) return "";
  try {
    const parsed = new URL(trimmed);
    return parsed.host + (parsed.pathname && parsed.pathname !== "/" ? parsed.pathname : "");
  } catch {
    return trimmed;
  }
}

/** Tonal recessed input field with subtle inset hairline ring. */
const tonalFieldClass =
  "block h-9 w-full rounded-lg bg-[color-mix(in_srgb,var(--muted)_46%,var(--background))] px-3 text-[13px] leading-5 text-[var(--foreground)] ring-1 ring-inset ring-[color-mix(in_srgb,var(--foreground)_7%,transparent)] outline-none transition-[box-shadow,background-color] duration-150 placeholder:text-[color-mix(in_srgb,var(--muted-foreground)_72%,transparent)] hover:bg-[color-mix(in_srgb,var(--muted)_60%,var(--background))] focus:bg-[var(--background)] focus:ring-2 focus:ring-[var(--ring)] disabled:cursor-not-allowed disabled:opacity-55";

export type ProviderSetupModalProps = {
  isOpen: boolean;
  source?: ProviderSource | null;
  initialVendor?: string | null;
  initialFocusModelId?: string | null;
  onClose: () => void;
  onSaved?: (sourceId: string) => void;
};

export function ProviderSetupModal({
  isOpen,
  source = null,
  initialVendor = null,
  initialFocusModelId = null,
  onClose,
  onSaved,
}: ProviderSetupModalProps) {
  if (!isOpen) return null;
  return (
    <ProviderSetupModalInner
      key={`${source?.id ?? "new"}:${initialVendor ?? ""}:${initialFocusModelId ?? ""}`}
      source={source}
      initialVendor={initialVendor}
      initialFocusModelId={initialFocusModelId}
      onClose={onClose}
      onSaved={onSaved}
    />
  );
}

function ProviderSetupModalInner({
  source,
  initialVendor,
  initialFocusModelId,
  onClose,
  onSaved,
}: Omit<ProviderSetupModalProps, "isOpen">) {
  const { t, i18n } = useTranslation();
  const uiLanguage = i18n?.resolvedLanguage ?? i18n?.language ?? "en";
  const titleId = useId();
  const keyInputId = useId();
  const {
    catalog,
    providers,
    connectionTargets,
    saveRegistry,
    applying,
  } = useSettings();

  const editing = Boolean(source);
  const allVendors = useMemo(() => {
    const base = providerCatalog(providers, connectionTargets, uiLanguage, "llm").filter(
      (opt) => opt.auth_mode !== "oauth" && !HIDDEN_RELAY_PROVIDERS.has(opt.value),
    );
    const customOpt = base.find((opt) => opt.value === "custom");
    const rest = base.filter((opt) => opt.value !== "custom");
    return customOpt ? [customOpt, ...rest] : rest;
  }, [connectionTargets, providers, uiLanguage]);

  const resolvedInitialOption = useMemo<ProviderCatalogOption | null>(() => {
    if (source) return sourceOption(source, providers);
    if (initialVendor) {
      return allVendors.find((item) => item.value === initialVendor) ?? null;
    }
    return null;
  }, [allVendors, initialVendor, providers, source]);

  const [vendorOption, setVendorOption] = useState<ProviderCatalogOption | null>(
    resolvedInitialOption,
  );
  const [choosingVendor, setChoosingVendor] = useState<boolean>(!resolvedInitialOption);
  const [vendorQuery, setVendorQuery] = useState("");

  const [values, setValues] = useState<ConnectionValues>(() => {
    if (source && resolvedInitialOption) {
      return sourceValues(source, resolvedInitialOption);
    }
    if (resolvedInitialOption) {
      const label =
        resolvedInitialOption.value === "custom"
          ? ""
          : formatProviderLabel(
              resolvedInitialOption.value,
              resolvedInitialOption.label,
              uiLanguage,
            );
      return newConnectionValues(resolvedInitialOption, label, uiLanguage);
    }
    return {
      name: "",
      api_key: "",
      base_url: "",
      api_version: "",
      api_format: "auto",
    };
  });

  const existingLlmRows = useMemo(
    () =>
      source
        ? providerModels(catalog, source.id).filter(
            (row) => row.service === "llm" && row.model !== null,
          )
        : [],
    [catalog, source],
  );

  const [selectedModels, setSelectedModels] = useState<DraftModelItem[]>(() =>
    existingLlmRows.map((row) => {
      const m = row.model!;
      const isManualWindow =
        Boolean(m.context_window) &&
        (!m.context_window_source || m.context_window_source === "manual");
      return {
        catalogId: m.id,
        profileId: row.profile.id,
        wireId: m.model,
        displayName: m.name && m.name !== m.model ? m.name : "",
        contextWindow: isManualWindow ? String(m.context_window) : "",
        reasoningEffort: m.reasoning_effort ?? "",
        capabilities: { ...(m.capabilities ?? {}) },
        preserved: m,
      };
    }),
  );

  const currentActiveLlm = catalog.services.llm;
  const initialDefaultSelection = useMemo<DefaultModelSelection | null>(() => {
    if (source) {
      const activeMatch = existingLlmRows.find(
        (row) =>
          row.profile.id === currentActiveLlm.active_profile_id &&
          row.model?.id === currentActiveLlm.active_model_id,
      );
      if (activeMatch?.model) {
        return {
          catalogId: activeMatch.model.id,
          profileId: activeMatch.profile.id,
        };
      }
    }
    return null;
  }, [
    currentActiveLlm.active_model_id,
    currentActiveLlm.active_profile_id,
    existingLlmRows,
    source,
  ]);

  const [defaultSelection, setDefaultSelection] =
    useState<DefaultModelSelection | null>(initialDefaultSelection);
  const [discovery, setDiscovery] = useState<Discovery | null>(
    source?.source.discovery ?? null,
  );
  const [showKey, setShowKey] = useState(false);
  const [problem, setProblem] = useState<keyof typeof CONNECTION_PROBLEMS | null>(null);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [testingConn, setTestingConn] = useState(false);
  const [connTestFeedback, setConnTestFeedback] = useState<{
    ok: boolean;
    inconclusive?: boolean;
    text: string;
    detail?: string;
  } | null>(null);
  const [availableQuery, setAvailableQuery] = useState("");
  const [chosenQuery, setChosenQuery] = useState("");
  const [customModelInput, setCustomModelInput] = useState("");
  const [customModelError, setCustomModelError] = useState("");
  const [expandedCatalogId, setExpandedCatalogId] = useState<string | null>(() => {
    if (initialFocusModelId) {
      const match = existingLlmRows.find((r) => r.model?.id === initialFocusModelId);
      return match?.model?.id ?? null;
    }
    return existingLlmRows.length === 1 ? existingLlmRows[0].model?.id ?? null : null;
  });
  const [customWindowByModel, setCustomWindowByModel] = useState<
    Record<string, boolean>
  >({});

  const [capDefaults, setCapDefaults] = useState<Record<string, CapabilityDefaults>>({});
  const { pending: probing, probe, cancel: cancelProbe } = useProviderProbe();
  const autoProbedKeyRef = useRef<string>("");

  const busy = saving || applying;
  const custom = Boolean(vendorOption?.value.startsWith("custom"));
  const preset = vendorOption ? findQuickPreset(vendorOption.value) : undefined;
  const apiFormat =
    values.api_format || (vendorOption?.default_api_format as ApiFormat) || "auto";
  const fallbackUrl = defaultBaseUrl(vendorOption ?? undefined, apiFormat);
  const activeRegion = regionOfUrl(preset, values.base_url || fallbackUrl);
  const regions = activeRegion && preset?.regions;
  const effectiveUrl = String(values.base_url.trim() || fallbackUrl || "");
  const apiKeyList = Array.isArray(values.api_key)
    ? (values.api_key as unknown as string[])
    : null;
  const isStoredSecret = apiKeyList
    ? apiKeyList.every((key) => key === "***")
    : values.api_key === "***";
  const hasApiKey = apiKeyList ? apiKeyList.some(Boolean) : Boolean(values.api_key.trim());
  const usesDefaultUrl =
    !values.base_url || values.base_url === fallbackUrl || Boolean(activeRegion);
  const getKeyHref =
    vendorOption && !hasApiKey && usesDefaultUrl && vendorOption.value !== "modelgo"
      ? (activeRegion?.keyUrl ?? keyPageUrl(vendorOption.value))
      : undefined;

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== "Escape" || event.defaultPrevented || busy) return;
      event.preventDefault();
      event.stopPropagation();
      if (choosingVendor && vendorOption && !editing) {
        setChoosingVendor(false);
        return;
      }
      onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [busy, choosingVendor, editing, onClose, vendorOption]);

  const pickVendor = (nextOption: ProviderCatalogOption, pastedKey = "") => {
    cancelProbe();
    setVendorOption(nextOption);
    setChoosingVendor(false);
    setProblem(null);
    setSaveError(null);
    setDiscovery(null);
    const nextLabel =
      nextOption.value === "custom"
        ? ""
        : formatProviderLabel(nextOption.value, nextOption.label, uiLanguage);
    const nextValues = {
      ...newConnectionValues(nextOption, nextLabel, uiLanguage),
      ...(pastedKey ? { api_key: pastedKey } : {}),
    };
    setValues(nextValues);

    const llmOpt = serviceOption(providers, connectionTargets, "llm", nextOption.value) ?? nextOption;
    const suggested = suggestedModels("llm", nextOption.value, llmOpt);
    if (suggested.length > 0 && !editing) {
      const firstId = suggested[0];
      const firstCatalogId = `llm-model-${randomUuid()}`;
      setSelectedModels([
        {
          catalogId: firstCatalogId,
          wireId: firstId,
          displayName: "",
          contextWindow: "",
          reasoningEffort: "",
          capabilities: {},
        },
      ]);
      setDefaultSelection(
        !currentActiveLlm.active_profile_id
          ? { catalogId: firstCatalogId }
          : null,
      );
    } else if (!editing) {
      setSelectedModels([]);
      setDefaultSelection(null);
    }
  };

  const patchValues = (patch: Partial<ConnectionValues>) => {
    if (
      typeof patch.api_key === "string" &&
      !editing &&
      vendorOption &&
      !vendorOption.value.startsWith("custom")
    ) {
      const detectedVendor = vendorForKey(patch.api_key);
      if (detectedVendor && detectedVendor !== vendorOption.value) {
        const match = allVendors.find((item) => item.value === detectedVendor);
        if (match) {
          pickVendor(match, patch.api_key);
          return;
        }
      }
    }
    cancelProbe();
    setProblem(null);
    setSaveError(null);
    setConnTestFeedback(null);
    setValues((prev) => ({ ...prev, ...patch }));
  };

  const patchApiKeyAt = (index: number, next: string) => {
    if (!apiKeyList) return;
    patchValues({
      api_key: apiKeyList.map((key, i) =>
        i === index ? next : key,
      ) as unknown as string,
    });
  };

  const buildProbeInput = useCallback((): ProviderProbeInput | null => {
    if (!vendorOption) return null;
    const fields = connectionFields(vendorOption, values);
    return {
      ...(source?.ref ?? {}),
      binding: vendorOption.value,
      base_url: String(fields.base_url || defaultBaseUrl(vendorOption, values.api_format)),
      api_key: fields.api_key as string | string[],
      api_version: values.api_version,
      api_format: values.api_format,
      extra_headers: values.extra_headers,
      proxy: values.proxy ?? "",
      service: "llm",
    };
  }, [source?.ref, values, vendorOption]);

  const runDiscoveryProbe = useCallback(
    async (adoptRecommendedIfEmpty = false) => {
      if (!vendorOption) return;
      const missing = connectionProblem(vendorOption, values);
      if (missing) return;
      const input = buildProbeInput();
      if (!input) return;
      const result = await probe(input);
      if (!result) return;
      setDiscovery(result);
      if (
        adoptRecommendedIfEmpty &&
        result.status === "connected" &&
        selectedModels.length === 0
      ) {
        const llmOpt =
          serviceOption(providers, connectionTargets, "llm", vendorOption.value) ??
          vendorOption;
        const choices = modelChoices(
          "llm",
          result,
          suggestedModels("llm", vendorOption.value, llmOpt),
        );
        const best =
          choices.find((row) => row.recommended && !row.unsorted) ?? choices[0];
        if (best) {
          const bestCatalogId = `llm-model-${randomUuid()}`;
          setSelectedModels([
            {
              catalogId: bestCatalogId,
              wireId: best.id,
              displayName: "",
              contextWindow: "",
              reasoningEffort: "",
              capabilities: {},
            },
          ]);
          if (!currentActiveLlm.active_profile_id) {
            setDefaultSelection({ catalogId: bestCatalogId });
          }
        }
      }
    },
    [
      buildProbeInput,
      connectionTargets,
      currentActiveLlm.active_profile_id,
      probe,
      providers,
      selectedModels.length,
      values,
      vendorOption,
    ],
  );

  useEffect(() => {
    if (!vendorOption || choosingVendor) return;
    const missing = connectionProblem(vendorOption, values);
    if (missing) return;
    const signature = `${vendorOption.value}|${effectiveUrl}|${String(values.api_key)}|${values.api_format ?? ""}`;
    if (autoProbedKeyRef.current === signature) return;
    if (editing && !autoProbedKeyRef.current && discovery?.status === "connected") {
      autoProbedKeyRef.current = signature;
      return;
    }
    const timer = window.setTimeout(() => {
      autoProbedKeyRef.current = signature;
      void runDiscoveryProbe(!editing);
    }, 550);
    return () => window.clearTimeout(timer);
  }, [
    choosingVendor,
    discovery?.status,
    editing,
    effectiveUrl,
    runDiscoveryProbe,
    values,
    vendorOption,
  ]);

  const discoveredWindowByLowerId = useMemo(() => {
    const map = new Map<string, number>();
    for (const m of discovery?.models ?? []) {
      if (m.context_window && m.context_window > 0) {
        map.set(m.id.toLowerCase(), m.context_window);
      }
    }
    return map;
  }, [discovery?.models]);

  const availableRows = useMemo(() => {
    if (!vendorOption) return [];
    const binding = vendorOption.value;
    const llmOpt =
      serviceOption(providers, connectionTargets, "llm", binding) ??
      vendorOption;
    const suggested = suggestedModels("llm", binding, llmOpt);
    const choices = modelChoices("llm", discovery ?? undefined, suggested);
    const seen = new Set<string>();
    const out: {
      id: string;
      recommended: boolean;
      contextWindow?: number;
    }[] = [];

    for (const c of choices) {
      const lower = c.id.toLowerCase();
      if (seen.has(lower)) continue;
      seen.add(lower);
      const readWindow =
        discoveredWindowByLowerId.get(lower) ??
        capDefaults[`${binding}:${lower}`]?.context_window ??
        undefined;
      out.push({
        id: c.id,
        recommended: c.recommended,
        contextWindow: readWindow,
      });
    }
    for (const chosen of selectedModels) {
      const lower = chosen.wireId.toLowerCase();
      if (seen.has(lower)) continue;
      seen.add(lower);
      const readWindow =
        discoveredWindowByLowerId.get(lower) ??
        capDefaults[`${binding}:${lower}`]?.context_window ??
        (chosen.contextWindow ? Number(chosen.contextWindow) : undefined);
      out.push({
        id: chosen.wireId,
        recommended: false,
        contextWindow: readWindow,
      });
    }
    return out;
  }, [
    capDefaults,
    connectionTargets,
    discoveredWindowByLowerId,
    discovery,
    providers,
    selectedModels,
    vendorOption,
  ]);

  // Fetch built-in capability & context_window metadata for chosen + visible rows
  useEffect(() => {
    if (!vendorOption) return;
    const binding = vendorOption.value;
    const candidateIds = [
      ...selectedModels.map((m) => m.wireId.trim()),
      ...availableRows.slice(0, 20).map((r) => r.id.trim()),
    ].filter(Boolean);
    const uniqueMissing = [
      ...new Set(
        candidateIds.filter(
          (id) => !capDefaults[`${binding}:${id.toLowerCase()}`],
        ),
      ),
    ];
    if (!uniqueMissing.length) return;
    let cancelled = false;
    const timer = window.setTimeout(async () => {
      const updates: Record<string, CapabilityDefaults> = {};
      await Promise.all(
        uniqueMissing.slice(0, 20).map(async (wireId) => {
          const cacheKey = `${binding}:${wireId.toLowerCase()}`;
          try {
            const res = await apiFetch(apiUrl("/api/settings/model-capabilities"), {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ binding, model: wireId }),
            });
            if (!res.ok) return;
            const payload = (await res.json()) as { defaults?: CapabilityDefaults };
            if (payload.defaults) updates[cacheKey] = payload.defaults;
          } catch {
            /* Ignore transient lookup errors. */
          }
        }),
      );
      if (!cancelled && Object.keys(updates).length > 0) {
        setCapDefaults((prev) => ({ ...prev, ...updates }));
      }
    }, 120);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [availableRows, capDefaults, selectedModels, vendorOption]);

  const filteredAvailableRows = useMemo(() => {
    const needle = availableQuery.trim().toLowerCase();
    if (!needle) return availableRows;
    return availableRows.filter((row) => row.id.toLowerCase().includes(needle));
  }, [availableQuery, availableRows]);

  const selectedWireSet = useMemo(
    () => new Set(selectedModels.map((m) => m.wireId.toLowerCase())),
    [selectedModels],
  );

  const visibleSelectedCount = useMemo(
    () =>
      filteredAvailableRows.filter((row) => selectedWireSet.has(row.id.toLowerCase()))
        .length,
    [filteredAvailableRows, selectedWireSet],
  );
  const allVisibleSelected =
    filteredAvailableRows.length > 0 &&
    visibleSelectedCount === filteredAvailableRows.length;
  const someVisibleSelected =
    visibleSelectedCount > 0 && visibleSelectedCount < filteredAvailableRows.length;

  const filteredChosenModels = useMemo(() => {
    const needle = chosenQuery.trim().toLowerCase();
    if (!needle) return selectedModels;
    return selectedModels.filter(
      (m) =>
        m.wireId.toLowerCase().includes(needle) ||
        m.displayName.toLowerCase().includes(needle),
    );
  }, [chosenQuery, selectedModels]);

  const removeChosenModel = (catalogId: string) => {
    const remaining = selectedModels.filter((m) => m.catalogId !== catalogId);
    setSelectedModels(remaining);
    if (
      defaultSelection &&
      !remaining.some((m) => matchesDefaultSelection(m, defaultSelection))
    ) {
      setDefaultSelection(
        remaining[0]
          ? {
              catalogId: remaining[0].catalogId,
              profileId: remaining[0].profileId,
            }
          : null,
      );
    }
    if (expandedCatalogId === catalogId) setExpandedCatalogId(null);
  };

  const toggleAvailableRow = (row: { id: string; contextWindow?: number }) => {
    const lower = row.id.toLowerCase();
    const exists = selectedModels.some((m) => m.wireId.toLowerCase() === lower);
    if (exists) {
      const remaining = selectedModels.filter(
        (m) => m.wireId.toLowerCase() !== lower,
      );
      setSelectedModels(remaining);
      if (
        defaultSelection &&
        !remaining.some((m) => matchesDefaultSelection(m, defaultSelection))
      ) {
        setDefaultSelection(
          remaining[0]
            ? {
                catalogId: remaining[0].catalogId,
                profileId: remaining[0].profileId,
              }
            : null,
        );
      }
      if (
        expandedCatalogId &&
        !remaining.some((m) => m.catalogId === expandedCatalogId)
      ) {
        setExpandedCatalogId(null);
      }
    } else {
      const matchingExisting = existingLlmRows.filter(
        (r) => r.model?.model.toLowerCase() === lower,
      );
      const additions: DraftModelItem[] =
        matchingExisting.length > 0
          ? matchingExisting.map((existingRow) => {
              const existingSaved = existingRow.model!;
              const isManualSaved =
                Boolean(existingSaved.context_window) &&
                (!existingSaved.context_window_source ||
                  existingSaved.context_window_source === "manual");
              return {
                catalogId: existingSaved.id,
                profileId: existingRow.profile.id,
                wireId: existingSaved.model,
                displayName:
                  existingSaved.name && existingSaved.name !== existingSaved.model
                    ? existingSaved.name
                    : "",
                contextWindow: isManualSaved
                  ? String(existingSaved.context_window)
                  : "",
                reasoningEffort: existingSaved.reasoning_effort ?? "",
                capabilities: { ...(existingSaved.capabilities ?? {}) },
                preserved: existingSaved,
              };
            })
          : [
              {
                catalogId: `llm-model-${randomUuid()}`,
                wireId: row.id,
                displayName: "",
                contextWindow: "",
                reasoningEffort: "",
                capabilities: {},
              },
            ];
      setSelectedModels((prev) => [...prev, ...additions]);
      if (!defaultSelection && !currentActiveLlm.active_profile_id && additions[0]) {
        setDefaultSelection({
          catalogId: additions[0].catalogId,
          profileId: additions[0].profileId,
        });
      }
    }
  };

  const toggleAllVisible = (checked: boolean) => {
    const visibleLowers = new Set(
      filteredAvailableRows.map((row) => row.id.toLowerCase()),
    );
    if (!checked) {
      setSelectedModels((prev) => {
        const next = prev.filter((m) => !visibleLowers.has(m.wireId.toLowerCase()));
        if (
          defaultSelection &&
          !next.some((m) => matchesDefaultSelection(m, defaultSelection))
        ) {
          setDefaultSelection(
            next[0]
              ? { catalogId: next[0].catalogId, profileId: next[0].profileId }
              : null,
          );
        }
        return next;
      });
      return;
    }
    setSelectedModels((prev) => {
      const currentSet = new Set(prev.map((m) => m.wireId.toLowerCase()));
      const additions: DraftModelItem[] = [];
      for (const row of filteredAvailableRows) {
        if (currentSet.has(row.id.toLowerCase())) continue;
        const matchingExisting = existingLlmRows.filter(
          (r) => r.model?.model.toLowerCase() === row.id.toLowerCase(),
        );
        if (matchingExisting.length > 0) {
          for (const existingRow of matchingExisting) {
            const existingSaved = existingRow.model!;
            const isManualSaved =
              Boolean(existingSaved.context_window) &&
              (!existingSaved.context_window_source ||
                existingSaved.context_window_source === "manual");
            additions.push({
              catalogId: existingSaved.id,
              profileId: existingRow.profile.id,
              wireId: existingSaved.model,
              displayName:
                existingSaved.name && existingSaved.name !== existingSaved.model
                  ? existingSaved.name
                  : "",
              contextWindow: isManualSaved
                ? String(existingSaved.context_window)
                : "",
              reasoningEffort: existingSaved.reasoning_effort ?? "",
              capabilities: { ...(existingSaved.capabilities ?? {}) },
              preserved: existingSaved,
            });
          }
          continue;
        }
        additions.push({
          catalogId: `llm-model-${randomUuid()}`,
          wireId: row.id,
          displayName: "",
          contextWindow: "",
          reasoningEffort: "",
          capabilities: {},
        });
      }
      return [...prev, ...additions];
    });
  };

  const addCustomModel = () => {
    const trimmed = customModelInput.trim();
    if (!trimmed) {
      setCustomModelError(t("modelHub.customModelRequired"));
      return;
    }
    if (selectedModels.some((m) => m.wireId.toLowerCase() === trimmed.toLowerCase())) {
      setCustomModelError(t("modelHub.modelAlreadySelected"));
      return;
    }
    const nextCatalogId = `llm-model-${randomUuid()}`;
    const nextItem: DraftModelItem = {
      catalogId: nextCatalogId,
      wireId: trimmed,
      displayName: "",
      contextWindow: "",
      reasoningEffort: "",
      capabilities: {},
    };
    setSelectedModels((prev) => [...prev, nextItem]);
    setExpandedCatalogId(nextCatalogId);
    setCustomModelInput("");
    setCustomModelError("");
    setChosenQuery("");
    if (!defaultSelection && !currentActiveLlm.active_profile_id) {
      setDefaultSelection({ catalogId: nextCatalogId });
    }
  };

  const updateChosenModel = (
    catalogId: string,
    patch: Partial<Omit<DraftModelItem, "wireId" | "catalogId">>,
  ) => {
    setSelectedModels((prev) =>
      prev.map((item) =>
        item.catalogId === catalogId ? { ...item, ...patch } : item,
      ),
    );
  };

  const handleTestConnection = async () => {
    if (!vendorOption || busy || testingConn) return;
    const missing = connectionProblem(vendorOption, values);
    setProblem(missing);
    if (missing) return;
    const input = buildProbeInput();
    if (!input) return;

    setTestingConn(true);
    setConnTestFeedback(null);
    try {
      const targetModel =
        (defaultSelection
          ? selectedModels.find((m) =>
              matchesDefaultSelection(m, defaultSelection),
            )
          : undefined) ?? selectedModels[0];

      let diagnosticCatalog = null;
      let testedModelName: string | undefined;
      if (targetModel) {
        const fields = connectionFields(vendorOption, values);
        let extraHeadersObj: Record<string, string> | undefined;
        if (typeof values.extra_headers === "string" && values.extra_headers.trim()) {
          try {
            extraHeadersObj = JSON.parse(values.extra_headers) as Record<string, string>;
          } catch {
            /* Backend probe validates invalid JSON if needed */
          }
        } else if (values.extra_headers && typeof values.extra_headers === "object") {
          extraHeadersObj = values.extra_headers;
        }

        diagnosticCatalog = buildDiagnosticLlmCatalog({
          catalog,
          source,
          model: {
            wireId: targetModel.wireId,
            displayName: targetModel.displayName,
            reasoningEffort: targetModel.reasoningEffort,
            capabilities: targetModel.capabilities,
          },
          overrides: {
            name: String(fields.name || vendorOption.label),
            binding: vendorOption.value,
            api_key: fields.api_key,
            raw_base_url: String(fields.base_url || ""),
            effective_base_url: String(
              fields.base_url || defaultBaseUrl(vendorOption, values.api_format),
            ),
            api_version: values.api_version || "",
            api_format: values.api_format || "auto",
            ...(extraHeadersObj ? { extra_headers: extraHeadersObj } : {}),
          },
        });
        testedModelName = targetModel.wireId;
      }

      const outcome = await runProviderConnectionTest({
        diagnosticCatalog,
        testedModelName,
        probeInput: input,
      });
      const duration =
        outcome.latencyMs >= 1000
          ? `${(outcome.latencyMs / 1000).toFixed(1)}s`
          : `${outcome.latencyMs}ms`;
      setConnTestFeedback(
        outcome.ok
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
              inconclusive: outcome.status === "unavailable",
              text:
                outcome.status === "auth_error"
                  ? t("modelHub.probeAuthFailed")
                  : outcome.status === "unavailable"
                    ? t("modelHub.probeFailedManualHint")
                    : t("modelHub.testFailed"),
              detail: outcome.error,
            },
      );
    } finally {
      setTestingConn(false);
    }
  };

  const handleSave = async () => {
    if (!vendorOption || busy) return;
    const missing = connectionProblem(vendorOption, values);
    setProblem(missing);
    if (missing) return;
    if (!editing && selectedModels.length === 0) {
      setSaveError(t("modelHub.chooseAtLeastOneModel"));
      return;
    }

    setSaving(true);
    setSaveError(null);
    try {
      const fields = connectionFields(vendorOption, values);
      const connectionId =
        source?.ref.connection_id ?? (!source ? `conn-${randomUuid()}` : undefined);
      const providerRef = source?.ref ?? { connection_id: connectionId! };
      const targetSourceId = source?.id ?? `connection:${connectionId!}`;

      const chosenCatalogIds = new Set(selectedModels.map((m) => m.catalogId));
      const removedRows = existingLlmRows.filter(
        (row) => row.model && !chosenCatalogIds.has(row.model.id),
      );
      if (
        removedRows.some(
          (row) =>
            row.model &&
            modelAssignedToTask(catalog, row.profile.id, row.model.id),
        )
      ) {
        setSaveError(
          t("Choose another background task model before removing this model."),
        );
        return;
      }

      const okProvider = await saveRegistry({
        kind: "provider",
        ref: providerRef,
        fields: {
          ...fields,
          ...(source ? {} : { provider: vendorOption.value, source_service: "llm" }),
          ...(discovery ? { discovery } : {}),
        },
      });
      if (!okProvider) {
        setSaveError(t("Failed to save settings."));
        return;
      }

      const syntheticSource: ProviderSource = source ?? {
        id: targetSourceId,
        ref: providerRef,
        name: String(fields.name || vendorOption.label),
        provider: vendorOption.value,
        source: {
          id: connectionId!,
          name: String(fields.name || vendorOption.label),
          provider: vendorOption.value,
          api_key: preservedApiKey(fields.api_key),
          base_url: String(fields.base_url || ""),
          api_version: values.api_version || "",
          ...(discovery ? { discovery } : {}),
        },
      };
      const adapterRef = providerAdapter(
        syntheticSource,
        "llm",
        connectionTargets,
        providers,
      );

      const existingProfile = catalog.services.llm.profiles.find(
        (profile) =>
          !profile.managed_by &&
          !profile.provider_only &&
          providerIdentity(modelProviderRef("llm", profile)) === targetSourceId,
      );
      const profileId =
        source?.ref.service === "llm" && source.ref.profile_id
          ? source.ref.profile_id
          : (existingProfile?.id ?? `llm-profile-${randomUuid()}`);

      for (const removed of removedRows) {
        const okDel = await saveRegistry({
          kind: "model",
          service: "llm",
          profile_id: removed.profile.id,
          model_id: removed.model?.id,
          delete: true,
        });
        if (!okDel) return;
      }

      if (selectedModels.length > 0) {
        const llmOption = serviceOption(
          providers,
          connectionTargets,
          "llm",
          vendorOption.value,
        );
        const catalogModels: CatalogModel[] = selectedModels.map((item) => {
          const fresh = newCatalogModel("llm", item.wireId, llmOption, {
            discovery: discovery ?? undefined,
          });
          const base = item.preserved ?? fresh;
          const manualWin = item.contextWindow.trim();
          // Keep a window that came from earlier metadata when this save has
          // no fresh discovery/metadata to read it from again.
          const preservedMetadataWin =
            item.preserved?.context_window_source === "metadata" &&
            item.preserved.context_window
              ? String(item.preserved.context_window)
              : "";
          const metadataWin = fresh.context_window || preservedMetadataWin;
          return {
            ...base,
            id: item.catalogId,
            model: item.wireId,
            name: item.displayName.trim() || item.wireId,
            provider_ref: adapterRef,
            context_window: manualWin || metadataWin || "",
            context_window_source: manualWin
              ? "manual"
              : metadataWin
                ? "metadata"
                : "default",
            reasoning_effort: item.reasoningEffort,
            capabilities: { ...item.capabilities },
          };
        });

        const chosenDefaultIndex = defaultSelection
          ? selectedModels.findIndex((item) =>
              matchesDefaultSelection(item, defaultSelection),
            )
          : -1;
        const chosenDefaultItem =
          chosenDefaultIndex >= 0 ? selectedModels[chosenDefaultIndex] : undefined;
        const chosenDefaultModel =
          chosenDefaultIndex >= 0 ? catalogModels[chosenDefaultIndex] : undefined;
        const chosenDefaultProfileId = chosenDefaultItem
          ? (chosenDefaultItem.profileId ?? profileId)
          : undefined;

        const modelsByProfile = new Map<string, CatalogModel[]>();
        selectedModels.forEach((item, index) => {
          const model = catalogModels[index];
          const targetProfileId = item.profileId ?? profileId;
          const group = modelsByProfile.get(targetProfileId) ?? [];
          group.push(model);
          modelsByProfile.set(targetProfileId, group);
        });

        for (const [targetProfileId, models] of modelsByProfile) {
          const isDefaultProfile =
            Boolean(chosenDefaultModel) &&
            targetProfileId === chosenDefaultProfileId;
          const okModels = await saveRegistry({
            kind: "model",
            service: "llm",
            profile_id: targetProfileId,
            models,
            default_id:
              isDefaultProfile &&
              models.some((m) => m.id === chosenDefaultModel?.id)
                ? chosenDefaultModel?.id
                : undefined,
          });
          if (!okModels) return;
        }

        if (chosenDefaultModel && chosenDefaultProfileId) {
          await saveRegistry({
            kind: "default",
            service: "llm",
            profile_id: chosenDefaultProfileId,
            model_id: chosenDefaultModel.id,
          });
        }

        const task = catalog.services.task;
        if (
          !currentActiveLlm.active_profile_id &&
          task.mode !== "inherit" &&
          !task.active_profile_id &&
          !task.selection
        ) {
          await saveRegistry({ kind: "task_choice", task: { mode: "inherit" } });
        }
      }

      onSaved?.(targetSourceId);
      onClose();
    } finally {
      setSaving(false);
    }
  };

  const vendorDisplayLabel = vendorOption
    ? source
      ? formatConfiguredProviderName(source.provider, source.name, uiLanguage)
      : vendorOption.value === "custom"
        ? t("Custom")
        : formatProviderLabel(vendorOption.value, vendorOption.label, uiLanguage)
    : "";

  const dialogNode = (
    <div
      onMouseDown={(e) => {
        if (!busy && e.target === e.currentTarget) onClose();
      }}
      className="fixed inset-0 z-[70] flex items-center justify-center bg-[var(--overlay)] p-3 backdrop-blur-sm sm:p-5"
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        onMouseDown={(e) => e.stopPropagation()}
        className={`flex max-h-[90dvh] flex-col overflow-hidden rounded-2xl bg-[var(--card)] p-4 ring-1 ring-[color-mix(in_srgb,var(--foreground)_10%,transparent)] shadow-[0_32px_88px_-20px_rgba(0,0,0,0.48)] sm:p-5 ${
          choosingVendor || !vendorOption ? "w-[min(820px,96vw)]" : "w-[min(980px,96vw)]"
        }`}
      >
        {/* Dialog Header — actions placed directly in the top bar */}
        <header className="mb-3.5 flex shrink-0 items-center justify-between gap-3">
          <h2
            id={titleId}
            className="truncate text-[16px] font-semibold tracking-tight text-[var(--foreground)]"
          >
            {editing
              ? t("modelHub.editServiceTitle", { name: vendorDisplayLabel })
              : choosingVendor
                ? t("modelHub.chooseServiceTitle")
                : t("modelHub.addServiceTitle")}
          </h2>

          <div className="flex shrink-0 items-center gap-1.5">
            {!choosingVendor && vendorOption ? (
              <>
                <button
                  type="button"
                  disabled={busy || testingConn}
                  onClick={() => void handleTestConnection()}
                  className="inline-flex h-8 items-center gap-1.5 rounded-full bg-[color-mix(in_srgb,var(--muted)_52%,var(--background))] px-3 text-[12.5px] font-medium text-[var(--foreground)] ring-1 ring-inset ring-[color-mix(in_srgb,var(--foreground)_8%,transparent)] transition-colors hover:bg-[color-mix(in_srgb,var(--muted)_76%,var(--background))] disabled:opacity-45"
                >
                  {testingConn ? (
                    <Loader2 size={12.5} strokeWidth={1.6} className="animate-spin" />
                  ) : (
                    <Plug size={12.5} strokeWidth={1.6} />
                  )}
                  <span>
                    {t(testingConn ? "modelHub.testingConnection" : "modelHub.testConnectionBtn")}
                  </span>
                </button>
                <button
                  type="button"
                  disabled={busy || testingConn}
                  onClick={onClose}
                  className="inline-flex h-8 items-center rounded-full px-3 text-[13px] text-[var(--muted-foreground)] transition-colors hover:bg-[color-mix(in_srgb,var(--foreground)_6%,transparent)] hover:text-[var(--foreground)] disabled:opacity-40"
                >
                  {t("Cancel")}
                </button>
                <button
                  type="button"
                  disabled={busy || testingConn}
                  onClick={() => void handleSave()}
                  className="inline-flex h-8 items-center gap-1.5 rounded-full bg-[var(--foreground)] px-4 text-[13px] font-medium text-[var(--background)] shadow-sm transition-opacity hover:opacity-90 disabled:opacity-40"
                >
                  {busy && <Loader2 size={13} className="animate-spin" />}
                  {t(editing ? "modelHub.saveService" : "modelHub.addAndSaveService")}
                </button>
              </>
            ) : (
              <button
                type="button"
                disabled={busy}
                onClick={onClose}
                aria-label={t("Close")}
                className="flex size-7 items-center justify-center rounded-lg text-[var(--muted-foreground)] transition-colors hover:bg-[color-mix(in_srgb,var(--foreground)_7%,transparent)] hover:text-[var(--foreground)] disabled:opacity-40"
              >
                <X size={16} strokeWidth={1.6} />
              </button>
            )}
          </div>
        </header>

        {/* Dialog Body */}
        <div className="min-h-0 flex-1 overflow-y-auto px-0.5">
          {choosingVendor || !vendorOption ? (
            (() => {
              const configuredSet = new Set(
                (catalog.connections ?? []).map((c) => c.provider),
              );
              const needle = vendorQuery.trim().toLowerCase();
              const vendorTiles = allVendors
                .map((opt) => {
                  const isCustomOpt = opt.value === "custom";
                  const label = isCustomOpt
                    ? t("modelHub.customEndpointTitle")
                    : formatProviderLabel(opt.value, opt.label, uiLanguage);
                  const endpoint = isCustomOpt
                    ? t("settings.providerServices.customHint")
                    : hostSummary(
                        defaultBaseUrl(
                          opt,
                          (opt.default_api_format as ApiFormat) || "auto",
                        ),
                      );
                  return {
                    opt,
                    isCustomOpt,
                    label,
                    endpoint,
                    haystack: `${label} ${opt.label} ${opt.value} ${endpoint}`.toLowerCase(),
                  };
                })
                .filter((tile) => !needle || tile.haystack.includes(needle));

              return (
                <div className="space-y-3">
                  <div className="relative">
                    <Search
                      size={14}
                      strokeWidth={1.65}
                      className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-[var(--muted-foreground)]"
                    />
                    <input
                      type="search"
                      autoFocus
                      disabled={busy}
                      value={vendorQuery}
                      onChange={(e) => setVendorQuery(e.target.value)}
                      onKeyDown={(e) => {
                        if (e.key === "Enter" && vendorTiles[0]) {
                          e.preventDefault();
                          pickVendor(vendorTiles[0].opt);
                        }
                      }}
                      aria-label={t("settings.providerServices.search")}
                      placeholder={t("settings.providerServices.search")}
                      className={`${tonalFieldClass} pl-8.5`}
                      style={{ paddingLeft: "2.15rem" }}
                    />
                  </div>

                  {vendorTiles.length > 0 ? (
                    <div
                      role="group"
                      aria-label={t("Provider type")}
                      className="grid max-h-[min(30rem,58dvh)] grid-cols-1 gap-1.5 overflow-y-auto overscroll-contain pr-0.5 sm:grid-cols-2 lg:grid-cols-3"
                    >
                      {vendorTiles.map(({ opt, isCustomOpt, label, endpoint }) => {
                        const badge = providerBadge(opt.value);
                        return (
                          <button
                            key={opt.value}
                            type="button"
                            disabled={busy}
                            onClick={() => {
                              setVendorQuery("");
                              pickVendor(opt);
                            }}
                            className="flex min-h-[54px] min-w-0 items-center gap-3 rounded-xl bg-[color-mix(in_srgb,var(--muted)_34%,var(--background))] px-3 py-2.5 text-left ring-1 ring-inset ring-[color-mix(in_srgb,var(--foreground)_5%,transparent)] outline-none transition-colors hover:bg-[color-mix(in_srgb,var(--muted)_56%,var(--background))] focus-visible:ring-2 focus-visible:ring-[var(--ring)] disabled:cursor-not-allowed disabled:opacity-50"
                          >
                            <div className="flex size-7 shrink-0 items-center justify-center rounded-lg bg-[var(--background)] shadow-[0_1px_2px_rgba(0,0,0,0.05)] ring-1 ring-[color-mix(in_srgb,var(--foreground)_6%,transparent)]">
                              {isCustomOpt ? (
                                <Plus size={14} strokeWidth={1.7} className="text-[var(--foreground)]" />
                              ) : (
                                <ProviderIcon provider={opt.value} size={15} />
                              )}
                            </div>
                            <span className="min-w-0 flex-1">
                              <span className="flex items-center gap-1.5">
                                <span className="truncate text-[13.5px] font-medium leading-5 text-[var(--foreground)]">
                                  {label}
                                </span>
                                {badge && (
                                  <span className="shrink-0 rounded-full bg-[color-mix(in_srgb,var(--primary)_12%,transparent)] px-1.5 text-[10.5px] font-medium leading-4 text-[var(--primary)]">
                                    {badge}
                                  </span>
                                )}
                              </span>
                              {endpoint && (
                                <span
                                  className={`block truncate text-[11.5px] leading-4 text-[var(--muted-foreground)] ${
                                    isCustomOpt ? "" : "font-mono"
                                  }`}
                                >
                                  {endpoint}
                                </span>
                              )}
                            </span>
                            {!isCustomOpt && configuredSet.has(opt.value) && (
                              <span className="shrink-0 rounded bg-[color-mix(in_srgb,var(--foreground)_6%,transparent)] px-1.5 py-0.5 text-[10.5px] text-[var(--muted-foreground)]">
                                {t("Configured")}
                              </span>
                            )}
                          </button>
                        );
                      })}
                    </div>
                  ) : (
                    <p role="status" className="py-6 text-center text-[13px] text-[var(--muted-foreground)]">
                      {t("settings.providerServices.noMatch")}
                    </p>
                  )}
                </div>
              );
            })()
          ) : (
            <div className="space-y-3.5">
              {/* Connection Fields — sits directly on dialog surface (no double outer box!) */}
              <div className="space-y-2.5">
                {!custom ? (
                  <>
                    <div className="grid gap-3 sm:grid-cols-[minmax(220px,0.85fr)_minmax(0,1.15fr)]">
                      {/* Settled Service Tile */}
                      <div className="space-y-1">
                        <span className="block text-[12px] text-[var(--muted-foreground)]">
                          {t("modelHub.serviceLabel")}
                        </span>
                        <div className="flex h-9 items-center justify-between gap-2 rounded-lg bg-[color-mix(in_srgb,var(--muted)_46%,var(--background))] px-2.5 ring-1 ring-inset ring-[color-mix(in_srgb,var(--foreground)_7%,transparent)]">
                          <span className="flex min-w-0 items-center gap-2">
                            <ProviderIcon provider={vendorOption.value} size={15} />
                            <span className="truncate text-[13px] font-medium">
                              {vendorDisplayLabel}
                            </span>
                            {effectiveUrl && (
                              <span className="hidden truncate font-mono text-[11px] text-[var(--muted-foreground)] lg:inline">
                                {hostSummary(effectiveUrl)}
                              </span>
                            )}
                          </span>
                          {!editing && (
                            <button
                              type="button"
                              disabled={busy}
                              onClick={() => setChoosingVendor(true)}
                              className="shrink-0 rounded bg-[color-mix(in_srgb,var(--foreground)_7%,transparent)] px-2 py-0.5 text-[11.5px] text-[var(--muted-foreground)] transition-colors hover:text-[var(--foreground)]"
                            >
                              {t("modelHub.changeAction")}
                            </button>
                          )}
                        </div>
                      </div>

                      {/* API Key Field */}
                      <div className="space-y-1">
                        <div className="flex items-center justify-between gap-2">
                          <label
                            htmlFor={keyInputId}
                            className="text-[12px] text-[var(--muted-foreground)]"
                          >
                            {t("API key")}
                          </label>
                          {vendorOption.value === "modelgo" ? (
                            <a
                              href={MODELGO_API_KEY_URL}
                              target="_blank"
                              rel="noreferrer"
                              className="inline-flex items-center gap-1 text-[11.5px] text-[var(--primary)] hover:underline"
                            >
                              {t("ModelGo website")}
                              <ExternalLink size={10.5} strokeWidth={1.6} />
                            </a>
                          ) : (
                            getKeyHref && (
                              <a
                                href={getKeyHref}
                                target="_blank"
                                rel="noreferrer"
                                className="inline-flex items-center gap-1 text-[11.5px] text-[var(--muted-foreground)] hover:text-[var(--foreground)] hover:underline"
                              >
                                {t("quickSetup.step2.getKeyLink")}
                                <ExternalLink size={10.5} strokeWidth={1.6} />
                              </a>
                            )
                          )}
                        </div>
                        {apiKeyList ? (
                          <ApiKeyPoolInputs
                            keys={apiKeyList}
                            idPrefix={keyInputId}
                            showKey={showKey}
                            disabled={busy}
                            placeholder={t("quickSetup.placeholder.apiKey")}
                            fieldClass={tonalFieldClass}
                            onChange={patchApiKeyAt}
                          />
                        ) : (
                          <div className="relative">
                            <input
                              id={keyInputId}
                              data-autofocus
                              type={showKey && !isStoredSecret ? "text" : "password"}
                              autoComplete="off"
                              disabled={busy}
                              value={values.api_key}
                              placeholder={t("quickSetup.placeholder.apiKey")}
                              onChange={(e) => patchValues({ api_key: e.target.value })}
                              className={`${tonalFieldClass} pr-14 font-mono placeholder:font-sans`}
                            />
                            <div className="absolute right-2 top-1/2 flex -translate-y-1/2 items-center gap-0.5">
                              {Boolean(values.api_key) && !isStoredSecret && (
                                <button
                                  type="button"
                                  aria-label={
                                    showKey ? t("Hide") : t("quickSetup.action.showKey")
                                  }
                                  onClick={() => setShowKey((s) => !s)}
                                  className="rounded p-1 text-[var(--muted-foreground)] hover:text-[var(--foreground)]"
                                >
                                  {showKey ? (
                                    <EyeOff size={13.5} strokeWidth={1.5} />
                                  ) : (
                                    <Eye size={13.5} strokeWidth={1.5} />
                                  )}
                                </button>
                              )}
                              {Boolean(values.api_key) && (
                                <button
                                  type="button"
                                  aria-label={t("settings.provider.clearApiKey")}
                                  onClick={() => patchValues({ api_key: "" })}
                                  className="rounded p-1 text-[var(--muted-foreground)] hover:text-red-500"
                                >
                                  <Trash2 size={13} strokeWidth={1.5} />
                                </button>
                              )}
                            </div>
                          </div>
                        )}
                      </div>
                    </div>

                    {/* Multi-region segmented pill track */}
                    {regions && (
                      <div className="flex flex-wrap items-center gap-2 pt-0.5">
                        <span className="text-[12px] text-[var(--muted-foreground)]">
                          {t("quickSetup.step2.regionLabel")}
                        </span>
                        <div className="inline-flex rounded-lg bg-[color-mix(in_srgb,var(--muted)_55%,var(--background))] p-0.5 ring-1 ring-inset ring-[color-mix(in_srgb,var(--foreground)_5%,transparent)]">
                          {regions.map((item) => {
                            const active = item.id === activeRegion?.id;
                            return (
                              <button
                                key={item.id}
                                type="button"
                                disabled={busy}
                                aria-pressed={active}
                                onClick={() =>
                                  !active &&
                                  patchValues({
                                    base_url: regionUrl(
                                      item,
                                      values.base_url || fallbackUrl,
                                    ),
                                    api_key: "",
                                  })
                                }
                                className={`rounded-md px-2.5 py-1 text-[11.5px] transition-all ${
                                  active
                                    ? "bg-[var(--background)] font-medium text-[var(--foreground)] shadow-[0_1px_2px_rgba(0,0,0,0.08)]"
                                    : "text-[var(--muted-foreground)] hover:text-[var(--foreground)]"
                                }`}
                              >
                                {t(item.labelKey)}
                              </button>
                            );
                          })}
                        </div>
                      </div>
                    )}
                  </>
                ) : (
                  /* Custom Endpoint 2x2 Grid */
                  <div className="space-y-2.5">
                    {!editing && (
                      <div className="space-y-1">
                        <span className="block text-[12px] text-[var(--muted-foreground)]">
                          {t("modelHub.serviceLabel")}
                        </span>
                        <div className="flex h-9 items-center justify-between rounded-lg bg-[color-mix(in_srgb,var(--muted)_46%,var(--background))] px-3 ring-1 ring-inset ring-[color-mix(in_srgb,var(--foreground)_7%,transparent)]">
                          <span className="text-[13px] font-medium">{t("Custom")}</span>
                          <button
                            type="button"
                            disabled={busy}
                            onClick={() => setChoosingVendor(true)}
                            className="rounded bg-[color-mix(in_srgb,var(--foreground)_7%,transparent)] px-2 py-0.5 text-[11.5px] text-[var(--muted-foreground)] hover:text-[var(--foreground)]"
                          >
                            {t("modelHub.changeAction")}
                          </button>
                        </div>
                      </div>
                    )}
                    <div className="grid gap-2.5 sm:grid-cols-[minmax(180px,0.8fr)_minmax(0,1.2fr)]">
                      <div className="space-y-1">
                        <label className="block text-[12px] text-[var(--muted-foreground)]">
                          {t("settings.providerServices.name")}
                        </label>
                        <input
                          data-autofocus
                          type="text"
                          disabled={busy}
                          value={values.name}
                          placeholder={t("Custom")}
                          onChange={(e) => patchValues({ name: e.target.value })}
                          className={tonalFieldClass}
                        />
                      </div>
                      <div className="space-y-1">
                        <label className="block text-[12px] text-[var(--muted-foreground)]">
                          {t("Provider URL")}
                        </label>
                        <input
                          type="url"
                          disabled={busy}
                          value={values.base_url}
                          placeholder={t("modelHub.urlPlaceholder")}
                          onChange={(e) => patchValues({ base_url: e.target.value })}
                          className={`${tonalFieldClass} font-mono placeholder:font-sans`}
                        />
                      </div>
                    </div>
                    <div className="grid gap-2.5 sm:grid-cols-[minmax(0,1.2fr)_minmax(180px,0.8fr)]">
                      <div className="space-y-1">
                        <label
                          htmlFor={keyInputId}
                          className="block text-[12px] text-[var(--muted-foreground)]"
                        >
                          {t("API key")}
                        </label>
                        {apiKeyList ? (
                          <ApiKeyPoolInputs
                            keys={apiKeyList}
                            idPrefix={keyInputId}
                            showKey={showKey}
                            disabled={busy}
                            placeholder={t("modelHub.apiKeyOptionalPlaceholder")}
                            fieldClass={tonalFieldClass}
                            onChange={patchApiKeyAt}
                          />
                        ) : (
                          <div className="relative">
                            <input
                              id={keyInputId}
                              type={showKey && !isStoredSecret ? "text" : "password"}
                              autoComplete="off"
                              disabled={busy}
                              value={values.api_key}
                              placeholder={t("modelHub.apiKeyOptionalPlaceholder")}
                              onChange={(e) => patchValues({ api_key: e.target.value })}
                              className={`${tonalFieldClass} pr-10 font-mono placeholder:font-sans`}
                            />
                            {Boolean(values.api_key) && !isStoredSecret && (
                              <button
                                type="button"
                                aria-label={
                                  showKey ? t("Hide") : t("quickSetup.action.showKey")
                                }
                                onClick={() => setShowKey((s) => !s)}
                                className="absolute right-2 top-1/2 -translate-y-1/2 rounded p-1 text-[var(--muted-foreground)] hover:text-[var(--foreground)]"
                              >
                                {showKey ? (
                                  <EyeOff size={13.5} strokeWidth={1.5} />
                                ) : (
                                  <Eye size={13.5} strokeWidth={1.5} />
                                )}
                              </button>
                            )}
                          </div>
                        )}
                      </div>
                      <div className="space-y-1">
                        <span className="block text-[12px] text-[var(--muted-foreground)]">
                          {t("settings.providerServices.protocol")}
                        </span>
                        <SettingsMenuSelect
                          fullWidth
                          label={t("settings.providerServices.protocol")}
                          value={apiFormat}
                          disabled={busy}
                          onChange={(id) => patchValues({ api_format: id as ApiFormat })}
                          options={PROTOCOL_OPTIONS.map((opt) => ({
                            id: opt.id,
                            label: t(opt.labelKey),
                          }))}
                        />
                      </div>
                    </div>
                  </div>
                )}

                {/* Quiet Advanced Connection Disclosure */}
                <details className="group">
                  <summary className="inline-flex cursor-pointer list-none items-center gap-1 text-[11.5px] text-[var(--muted-foreground)] transition-colors hover:text-[var(--foreground)] [&::-webkit-details-marker]:hidden">
                    <span>{t("Advanced connection settings")}</span>
                  </summary>
                  <div className="mt-2.5 grid gap-2.5 rounded-xl bg-[color-mix(in_srgb,var(--muted)_26%,var(--background))] p-3 ring-1 ring-inset ring-[color-mix(in_srgb,var(--foreground)_5%,transparent)] sm:grid-cols-2">
                    {!custom && (
                      <>
                        <div className="space-y-1">
                          <label className="block text-[11.5px] text-[var(--muted-foreground)]">
                            {t("settings.providerServices.name")}
                          </label>
                          <input
                            type="text"
                            disabled={busy}
                            value={values.name}
                            onChange={(e) => patchValues({ name: e.target.value })}
                            className={tonalFieldClass}
                          />
                        </div>
                        <div className="space-y-1">
                          <label className="block text-[11.5px] text-[var(--muted-foreground)]">
                            {t("Provider URL")}
                          </label>
                          <input
                            type="url"
                            disabled={busy}
                            value={values.base_url}
                            placeholder={fallbackUrl || t("modelHub.urlPlaceholder")}
                            onChange={(e) => patchValues({ base_url: e.target.value })}
                            className={`${tonalFieldClass} font-mono text-[12.5px]`}
                          />
                        </div>
                        <div className="space-y-1">
                          <span className="block text-[11.5px] text-[var(--muted-foreground)]">
                            {t("settings.providerServices.protocol")}
                          </span>
                          <SettingsMenuSelect
                            fullWidth
                            label={t("settings.providerServices.protocol")}
                            value={apiFormat}
                            disabled={busy}
                            onChange={(id) =>
                              patchValues({ api_format: id as ApiFormat })
                            }
                            options={PROTOCOL_OPTIONS.filter(
                              (opt) =>
                                !vendorOption.api_formats ||
                                vendorOption.api_formats.includes(opt.id),
                            ).map((opt) => ({
                              id: opt.id,
                              label: t(opt.labelKey),
                            }))}
                          />
                        </div>
                      </>
                    )}
                    <div className="space-y-1">
                      <label className="block text-[11.5px] text-[var(--muted-foreground)]">
                        {t("API version")}
                      </label>
                      <input
                        type="text"
                        disabled={busy}
                        value={values.api_version || ""}
                        onChange={(e) => patchValues({ api_version: e.target.value })}
                        className={tonalFieldClass}
                      />
                    </div>
                    <div className="space-y-1 sm:col-span-2">
                      <label className="block text-[11.5px] text-[var(--muted-foreground)]">
                        {t("Extra headers (JSON)")}
                      </label>
                      <input
                        type="text"
                        disabled={busy}
                        value={stringifyExtraHeaders(values.extra_headers)}
                        onChange={(e) =>
                          patchValues({ extra_headers: e.target.value })
                        }
                        className={`${tonalFieldClass} font-mono text-[12.5px]`}
                      />
                    </div>
                  </div>
                </details>

                {problem && (
                  <p role="alert" className="text-[12px] text-red-600 dark:text-red-400">
                    {t(CONNECTION_PROBLEMS[problem])}
                  </p>
                )}

                {connTestFeedback && (
                  <div
                    role="status"
                    className={`flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-[12px] ${
                      connTestFeedback.ok
                        ? "bg-emerald-500/10 text-emerald-700 dark:text-emerald-400"
                        : connTestFeedback.inconclusive
                          ? "bg-amber-500/[0.08] text-amber-800 dark:text-amber-300"
                          : "bg-red-500/10 text-red-600 dark:text-red-400"
                    }`}
                  >
                    {connTestFeedback.ok ? (
                      <CheckCircle2 size={13} strokeWidth={1.6} className="shrink-0" />
                    ) : (
                      <XCircle size={13} strokeWidth={1.6} className="shrink-0" />
                    )}
                    <span className="min-w-0 break-words">
                      <span className="font-medium">{connTestFeedback.text}</span>
                      {connTestFeedback.detail ? ` — ${connTestFeedback.detail}` : ""}
                    </span>
                  </div>
                )}
              </div>

              {/* Two-Pane Model Workbench */}
              <div className="grid gap-3 sm:grid-cols-2">
                {/* LEFT PANE: Service Models Table */}
                <div className="flex flex-col overflow-hidden rounded-xl bg-[color-mix(in_srgb,var(--muted)_30%,var(--background))] ring-1 ring-inset ring-[color-mix(in_srgb,var(--foreground)_6%,transparent)]">
                  {/* Single-Line Compact Pane Header */}
                  <div className="flex items-center justify-between gap-2 border-b border-[color-mix(in_srgb,var(--border)_28%,transparent)] px-3 py-2">
                    <div className="flex min-w-0 items-center gap-2">
                      {filteredAvailableRows.length > 0 && (
                        <input
                          type="checkbox"
                          checked={allVisibleSelected}
                          disabled={busy}
                          ref={(el) => {
                            if (el) el.indeterminate = someVisibleSelected;
                          }}
                          aria-label={t("modelHub.selectAllVisible")}
                          onChange={(e) => toggleAllVisible(e.target.checked)}
                          className="size-3.5 shrink-0 cursor-pointer rounded accent-[var(--foreground)]"
                        />
                      )}
                      <h3 className="truncate text-[12.5px] font-semibold text-[var(--foreground)]">
                        {t("modelHub.serviceModelsTitle")}
                      </h3>
                    </div>

                    <div className="flex items-center gap-1.5">
                      <div className="relative w-36 sm:w-40">
                        <Search
                          size={12}
                          strokeWidth={1.6}
                          className="pointer-events-none absolute left-2 top-1/2 -translate-y-1/2 text-[var(--muted-foreground)]"
                        />
                        <input
                          type="text"
                          value={availableQuery}
                          onChange={(e) => setAvailableQuery(e.target.value)}
                          placeholder={t("modelHub.searchModelId")}
                          aria-label={t("modelHub.searchModelId")}
                          className="h-7 w-full rounded-md bg-[color-mix(in_srgb,var(--foreground)_5%,transparent)] pl-6 pr-2 text-[12px] outline-none placeholder:text-[var(--muted-foreground)]/70 focus:bg-[var(--background)] focus:ring-1 focus:ring-[var(--ring)]"
                        />
                      </div>
                      <button
                        type="button"
                        disabled={busy || probing}
                        aria-label={t("modelHub.fetchModels")}
                        onClick={() => void runDiscoveryProbe(false)}
                        className="inline-flex size-7 shrink-0 items-center justify-center rounded-md text-[var(--muted-foreground)] transition-colors hover:bg-[color-mix(in_srgb,var(--foreground)_7%,transparent)] hover:text-[var(--foreground)] disabled:opacity-45"
                      >
                        {probing ? (
                          <Loader2 size={12.5} strokeWidth={1.6} className="animate-spin" />
                        ) : (
                          <RefreshCw size={12.5} strokeWidth={1.6} />
                        )}
                      </button>
                    </div>
                  </div>

                  {/* Tabular Model List */}
                  <div className="h-[340px] overflow-y-auto px-1.5 py-1">
                    {discovery && discovery.status !== "connected" && (
                      <div className="mx-1.5 my-1 rounded-lg bg-amber-500/[0.08] px-2.5 py-1.5 text-[11.5px] text-amber-800 dark:text-amber-300">
                        {discovery.status === "auth_error"
                          ? t("modelHub.probeAuthFailed")
                          : t("modelHub.probeFailedManualHint")}
                      </div>
                    )}
                    {filteredAvailableRows.length === 0 ? (
                      <div className="flex h-full flex-col items-center justify-center px-4 text-center text-[12px] text-[var(--muted-foreground)]">
                        {probing
                          ? t("modelHub.loadingModels")
                          : availableRows.length === 0
                            ? t("modelHub.noDiscoveredModelsHint")
                            : t("No models match your search.")}
                      </div>
                    ) : (
                      <ul className="space-y-px">
                        {filteredAvailableRows.map((row) => {
                          const checked = selectedWireSet.has(row.id.toLowerCase());
                          const winBadge = formatTokenBadge(row.contextWindow);
                          return (
                            <li key={row.id}>
                              <label
                                className={`flex cursor-pointer items-center gap-2.5 rounded-lg px-2.5 py-1.5 text-[12.5px] transition-colors ${
                                  checked
                                    ? "bg-[color-mix(in_srgb,var(--foreground)_5.5%,transparent)]"
                                    : "hover:bg-[color-mix(in_srgb,var(--foreground)_4%,transparent)]"
                                }`}
                              >
                                <input
                                  type="checkbox"
                                  checked={checked}
                                  disabled={busy}
                                  onChange={() => toggleAvailableRow(row)}
                                  className="size-3.5 shrink-0 cursor-pointer rounded accent-[var(--foreground)]"
                                />
                                <span className="min-w-0 flex-1 truncate font-mono text-[12.5px] text-[var(--foreground)]">
                                  {row.id}
                                </span>
                                {row.recommended && (
                                  <span className="shrink-0 text-[11px] text-[var(--muted-foreground)]">
                                    {t("modelHub.recommended")}
                                  </span>
                                )}
                                {winBadge && (
                                  <span className="shrink-0 font-mono text-[11px] tabular-nums text-[var(--muted-foreground)]/80">
                                    {winBadge}
                                  </span>
                                )}
                              </label>
                            </li>
                          );
                        })}
                      </ul>
                    )}
                  </div>
                </div>

                {/* RIGHT PANE: Configured Models & Custom Model Footer */}
                <div className="flex flex-col overflow-hidden rounded-xl bg-[color-mix(in_srgb,var(--muted)_30%,var(--background))] ring-1 ring-inset ring-[color-mix(in_srgb,var(--foreground)_6%,transparent)]">
                  {/* Single-Line Compact Pane Header */}
                  <div className="flex items-center justify-between gap-2 border-b border-[color-mix(in_srgb,var(--border)_28%,transparent)] px-3 py-2">
                    <div className="flex items-center gap-1.5">
                      <h3 className="text-[12.5px] font-semibold text-[var(--foreground)]">
                        {t("modelHub.chosenModelsTitle")}
                      </h3>
                      <span className="inline-flex h-4 min-w-4 items-center justify-center rounded-full bg-[color-mix(in_srgb,var(--foreground)_8%,transparent)] px-1.5 text-[11px] font-medium tabular-nums text-[var(--muted-foreground)]">
                        {selectedModels.length}
                      </span>
                    </div>
                    {selectedModels.length >= 3 && (
                      <div className="relative w-36">
                        <Search
                          size={12}
                          strokeWidth={1.6}
                          className="pointer-events-none absolute left-2 top-1/2 -translate-y-1/2 text-[var(--muted-foreground)]"
                        />
                        <input
                          type="text"
                          disabled={busy}
                          value={chosenQuery}
                          onChange={(e) => setChosenQuery(e.target.value)}
                          placeholder={t("modelHub.searchChosenModels")}
                          aria-label={t("modelHub.searchChosenModels")}
                          className="h-7 w-full rounded-md bg-[color-mix(in_srgb,var(--foreground)_5%,transparent)] pl-6 pr-2 text-[12px] outline-none focus:bg-[var(--background)] focus:ring-1 focus:ring-[var(--ring)]"
                        />
                      </div>
                    )}
                  </div>

                  {/* Chosen Models Hairline Rows */}
                  <div className="h-[278px] overflow-y-auto px-3 py-1.5">
                    {selectedModels.length === 0 ? (
                      <div className="flex h-full flex-col items-center justify-center gap-1.5 px-4 text-center text-[12px] text-[var(--muted-foreground)]">
                        <Sparkles size={16} strokeWidth={1.5} className="opacity-50" />
                        <p>{t("modelHub.noChosenModelsHint")}</p>
                      </div>
                    ) : filteredChosenModels.length === 0 ? (
                      <div className="flex h-full items-center justify-center px-4 text-center text-[12px] text-[var(--muted-foreground)]">
                        {t("No models match your search.")}
                      </div>
                    ) : (
                      <ul className="divide-y divide-[color-mix(in_srgb,var(--border)_28%,transparent)]">
                        {filteredChosenModels.map((item) => {
                          const isDefault = matchesDefaultSelection(
                            item,
                            defaultSelection,
                          );
                          const isExpanded = expandedCatalogId === item.catalogId;
                          const lowerWire = item.wireId.trim().toLowerCase();
                          const cacheKey = `${vendorOption.value}:${lowerWire}`;
                          const autoCaps = capDefaults[cacheKey];
                          const readOutWindow =
                            discoveredWindowByLowerId.get(lowerWire) ??
                            autoCaps?.context_window ??
                            (item.preserved?.context_window_source === "metadata" &&
                            item.preserved.context_window
                              ? Number(item.preserved.context_window)
                              : undefined);
                          const manualWindowStr = item.contextWindow.trim();
                          const effectiveWindowStr =
                            manualWindowStr ||
                            (readOutWindow ? String(readOutWindow) : "");
                          const hasManualWindowOverride =
                            Boolean(manualWindowStr) &&
                            manualWindowStr !==
                              (readOutWindow ? String(readOutWindow) : "");
                          const winLabel = formatTokenBadge(effectiveWindowStr);
                          const { options: windowOptions, readOutOptionId } =
                            buildContextWindowOptions(
                              readOutWindow,
                              t("Default"),
                              t("Custom"),
                            );
                          const matchedPresetOption = manualWindowStr
                            ? (windowOptions.find(
                                (o) => o.id !== "custom" && o.id === manualWindowStr,
                              ) ??
                              (STANDARD_PRESET_TOKEN_COUNTS.has(Number(manualWindowStr))
                                ? windowOptions.find(
                                    (o) =>
                                      o.id !== "custom" &&
                                      o.label === formatTokenBadge(manualWindowStr),
                                  )
                                : undefined))
                            : undefined;
                          const isCustomWindowMode =
                            Boolean(customWindowByModel[item.catalogId]) ||
                            (Boolean(manualWindowStr) && !matchedPresetOption);
                          const windowSelectValue = isCustomWindowMode
                            ? "custom"
                            : manualWindowStr
                              ? (matchedPresetOption?.id ?? "custom")
                              : readOutOptionId;

                          return (
                            <li
                              key={`${item.profileId ?? "new"}:${item.catalogId}`}
                              className="py-2 first:pt-1"
                            >
                              {/* Row Head — clean inline typography, no outer box border */}
                              <div className="flex items-center gap-1.5">
                                <button
                                  type="button"
                                  onClick={() =>
                                    setExpandedCatalogId(
                                      isExpanded ? null : item.catalogId,
                                    )
                                  }
                                  className="min-w-0 flex-1 truncate text-left font-mono text-[12.5px] font-medium text-[var(--foreground)] outline-none hover:opacity-80"
                                >
                                  {item.wireId}
                                </button>

                                {winLabel && (
                                  <span className="shrink-0 font-mono text-[11px] tabular-nums text-[var(--muted-foreground)]/80">
                                    {winLabel}
                                  </span>
                                )}

                                <button
                                  type="button"
                                  disabled={busy}
                                  onClick={() =>
                                    setDefaultSelection(
                                      isDefault
                                        ? null
                                        : {
                                            catalogId: item.catalogId,
                                            profileId: item.profileId,
                                          },
                                    )
                                  }
                                  aria-pressed={isDefault}
                                  className={`inline-flex shrink-0 items-center gap-0.5 rounded px-1.5 py-0.5 text-[11px] transition-colors ${
                                    isDefault
                                      ? "bg-emerald-500/12 font-medium text-emerald-700 dark:text-emerald-400"
                                      : "text-[var(--muted-foreground)] hover:bg-[color-mix(in_srgb,var(--foreground)_7%,transparent)] hover:text-[var(--foreground)]"
                                  }`}
                                >
                                  {isDefault && <Check size={10.5} strokeWidth={1.8} />}
                                  {t(isDefault ? "modelHub.defaultBadge" : "Set as default")}
                                </button>

                                <button
                                  type="button"
                                  onClick={() =>
                                    setExpandedCatalogId(
                                      isExpanded ? null : item.catalogId,
                                    )
                                  }
                                  aria-expanded={isExpanded}
                                  className={`shrink-0 rounded px-1.5 py-0.5 text-[11px] transition-colors ${
                                    isExpanded
                                      ? "bg-[color-mix(in_srgb,var(--foreground)_10%,transparent)] font-medium text-[var(--foreground)]"
                                      : "bg-[color-mix(in_srgb,var(--foreground)_5%,transparent)] text-[var(--muted-foreground)] hover:text-[var(--foreground)]"
                                  }`}
                                >
                                  {t("modelHub.advancedChip")}
                                </button>

                                <button
                                  type="button"
                                  disabled={busy}
                                  aria-label={t("Remove model")}
                                  onClick={() => removeChosenModel(item.catalogId)}
                                  className="rounded p-1 text-[var(--muted-foreground)] transition-colors hover:bg-red-500/10 hover:text-red-500"
                                >
                                  <X size={13} strokeWidth={1.5} />
                                </button>
                              </div>

                              {/* Expanded Model Configuration */}
                              {isExpanded && (
                                <div className="mt-2.5 space-y-3 pb-1 text-[12px]">
                                  <div className="grid gap-2 sm:grid-cols-2">
                                    <div className="space-y-1">
                                      <label className="block text-[11.5px] text-[var(--muted-foreground)]">
                                        {t("modelHub.displayNameLabel")}
                                      </label>
                                      <input
                                        type="text"
                                        disabled={busy}
                                        value={item.displayName}
                                        placeholder={item.wireId}
                                        onChange={(e) =>
                                          updateChosenModel(item.catalogId, {
                                            displayName: e.target.value,
                                          })
                                        }
                                        className="h-8 w-full rounded-lg bg-[color-mix(in_srgb,var(--foreground)_5%,var(--background))] px-2.5 text-[12px] ring-1 ring-inset ring-[color-mix(in_srgb,var(--foreground)_7%,transparent)] outline-none focus:bg-[var(--background)] focus:ring-2 focus:ring-[var(--ring)]"
                                      />
                                    </div>
                                    <div className="space-y-1">
                                      <div className="flex items-center justify-between gap-2">
                                        <label className="text-[11.5px] text-[var(--muted-foreground)]">
                                          {t("Context window")}
                                        </label>
                                        {(hasManualWindowOverride || isCustomWindowMode) && (
                                          <button
                                            type="button"
                                            disabled={busy}
                                            onClick={() => {
                                              setCustomWindowByModel((prev) => ({
                                                ...prev,
                                                [item.catalogId]: false,
                                              }));
                                              updateChosenModel(item.catalogId, {
                                                contextWindow: "",
                                              });
                                            }}
                                            className="text-[11px] text-[var(--muted-foreground)] underline decoration-[var(--border)] underline-offset-2 hover:text-[var(--foreground)]"
                                          >
                                            {t("Reset")}
                                          </button>
                                        )}
                                      </div>
                                      <SettingsMenuSelect
                                        value={windowSelectValue}
                                        options={windowOptions}
                                        label={t("Context window")}
                                        placeholder={t("Select")}
                                        disabled={busy}
                                        fullWidth
                                        triggerClassName="!h-8 !bg-[color-mix(in_srgb,var(--foreground)_5%,var(--background))] !px-2.5 !text-[12px]"
                                        onChange={(nextId) => {
                                          if (nextId === "custom") {
                                            setCustomWindowByModel((prev) => ({
                                              ...prev,
                                              [item.catalogId]: true,
                                            }));
                                            return;
                                          }
                                          setCustomWindowByModel((prev) => ({
                                            ...prev,
                                            [item.catalogId]: false,
                                          }));
                                          updateChosenModel(item.catalogId, {
                                            contextWindow:
                                              readOutOptionId && nextId === readOutOptionId
                                                ? ""
                                                : nextId,
                                          });
                                        }}
                                      />
                                      {isCustomWindowMode && (
                                        <div className="relative pt-1">
                                          <input
                                            type="number"
                                            min={1024}
                                            step={1024}
                                            autoFocus={Boolean(
                                              customWindowByModel[item.catalogId],
                                            )}
                                            disabled={busy}
                                            aria-label={`${t("Context window")} (${t("Custom")})`}
                                            value={effectiveWindowStr}
                                            placeholder={t("modelHub.contextWindowUnknownPlaceholder")}
                                            onChange={(e) => {
                                              const nextVal = e.target.value;
                                              updateChosenModel(item.catalogId, {
                                                contextWindow:
                                                  readOutWindow &&
                                                  nextVal === String(readOutWindow)
                                                    ? ""
                                                    : nextVal,
                                              });
                                            }}
                                            className="h-8 w-full [appearance:textfield] rounded-lg bg-[color-mix(in_srgb,var(--foreground)_5%,var(--background))] pl-2.5 pr-12 font-mono text-[12px] tabular-nums ring-1 ring-inset ring-[color-mix(in_srgb,var(--foreground)_7%,transparent)] outline-none placeholder:font-sans placeholder:text-[11.5px] placeholder:text-[var(--muted-foreground)]/70 focus:bg-[var(--background)] focus:ring-2 focus:ring-[var(--ring)] [&::-webkit-inner-spin-button]:appearance-none [&::-webkit-outer-spin-button]:appearance-none"
                                          />
                                          {winLabel && (
                                            <span className="pointer-events-none absolute right-2.5 top-[calc(50%+2px)] -translate-y-1/2 font-mono text-[11px] tabular-nums text-[var(--muted-foreground)]">
                                              {winLabel}
                                            </span>
                                          )}
                                        </div>
                                      )}
                                    </div>
                                  </div>

                                  {/* Unified Segmented Pill Track for Thinking Levels */}
                                  <div className="space-y-1">
                                    <span className="block text-[11.5px] text-[var(--muted-foreground)]">
                                      {t("Reasoning effort")}
                                    </span>
                                    <div className="grid w-full grid-cols-4 gap-0.5 rounded-lg bg-[color-mix(in_srgb,var(--foreground)_5.5%,transparent)] p-0.5 sm:grid-cols-8">
                                      {THINKING_EFFORT_KEYS.map((level) => {
                                        const active =
                                          item.reasoningEffort === level.id;
                                        return (
                                          <button
                                            key={level.id || "default"}
                                            type="button"
                                            disabled={busy}
                                            aria-pressed={active}
                                            onClick={() =>
                                              updateChosenModel(item.catalogId, {
                                                reasoningEffort: level.id,
                                              })
                                            }
                                            className={`truncate rounded-md px-1 py-1 text-center text-[11px] transition-all ${
                                              active
                                                ? "bg-[var(--background)] font-medium text-[var(--foreground)] shadow-[0_1px_2px_rgba(0,0,0,0.1)]"
                                                : "text-[var(--muted-foreground)] hover:text-[var(--foreground)]"
                                            }`}
                                          >
                                            {t(level.labelKey)}
                                          </button>
                                        );
                                      })}
                                    </div>
                                  </div>

                                  {/* Bare Aligned Capability Checkboxes */}
                                  <div className="space-y-1.5">
                                    <div className="flex items-center justify-between">
                                      <span className="text-[11.5px] text-[var(--muted-foreground)]">
                                        {t("Capabilities")}
                                      </span>
                                      {Object.keys(item.capabilities).length > 0 && (
                                        <button
                                          type="button"
                                          disabled={busy}
                                          onClick={() =>
                                            updateChosenModel(item.catalogId, {
                                              capabilities: {},
                                            })
                                          }
                                          className="text-[11px] text-[var(--muted-foreground)] underline decoration-[var(--border)] underline-offset-2 hover:text-[var(--foreground)]"
                                        >
                                          {t("modelHub.resetAutoCapabilities")}
                                        </button>
                                      )}
                                    </div>
                                    <div className="grid grid-cols-2 gap-x-4 gap-y-1.5 pt-0.5">
                                      {CAPABILITY_ITEMS.map(({ key, labelKey }) => {
                                        const declared = item.capabilities[key];
                                        const autoVal =
                                          key === "reasoning"
                                            ? Boolean(item.reasoningEffort)
                                            : (autoCaps?.[key] ?? false);
                                        const checked = declared ?? autoVal;
                                        return (
                                          <label
                                            key={key}
                                            className="inline-flex cursor-pointer items-center gap-2 py-0.5 text-[12px] text-[var(--foreground)]"
                                          >
                                            <input
                                              type="checkbox"
                                              checked={checked}
                                              disabled={busy}
                                              onChange={(e) =>
                                                updateChosenModel(item.catalogId, {
                                                  capabilities: {
                                                    ...item.capabilities,
                                                    [key]: e.target.checked,
                                                  },
                                                })
                                              }
                                              className="size-3.5 shrink-0 cursor-pointer rounded accent-[var(--foreground)]"
                                            />
                                            <span className="truncate">
                                              {t(labelKey)}
                                            </span>
                                            {declared !== undefined && (
                                              <span className="shrink-0 text-[10px] text-[var(--muted-foreground)]">
                                                · {t("modelHub.manualBadge")}
                                              </span>
                                            )}
                                          </label>
                                        );
                                      })}
                                    </div>
                                  </div>
                                </div>
                              )}
                            </li>
                          );
                        })}
                      </ul>
                    )}
                  </div>

                  {/* Custom Model Section pinned at bottom of Right Pane */}
                  <div className="border-t border-[color-mix(in_srgb,var(--border)_28%,transparent)] px-3 py-2.5">
                    <div className="flex items-center gap-1.5">
                      <input
                        type="text"
                        disabled={busy}
                        value={customModelInput}
                        placeholder={t("modelHub.customModelPlaceholder")}
                        aria-label={t("modelHub.customModelPlaceholder")}
                        onChange={(e) => {
                          setCustomModelInput(e.target.value);
                          if (customModelError) setCustomModelError("");
                        }}
                        onKeyDown={(e) => {
                          if (e.key === "Enter") {
                            e.preventDefault();
                            addCustomModel();
                          }
                        }}
                        className="h-8 min-w-0 flex-1 rounded-lg bg-[color-mix(in_srgb,var(--foreground)_5%,var(--background))] px-2.5 font-mono text-[12px] ring-1 ring-inset ring-[color-mix(in_srgb,var(--foreground)_7%,transparent)] outline-none placeholder:font-sans placeholder:text-[var(--muted-foreground)]/70 focus:bg-[var(--background)] focus:ring-1 focus:ring-[var(--ring)]"
                      />
                      <button
                        type="button"
                        disabled={busy}
                        onClick={addCustomModel}
                        className="inline-flex h-8 shrink-0 items-center gap-1 rounded-lg bg-[color-mix(in_srgb,var(--foreground)_7%,transparent)] px-2.5 text-[12px] font-medium text-[var(--foreground)] transition-colors hover:bg-[color-mix(in_srgb,var(--foreground)_12%,transparent)] disabled:opacity-45"
                      >
                        <Plus size={12.5} strokeWidth={1.7} />
                        {t("Add")}
                      </button>
                    </div>
                    {customModelError && (
                      <p className="mt-1 text-[11px] text-red-600 dark:text-red-400">
                        {customModelError}
                      </p>
                    )}
                  </div>
                </div>
              </div>

              {saveError && (
                <p role="alert" className="text-[12px] text-red-600 dark:text-red-400">
                  {saveError}
                </p>
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  );

  return typeof document !== "undefined"
    ? createPortal(dialogNode, document.body)
    : dialogNode;
}
