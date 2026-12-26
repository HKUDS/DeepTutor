export type ReasoningEffortOption = {
  value: string;
  label: string;
};

/**
 * The wire vocabulary a turn's `llm_selection.reasoning_effort` may carry —
 * mirrors `VALID_REASONING_EFFORTS` in deeptutor/services/model_selection/llm.py.
 * Values outside this set (e.g. provider-specific "adaptive") are rejected by
 * the backend turn contract, so chat-side pickers must filter them out.
 */
export const VALID_REASONING_EFFORTS: ReadonlySet<string> = new Set([
  "none",
  "minimal",
  "low",
  "medium",
  "high",
  "xhigh",
  "max",
]);

/**
 * Normalize an untrusted reasoning-effort value from persisted state.
 * Returns the lowercase value when it is a legal wire value, else null —
 * illegal values are dropped rather than forwarded to the provider.
 */
export function normalizeReasoningEffort(value: unknown): string | null {
  if (typeof value !== "string") return null;
  const normalized = value.trim().toLowerCase();
  return normalized && VALID_REASONING_EFFORTS.has(normalized)
    ? normalized
    : null;
}

const LABELS: Record<string, string> = {
  "": "Provider default (Auto)",
  none: "None",
  minimal: "Minimal",
  low: "Low",
  medium: "Medium",
  high: "High",
  xhigh: "Extra high",
  max: "Maximum",
  adaptive: "Adaptive",
};

// Mirrors the reasoning-relevant half of PROVIDER_ALIASES in
// deeptutor/services/provider_registry.py. A profile stored as "azure" or
// "openai-compatible" resolves to the same adapter as its canonical name, so
// the lookup below has to see the canonical name or the selector vanishes.
const PROVIDER_ALIASES: Record<string, string> = {
  azure: "azure_openai",
  azureopenai: "azure_openai",
  google: "gemini",
  google_genai: "gemini",
  claude: "anthropic",
  openai_compatible: "custom",
  anthropic_compatible: "custom_anthropic",
};

const STD_LEVELS = ["none", "low", "medium", "high"];
const NON_NONE_STD = STD_LEVELS.slice(1);
const ADAPTIVE_LEVELS = ["none", "adaptive"];

const DEEPSEEK_DEFAULT_ON = [
  "deepseek-reasoner",
  "deepseek-v4-pro",
  "deepseek-v4-flash",
  "deepseek-v4.1-flash",
  "deepseek-flash",
];

const QWEN_THINKING = ["qwen3", "qwen-3", "qwq", "qwen-plus"];
const TOGGLE_MODEL_HINTS = [
  "deepseek",
  "doubao",
  "thinking",
  "reasoner",
  "glm-4",
  "glm-5",
  "kimi",
];

const OPENAI_PROVIDERS = new Set([
  "openai",
  "azure_openai",
  "openai_codex",
  "github_copilot",
]);
const BINARY_THINKING_PROVIDERS = new Set([
  "deepseek",
  "volcengine",
  "volcengine_coding_plan",
  "byteplus",
  "byteplus_coding_plan",
  "dashscope",
  "minimax",
]);
const EXTRA_MINIMAL_OFF_PROVIDERS = new Set([
  "siliconflow",
  "zhipu",
  "moonshot",
]);

function norm(value: string | null | undefined): string {
  return (value ?? "").trim().toLowerCase();
}

function isMinimax(provider: string): boolean {
  return provider === "minimax" || provider === "minimax_anthropic";
}

export function nativeMinimaxEffortLevels(
  binding: string | null | undefined,
  model: string | null | undefined,
): readonly string[] | undefined {
  return isMinimax(canonicalProvider(binding)) &&
    ["minimax-m3.1-flash", "minimax-m4"].includes(norm(model))
    ? ["low", "medium", "high", "xhigh", "max"]
    : undefined;
}

// Keep these published native model defaults aligned with documented_reasoning_efforts
// in deeptutor/services/llm/reasoning_params.py. Custom aliases remain manual.
function documentedReasoningEffortLevels(provider: string, model: string): string[] | undefined {
  const name = model.replace(/-(?:\d{4}-\d{2}-\d{2}|\d{8}|latest)$/, "");
  const levels = ["low", "medium", "high", "xhigh", "max"];
  if (provider === "openai" || provider === "azure_openai") {
    if (["gpt-6-astra", "gpt-6.1-sol", "gpt-6.2-astra", "gpt-6.2-sol"].includes(name)) {
      return levels;
    }
    if (["gpt-6-sol", "gpt-6-luna", "gpt-6.1-terra"].includes(name)) {
      return ["none", ...levels];
    }
  }
  if (provider === "anthropic" && [
    "claude-opus-4-7", "claude-opus-4-8", "claude-opus-5", "claude-sonnet-5",
    "claude-fable-5", "claude-mythos-5", "claude-opus-5-5", "claude-sonnet-5-5",
    "claude-haiku-5-5", "claude-fable-5-1", "claude-fable-5-2",
  ].includes(name.replace(/^anthropic\//, ""))) {
    return levels;
  }
  return undefined;
}

function isAnthropic(provider: string): boolean {
  return provider === "anthropic" || provider === "custom_anthropic";
}

const FORCED_THINKING_GLM_MODELS = new Set([
  "glm-5.3",
  "glm-5.3-flash",
  "glm-5.3-flashx",
  "glm-5.3-flashx-legal",
  "glm-5.3-prime",
  "glm-5.4",
]);

function isGlm53(modelName: string): boolean {
  const modelId = modelName.slice(modelName.lastIndexOf("/") + 1);
  return FORCED_THINKING_GLM_MODELS.has(modelId);
}

function isMinimalOffProvider(provider: string): boolean {
  return (
    BINARY_THINKING_PROVIDERS.has(provider) ||
    EXTRA_MINIMAL_OFF_PROVIDERS.has(provider)
  );
}

function isThinkingEnabled(value: string): boolean {
  return value !== "none" && value !== "minimal" && value !== "minimum";
}

function includesAny(value: string, patterns: string[]): boolean {
  return patterns.some((pattern) => value.includes(pattern));
}

function options(values: string[], current: string): ReasoningEffortOption[] {
  const normalizedCurrent = norm(current);
  const resolved = [...values];
  if (normalizedCurrent && !resolved.includes(normalizedCurrent)) {
    resolved.push(normalizedCurrent);
  }
  if (resolved.length === 0) return [];
  return ["", ...resolved].map((value) => ({
    value,
    label: LABELS[value] ?? value,
  }));
}

/**
 * Return conservative reasoning-effort choices for a provider/model pair.
 *
 * The provider adapters do not share one universal enum. In particular,
 * Gemini 3 and Gemini 2.5 Pro reject `none`, while several OpenAI-compatible
 * providers only expose an on/off thinking switch. Unknown model families stay
 * hidden unless a catalog already contains an explicit value.
 *
 * A value already stored for the model is always listed even when this table
 * excludes it, so a hand-edited or newly-invalidated setting stays visible and
 * can be reset to Auto — that is the recovery path for a profile that is
 * currently sending a value its provider rejects.
 */
export function reasoningEffortOptions(
  binding: string | null | undefined,
  model: string | null | undefined,
  current = "",
  declaredReasoning?: boolean | null,
): ReasoningEffortOption[] {
  if (declaredReasoning === false) return options([], current);
  const fromTables = tableReasoningEffortOptions(binding, model, current);
  // A user who declared the model's reasoning support in Settings overrides
  // the tables: "yes" exposes the cross-gateway levels when the tables know
  // nothing, "no" hides the control (a stored value stays visible so it can
  // still be reset).
  if (declaredReasoning === true && fromTables.length === 0) {
    return options(STD_LEVELS, current);
  }
  return fromTables;
}

function tableReasoningEffortOptions(
  binding: string | null | undefined,
  model: string | null | undefined,
  current: string,
): ReasoningEffortOption[] {
  const provider = canonicalProvider(binding);
  const modelName = norm(model);
  const documented = documentedReasoningEffortLevels(provider, modelName);
  if (documented) return options(documented, current);

  if (isMinimax(provider)) {
    const nativeLevels = nativeMinimaxEffortLevels(provider, modelName);
    if (nativeLevels) {
      return options([...nativeLevels], current);
    }
    if (modelName === "minimax-m3") {
      return options(ADAPTIVE_LEVELS, current);
    }
  }

  if (provider === "gemini" || modelName.includes("gemini")) {
    if (modelName.includes("gemini-3.8")) {
      // Accepts "none" but rejects "minimal" (#2702).
      return options(STD_LEVELS, current);
    }
    if (
      modelName.includes("gemini-3") ||
      modelName.includes("gemini-2.5-pro")
    ) {
      return options(["minimal", ...NON_NONE_STD], current);
    }
    return options(
      modelName.includes("gemini-2.5") ? STD_LEVELS : NON_NONE_STD,
      current,
    );
  }

  if (isAnthropic(provider) || modelName.includes("claude")) {
    // Effort-based families (Opus 4.7 onward) take `thinking: {type:
    // "adaptive"}` and reject enabled+budget_tokens; the older thinking
    // families are the mirror image and 400 on adaptive. Keep the two lists
    // aligned with _EFFORT_BASED_FAMILIES in
    // deeptutor/services/llm/provider_core/anthropic_provider.py.
    if (
      includesAny(modelName, [
        "opus-4-7",
        "opus-4-8",
        "opus-5",
        "sonnet-5",
        "haiku-5",
        "fable-5",
        "mythos-5",
      ])
    ) {
      return options(ADAPTIVE_LEVELS, current);
    }
    return options(
      includesAny(modelName, [
        "claude-3-7",
        "claude-4",
        "claude-sonnet-4",
        "claude-opus-4",
        "claude-haiku-4",
      ])
        ? STD_LEVELS
        : [],
      current,
    );
  }

  if (
    (OPENAI_PROVIDERS.has(provider) ||
      provider === "custom" ||
      provider === "zhipu") &&
    isGlm53(modelName)
  ) {
    // GLM-5.3 always thinks; older GLM families have different controls.
    // https://docs.bigmodel.cn/cn/guide/models/text/glm-5.3
    return options(["low", "high", "max"], current);
  }

  if (provider === "custom") {
    // A user-supplied OpenAI-compatible endpoint may route to any upstream
    // model, so expose the common cross-gateway levels and let Auto handle
    // providers without an explicit control.
    return options(STD_LEVELS, current);
  }

  if (BINARY_THINKING_PROVIDERS.has(provider)) {
    const supported =
      provider === "minimax" ||
      includesAny(modelName, DEEPSEEK_DEFAULT_ON) ||
      includesAny(modelName, QWEN_THINKING);
    return options(supported ? ["minimal", "high"] : [], current);
  }

  if (OPENAI_PROVIDERS.has(provider)) {
    // gpt-5.6-sol does not share the gpt-5 enum: it takes `none` at the bottom
    // instead of `minimal`, and adds `max` above `xhigh`. It has to be matched
    // before the generic branch, and the two lists stay separate because the
    // other gpt-5.6 variants have not been confirmed to accept `max` — this
    // table exists to keep a rejected level off the menu, so a guess here is
    // the same bug in the other direction.
    //
    // Only the API-key `openai`/`azure_openai` bindings reach this; a managed
    // Codex (OAuth) model is driven by the live
    // `codex_supported_reasoning_levels` from the account catalog instead.
    if (modelName.includes("gpt-5.6-sol")) {
      return options([...STD_LEVELS, "xhigh", "max"], current);
    }
    if (includesAny(modelName, ["gpt-5", "codex"])) {
      return options(["minimal", ...NON_NONE_STD, "xhigh"], current);
    }
    if (includesAny(modelName, ["o1", "o3", "o4"])) {
      return options(NON_NONE_STD, current);
    }
  }

  return options([], current);
}

export function reasoningEffortOptionsFromSupportedLevels(
  values: readonly string[],
): ReasoningEffortOption[] {
  const supported = [
    ...new Set(values.map((value) => value.trim()).filter(Boolean)),
  ];
  return options(supported, "");
}

export function setModelReasoningEffort(
  model: { reasoning_effort?: string },
  value: string,
): void {
  const normalized = value.trim();
  if (normalized) {
    model.reasoning_effort = normalized;
  } else {
    delete model.reasoning_effort;
  }
}

/**
 * The catalog fields reasoning-effort validation needs from a model option.
 * Structural so `LLMOption` satisfies it without lib → features imports.
 */
export interface BackendReasoningControl {
  mode: "none" | "toggle" | "levels";
  levels?: string[];
  off_value?: string;
  on_value?: string;
  default_on?: boolean;
}

export interface ReasoningEffortModelOption {
  provider?: string | null;
  model?: string | null;
  reasoning_effort?: string | null;
  supported_reasoning_efforts?: string[] | null;
  enabled_reasoning_efforts?: string[] | null;
  reasoning_control?: BackendReasoningControl | null;
  declared_reasoning?: boolean | null;
}

const R1_TOKEN_RE = /(?:^|[^a-z0-9])r1(?:$|[^a-z0-9])/;

function isQwenInstruct(modelName: string): boolean {
  return modelName.includes("qwen") && modelName.split(/[-_/]/).includes("instruct");
}

function canonicalProvider(provider: string | null | undefined): string {
  const canonical = norm(provider).replaceAll("-", "_");
  return PROVIDER_ALIASES[canonical] ?? canonical;
}

const NONE_CONTROL: ReasoningControlMode = { kind: "none" };

function isMinimaxM3(provider: string, modelName: string): boolean {
  return isMinimax(provider) && modelName === "minimax-m3";
}

function deriveToggleDefaultOn(
  option: ReasoningEffortModelOption,
  provider: string,
  modelName: string,
): boolean {
  const configured = norm(option.reasoning_effort);
  if (configured) return isThinkingEnabled(configured);
  if (isQwenInstruct(modelName)) return false;
  if (provider === "deepseek") return includesAny(modelName, DEEPSEEK_DEFAULT_ON);
  if (provider === "dashscope") return includesAny(modelName, QWEN_THINKING);
  if (provider === "custom" || provider === "siliconflow") {
    return (
      includesAny(modelName, QWEN_THINKING) ||
      includesAny(modelName, DEEPSEEK_DEFAULT_ON) ||
      modelName.includes("deepseek-r1")
    );
  }
  return false;
}

function validOptionValues(items: ReasoningEffortOption[]): string[] {
  return items
    .map((item) => item.value)
    .filter((value) => VALID_REASONING_EFFORTS.has(value));
}

function toLevelsControl(levels: readonly string[]): ReasoningControlMode {
  return levels.length === 0
    ? NONE_CONTROL
    : {
        kind: "levels",
        options: reasoningEffortOptionsFromSupportedLevels(levels),
      };
}

function toToggleControl(
  option: ReasoningEffortModelOption,
  provider: string,
  modelName: string,
  offValue: string,
  onValue = "high",
  defaultOn?: boolean,
): ReasoningControlMode {
  return {
    kind: "toggle",
    offValue,
    onValue,
    defaultOn:
      typeof defaultOn === "boolean"
        ? defaultOn
        : deriveToggleDefaultOn(option, provider, modelName),
  };
}

function tableSupportedReasoningEffortValues(
  option: ReasoningEffortModelOption,
): string[] {
  const offered = Array.isArray(option.supported_reasoning_efforts)
    ? reasoningEffortOptionsFromSupportedLevels(
        option.supported_reasoning_efforts,
      )
    : reasoningEffortOptions(
        option.provider,
        option.model,
        // Deliberately empty: passing the current override would re-add it
        // through the tables' reset-recovery path (#641 review blocker).
        "",
        option.declared_reasoning,
      );
  const nativeLevels = nativeMinimaxEffortLevels(option.provider, option.model);
  return validOptionValues(offered).filter(
    (level) => !nativeLevels || nativeLevels.includes(level),
  );
}

/**
 * The reasoning-effort wire values a selected model supports (#641):
 * 1. Backend-resolved `reasoning_control` (single source of truth) when present;
 * 2. Live catalog `supported_reasoning_efforts` when published as an array;
 * 3. Provider/model tables (honouring `declared_reasoning`), plus binary
 *    toggle vendors resolved via `resolveReasoningControl`, narrowed to
 *    `VALID_REASONING_EFFORTS`.
 *
 * Unlike the tables' own retention rule, a stored/stale value is NEVER
 * re-added to this list — an unsupported level must not be offered, let
 * alone sent to the provider.
 */
export function supportedReasoningEffortValues(
  option: ReasoningEffortModelOption | null | undefined,
): string[] {
  if (!option || option.declared_reasoning === false) return [];
  if (Array.isArray(option.enabled_reasoning_efforts)) {
    const control = resolveReasoningControl(option);
    return control.kind === "levels" ? validOptionValues(control.options) : [];
  }

  if (
    !option.reasoning_control &&
    !Array.isArray(option.supported_reasoning_efforts)
  ) {
    const modelName = norm(option.model);
    if (option.declared_reasoning !== true && isQwenInstruct(modelName)) {
      return [];
    }
    // MiniMax-M3's table filters down to just "none" (adaptive is not a wire
    // value); fall through to the toggle so "high" (= adaptive) validates.
    if (!isMinimaxM3(canonicalProvider(option.provider), modelName)) {
      const fromTables = tableSupportedReasoningEffortValues(option);
      if (fromTables.length > 0) return fromTables;
    }
  }

  return controlValues(resolveReasoningControl(option));
}

function controlValues(control: ReasoningControlMode): string[] {
  if (control.kind === "toggle") {
    return control.offValue === control.onValue
      ? [control.offValue]
      : [control.offValue, control.onValue];
  }
  return control.kind === "levels" ? validOptionValues(control.options) : [];
}

/**
 * The override a turn may actually send for this model: the stored value
 * only when it is in `supportedReasoningEffortValues`, else null (= the
 * configured default / provider default). A null `option` resolves to null
 * — an override that cannot be validated is treated as unsupported.
 */
export function effectiveReasoningEffort(
  option: ReasoningEffortModelOption | null | undefined,
  override: string | null | undefined,
): string | null {
  const normalized = normalizeReasoningEffort(override);
  if (!normalized) return null;
  return supportedReasoningEffortValues(option).includes(normalized)
    ? normalized
    : null;
}

/**
 * Strip `reasoning_effort` from a selection the selected model would reject
 * before the selection is put on the wire (#641).
 *
 * Choice: when `option` is null — options still loading, catalog error, or
 * the profile no longer listed — the override is omitted rather than
 * forwarded. An unvalidatable value is exactly the provider-error case, so
 * the turn safely falls back to the configured default; the persisted
 * conversation selection is left alone for the composer to reconcile once
 * the option resolves.
 */
export function dropUnvalidatedReasoningEffort<
  T extends { reasoning_effort?: string | null },
>(
  selection: T | null,
  option: ReasoningEffortModelOption | null | undefined,
): T | null {
  if (!selection?.reasoning_effort) return selection;
  if (effectiveReasoningEffort(option, selection.reasoning_effort)) {
    return selection;
  }
  const { reasoning_effort: _unvalidated, ...rest } = selection;
  return rest as T;
}

/** Settings and chat must show the same choices before a legacy catalog is edited. */
export function configuredReasoningLevels(model: {
  model: string;
  enabled_reasoning_efforts?: string[];
  codex_supported_reasoning_levels?: string[];
  capabilities?: { reasoning?: boolean | null };
}, binding?: string): string[] {
  return controlValues(resolveReasoningControl({
    model: model.model,
    provider: binding,
    enabled_reasoning_efforts: model.enabled_reasoning_efforts,
    supported_reasoning_efforts: model.codex_supported_reasoning_levels,
    declared_reasoning: model.capabilities?.reasoning,
  }));
}

export type ReasoningControlMode =
  | { kind: "none" }
  | { kind: "toggle"; offValue: string; onValue: string; defaultOn: boolean }
  | { kind: "levels"; options: ReasoningEffortOption[] };

/**
 * Auto-detect the chat composer's reasoning control mode for a selected model:
 * 0. Server-resolved `reasoning_control` (single source of truth).
 * 1. Live catalog `supported_reasoning_efforts` (e.g. Codex OAuth) -> multi-level menu.
 * 2. Known multi-level families (OpenAI GPT-5/o-series, Gemini 2.5/3, Claude 3.7/4+,
 *    GLM-5.3, MiniMax M3.1 Flash) -> multi-level menu.
 * 3. Binary thinking vendors & general/custom fallback -> simple Thinking on/off toggle.
 * 4. Models with no reasoning support -> hidden.
 */
export function resolveReasoningControl(
  option: ReasoningEffortModelOption | null | undefined,
): ReasoningControlMode {
  if (!option || option.declared_reasoning === false) {
    return NONE_CONTROL;
  }

  // Explicit user-selected levels override inferred defaults, but never a
  // published provider capability restriction.
  if (Array.isArray(option.enabled_reasoning_efforts)) {
    const enabled = option.enabled_reasoning_efforts;
    const declared = option.supported_reasoning_efforts;
    const nativeLevels = nativeMinimaxEffortLevels(option.provider, option.model);
    const control = option.reasoning_control;
    const serverLevels = control?.mode === "levels"
      ? control.levels ?? []
      : control?.mode === "toggle"
        ? [control.off_value, control.on_value]
        : undefined;
    if (control?.mode === "none") return NONE_CONTROL;
    return toLevelsControl(
      [...VALID_REASONING_EFFORTS].filter(
        (level) => enabled.includes(level)
          && (!Array.isArray(declared) || declared.includes(level))
          && (!nativeLevels || nativeLevels.includes(level))
          && (!serverLevels || serverLevels.includes(level)),
      ),
    );
  }

  const provider = canonicalProvider(option.provider);
  const modelName = norm(option.model);

  // 0. Server-resolved reasoning_control (single source of truth from /api/settings/llm-options).
  const ctrl = option.reasoning_control;
  if (ctrl) {
    if (ctrl.mode === "none") return NONE_CONTROL;
    if (ctrl.mode === "toggle") {
      return toToggleControl(
        option,
        provider,
        modelName,
        normalizeReasoningEffort(ctrl.off_value) ?? "none",
        normalizeReasoningEffort(ctrl.on_value) ?? "high",
        ctrl.default_on,
      );
    }
    if (ctrl.mode === "levels") {
      return toLevelsControl(
        (ctrl.levels ?? [])
          .map((v) => normalizeReasoningEffort(v))
          .filter((v): v is string => Boolean(v)),
      );
    }
  }

  // 1. Live provider-advertised levels always take precedence (#2732: null means absent).
  if (Array.isArray(option.supported_reasoning_efforts)) {
    return toLevelsControl(tableSupportedReasoningEffortValues(option));
  }

  if (option.declared_reasoning !== true && isQwenInstruct(modelName)) {
    return NONE_CONTROL;
  }

  // MiniMax-M3's settings table is `none`/`adaptive`, but `adaptive` is not a
  // turn wire value; drive it as a toggle whose on value is `high`.
  if (isMinimaxM3(provider, modelName)) {
    return toToggleControl(option, provider, modelName, "none");
  }

  const valid = tableSupportedReasoningEffortValues(option);

  // 2. Known multi-level effort providers and families.
  const isMultiLevelProvider =
    OPENAI_PROVIDERS.has(provider) ||
    provider === "gemini" ||
    isAnthropic(provider) ||
    modelName.includes("gemini") ||
    modelName.includes("claude") ||
    isGlm53(modelName) ||
    Boolean(nativeMinimaxEffortLevels(provider, modelName));

  if (isMultiLevelProvider && valid.length > 0) {
    return toLevelsControl(valid);
  }

  // 3. Binary thinking vendors & general/custom models default to Thinking on/off toggle.
  const minimalOff = isMinimalOffProvider(provider);
  if (
    valid.length > 0 ||
    provider === "custom" ||
    option.declared_reasoning === true ||
    (minimalOff &&
      (provider === "minimax" ||
        R1_TOKEN_RE.test(modelName) ||
        includesAny(modelName, QWEN_THINKING) ||
        includesAny(modelName, TOGGLE_MODEL_HINTS)))
  ) {
    return toToggleControl(
      option,
      provider,
      modelName,
      minimalOff ? "minimal" : "none",
    );
  }

  return NONE_CONTROL;
}
