"use client";

import { useCallback, useEffect, useId, useRef, useState } from "react";
import { Loader2 } from "lucide-react";
import { useTranslation } from "react-i18next";

import { apiFetch, apiUrl } from "@/lib/api";
import {
  EXTENSION_ENDPOINTS,
  contextWindowError,
  normalizeSettingsExtensionPayload,
  repairTimeoutError,
} from "@/lib/settings-extensions";
import { NumberRow } from "@/components/settings/NumberRow";
import {
  FoldedSection,
  SettingGroup,
  SettingRow,
  SettingSection,
  inputClass,
} from "@/components/settings/shared";
import { Toggle } from "@/components/settings/Toggle";
import { useSettingsAccess } from "@/features/settings/navigation/SettingsAccessProvider";
import { useSettings } from "@/features/settings/store/SettingsStore";

// ── Shape mirrors deeptutor/services/config/capabilities_settings.py ──────

interface SimpleLLMBlock {
  temperature: number;
  max_tokens: number;
}

interface ChatBlock {
  context_window?: number | string;
  temperature: number;
  max_rounds: number;
  stage_budgets: {
    exploring: number;
    responding: number;
  };
}

interface ResearchExtras {
  researching: {
    note_agent_mode: string;
    tool_timeout: number;
    tool_max_retries: number;
    paper_search_years_limit: number;
  };
}

interface QuestionExtras {
  exploring: {
    max_iterations: number;
    tool_summarizer: {
      enabled: boolean;
      max_tokens: number;
    };
  };
}

interface SolveExtras {
  max_rounds: number;
  max_replans: number;
}

interface CapabilitiesSettingsDTO {
  chat: ChatBlock;
  solve: SimpleLLMBlock & SolveExtras;
  research: SimpleLLMBlock & ResearchExtras;
  question: SimpleLLMBlock & QuestionExtras;
  co_writer: SimpleLLMBlock;
  vision_solver: SimpleLLMBlock;
  math_animator: SimpleLLMBlock & { repair_timeout?: number | string };
  visualize: SimpleLLMBlock;
}

function isValidCapabilitiesDTO(
  value: unknown,
): value is CapabilitiesSettingsDTO {
  if (!value || typeof value !== "object") return false;
  const v = value as Record<string, unknown>;
  const chat = v.chat as Record<string, unknown> | undefined;
  const solve = v.solve as Record<string, unknown> | undefined;
  return (
    !!chat &&
    typeof chat.temperature === "number" &&
    typeof chat.max_rounds === "number" &&
    !!chat.stage_budgets &&
    !!solve &&
    typeof solve.max_rounds === "number" &&
    typeof solve.max_replans === "number" &&
    !!v.research &&
    !!v.question &&
    !!v.visualize
  );
}

/** Set by links that lead to one field here, such as a failed animation's. */
const focusesRepairTimeout = () =>
  new URLSearchParams(window.location.search).get("focus") === "repair-timeout";

/**
 * Chat limits, then the parameters of each feature, folded.
 *
 * One form over one endpoint. `children` are the page's other sections: they sit
 * between the two, and stay usable when these settings cannot be loaded.
 */
export default function CapabilitySettings({ children }: { children?: React.ReactNode }) {
  const { t } = useTranslation();
  const { hideAdminOnly } = useSettingsAccess();
  const { registerExtension, pendingExtensionPayload, draftRevision } =
    useSettings();
  const [settings, setSettings] = useState<CapabilitiesSettingsDTO | null>(
    null,
  );
  const [serverSnapshot, setServerSnapshot] =
    useState<CapabilitiesSettingsDTO | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [unavailable, setUnavailable] = useState(false);

  const load = useCallback(async () => {
    if (hideAdminOnly) return;
    try {
      const res = await apiFetch(apiUrl(EXTENSION_ENDPOINTS.capabilities));
      if (res.status === 403) {
        setUnavailable(true);
        setSettings(null);
        setServerSnapshot(null);
        setLoadError(null);
        return;
      }
      if (!res.ok) {
        setUnavailable(false);
        setLoadError(
          t(
            "Failed to load capability settings (HTTP {{status}}). Make sure the backend is running the latest build — the /api/capabilities/settings endpoint was added in this release.",
            { status: res.status },
          ),
        );
        return;
      }
      const data: unknown = await res.json();
      if (!isValidCapabilitiesDTO(data)) {
        setUnavailable(false);
        setLoadError(
          t(
            "The backend returned an unexpected payload for /api/capabilities/settings. Restart the backend to pick up the latest schema.",
          ),
        );
        return;
      }
      const pending = pendingExtensionPayload("capabilities") as
        | CapabilitiesSettingsDTO
        | undefined;
      setUnavailable(false);
      setSettings(pending ?? data);
      setServerSnapshot(data);
      setLoadError(null);
    } catch (err) {
      setUnavailable(false);
      setLoadError(
        err instanceof Error
          ? err.message
          : t("Failed to load capability settings."),
      );
    }
  }, [hideAdminOnly, pendingExtensionPayload, t]);

  useEffect(() => {
    if (hideAdminOnly) return;
    const timer = window.setTimeout(() => {
      void load();
    }, 0);
    return () => window.clearTimeout(timer);
    // Re-read when a draft is discarded so the page drops its stale copy.
  }, [draftRevision, hideAdminOnly, load]);

  const dirty =
    !!settings &&
    !!serverSnapshot &&
    JSON.stringify(settings) !== JSON.stringify(serverSnapshot);

  const settingsRef = useRef(settings);
  useEffect(() => {
    settingsRef.current = settings;
  }, [settings]);
  const save = useCallback(async () => {
    const current = settingsRef.current;
    if (!current) return;
    const res = await apiFetch(apiUrl(EXTENSION_ENDPOINTS.capabilities), {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(normalizeSettingsExtensionPayload("capabilities", current)),
    });
    if (!res.ok) {
      throw new Error(
        t("Failed to save capability settings (HTTP {{status}})", {
          status: res.status,
        }),
      );
    }
    const data: unknown = await res.json();
    if (!isValidCapabilitiesDTO(data)) {
      throw new Error(t("Backend returned an unexpected payload after save."));
    }
    setSettings(data);
    setServerSnapshot(data);
  }, [t]);

  useEffect(() => {
    if (hideAdminOnly || unavailable) return;
    registerExtension("capabilities", { dirty, save, payload: settings });
    return () => registerExtension("capabilities", null);
  }, [dirty, hideAdminOnly, save, settings, registerExtension, unavailable]);

  function patchChat<K extends keyof ChatBlock>(key: K, value: ChatBlock[K]) {
    if (!settings) return;
    setSettings({ ...settings, chat: { ...settings.chat, [key]: value } });
  }

  function patchStageBudget(
    stage: keyof ChatBlock["stage_budgets"],
    value: number,
  ) {
    if (!settings) return;
    setSettings({
      ...settings,
      chat: {
        ...settings.chat,
        stage_budgets: { ...settings.chat.stage_budgets, [stage]: value },
      },
    });
  }

  function patchSimple<
    K extends "solve" | "co_writer" | "vision_solver" | "math_animator" | "visualize",
  >(
    cap: K,
    value: Partial<CapabilitiesSettingsDTO[K]>,
  ) {
    if (!settings) return;
    setSettings({ ...settings, [cap]: { ...settings[cap], ...value } });
  }

  function patchSolveExtras(value: Partial<SolveExtras>) {
    if (!settings) return;
    setSettings({ ...settings, solve: { ...settings.solve, ...value } });
  }

  function patchResearch(value: Partial<SimpleLLMBlock>) {
    if (!settings) return;
    setSettings({ ...settings, research: { ...settings.research, ...value } });
  }

  function patchResearching(value: Partial<ResearchExtras["researching"]>) {
    if (!settings) return;
    setSettings({
      ...settings,
      research: {
        ...settings.research,
        researching: { ...settings.research.researching, ...value },
      },
    });
  }

  function patchQuestion(value: Partial<SimpleLLMBlock>) {
    if (!settings) return;
    setSettings({ ...settings, question: { ...settings.question, ...value } });
  }

  function patchExploring(value: Partial<QuestionExtras["exploring"]>) {
    if (!settings) return;
    setSettings({
      ...settings,
      question: {
        ...settings.question,
        exploring: { ...settings.question.exploring, ...value },
      },
    });
  }

  function patchExploringSummarizer(
    value: Partial<QuestionExtras["exploring"]["tool_summarizer"]>,
  ) {
    if (!settings) return;
    setSettings({
      ...settings,
      question: {
        ...settings.question,
        exploring: {
          ...settings.question.exploring,
          tool_summarizer: {
            ...settings.question.exploring.tool_summarizer,
            ...value,
          },
        },
      },
    });
  }

  if (hideAdminOnly || unavailable) return <>{children}</>;

  if (loadError)
    return (
      <>
        <div
          role="alert"
          className="mb-4 rounded-xl border border-[var(--border)] p-4 text-[13px] text-[var(--muted-foreground)]"
        >
          <div className="mb-1 font-medium text-[var(--foreground)]">
            {t("Couldn't load capability settings")}
          </div>
          <div>{loadError}</div>
          <button
            type="button"
            onClick={() => void load()}
            className="mt-3 rounded-lg border border-[var(--border)] px-3 py-1.5 text-[13px] outline-none hover:bg-[var(--accent)] focus-visible:ring-2 focus-visible:ring-[var(--ring)]"
          >
            {t("Retry")}
          </button>
        </div>
        {children}
      </>
    );

  if (!settings)
    return (
      <>
        <div
          aria-busy="true"
          className="mb-4 grid h-40 place-items-center text-[var(--muted-foreground)]"
        >
          <Loader2 className="h-4 w-4 animate-spin" />
        </div>
        {children}
      </>
    );

  return (
    <>
      <SettingSection
        title={t("Chat")}
        description={t("settings.modelConfig.chatHint")}
      >
        <ContextWindowRow
          value={settings.chat.context_window ?? 131072}
          onChange={(value) => patchChat("context_window", value)}
        />
        <NumberRow
          label={t("Temperature")}
          help={t("Sampling temperature shared across every chat stage.")}
          value={settings.chat.temperature}
          onChange={(n) => patchChat("temperature", n)}
          min={0}
          max={2}
          step={0.05}
          isFloat
        />
        <NumberRow
          label={t("Max rounds")}
          help={t(
            "Hard cap on exploring-loop LLM rounds per turn. A round without tool calls ends the loop early.",
          )}
          value={settings.chat.max_rounds}
          onChange={(n) => patchChat("max_rounds", n)}
          min={1}
          max={50}
        />
        <NumberRow
          label={t("Exploring (max tokens)")}
          help={t("Budget per exploring-loop round (notes + tool calls).")}
          value={settings.chat.stage_budgets.exploring}
          onChange={(n) => patchStageBudget("exploring", n)}
          min={256}
          max={200000}
          step={100}
        />
        <NumberRow
          label={t("Responding (max tokens)")}
          help={t("Budget for the final user-facing response.")}
          value={settings.chat.stage_budgets.responding}
          onChange={(n) => patchStageBudget("responding", n)}
          min={256}
          max={200000}
          step={100}
        />
      </SettingSection>
      {children}
      <FoldedSection
        title={t("settings.modelConfig.features")}
        description={t("settings.modelConfig.featuresHint")}
        defaultOpen={focusesRepairTimeout()}
      >
        <SettingGroup
          title={t("Solve")}
          description={t("Deep solve runs as one agent loop with a plan / finish-step / replan spine.")}
        >
          <NumberRow
            label={t("Temperature")}
            value={settings.solve.temperature}
            onChange={(n) => patchSimple("solve", { temperature: n })}
            min={0}
            max={2}
            step={0.05}
            isFloat
          />
          <NumberRow
            label={t("Max tokens")}
            value={settings.solve.max_tokens}
            onChange={(n) => patchSimple("solve", { max_tokens: n })}
            min={256}
            max={200000}
            step={100}
          />
          <NumberRow
            label={t("Max rounds")}
            help={t(
              "Total LLM-round budget for one solve turn (plan, tool calls and finishing all count).",
            )}
            value={settings.solve.max_rounds}
            onChange={(n) => patchSolveExtras({ max_rounds: n })}
            min={1}
            max={50}
          />
          <NumberRow
            label={t("Max replans")}
            help={t(
              "How many times the planner may revise the plan within one turn.",
            )}
            value={settings.solve.max_replans}
            onChange={(n) => patchSolveExtras({ max_replans: n })}
            min={0}
            max={10}
          />
        </SettingGroup>
        <SettingGroup
          title={t("Question")}
          description={t("Deep question (quiz) generation pipeline.")}
        >
          <NumberRow
            label={t("Temperature")}
            value={settings.question.temperature}
            onChange={(n) => patchQuestion({ temperature: n })}
            min={0}
            max={2}
            step={0.05}
            isFloat
          />
          <NumberRow
            label={t("Max tokens")}
            value={settings.question.max_tokens}
            onChange={(n) => patchQuestion({ max_tokens: n })}
            min={256}
            max={200000}
            step={100}
          />
          <NumberRow
            label={t("Explore max iterations")}
            help={t("Cap on the explore loop before planning.")}
            value={settings.question.exploring.max_iterations}
            onChange={(n) => patchExploring({ max_iterations: n })}
            min={1}
            max={50}
          />
          <ToggleRow
            label={t("Tool summarizer enabled")}
            help={t("Summarize long tool outputs to keep the prompt budget low.")}
            value={settings.question.exploring.tool_summarizer.enabled}
            onChange={(v) => patchExploringSummarizer({ enabled: v })}
          />
          <NumberRow
            label={t("Tool summarizer (max tokens)")}
            value={settings.question.exploring.tool_summarizer.max_tokens}
            onChange={(n) => patchExploringSummarizer({ max_tokens: n })}
            min={128}
            max={200000}
            step={100}
          />
        </SettingGroup>
        <SettingGroup
          title={t("Research")}
          description={t("Deep research pipeline. Iteration count is controlled per request via the depth selector (quick / standard / deep / manual) in the chat input, not here.")}
        >
          <NumberRow
            label={t("Temperature")}
            value={settings.research.temperature}
            onChange={(n) => patchResearch({ temperature: n })}
            min={0}
            max={2}
            step={0.05}
            isFloat
          />
          <NumberRow
            label={t("Max tokens")}
            value={settings.research.max_tokens}
            onChange={(n) => patchResearch({ max_tokens: n })}
            min={256}
            max={200000}
            step={100}
          />
          <NumberRow
            label={t("Tool timeout (s)")}
            help={t("Per-tool wall-clock timeout for the researching phase.")}
            value={settings.research.researching.tool_timeout}
            onChange={(n) => patchResearching({ tool_timeout: n })}
            min={1}
            max={600}
          />
          <NumberRow
            label={t("Tool max retries")}
            value={settings.research.researching.tool_max_retries}
            onChange={(n) => patchResearching({ tool_max_retries: n })}
            min={0}
            max={10}
          />
          <NumberRow
            label={t("Paper search years limit")}
            help={t("How far back paper search will scan.")}
            value={settings.research.researching.paper_search_years_limit}
            onChange={(n) => patchResearching({ paper_search_years_limit: n })}
            min={1}
            max={50}
          />
        </SettingGroup>
        <SettingGroup
          title={t("Math animator")}
          description={t("Manim animation / image generation pipeline.")}
        >
          <NumberRow
            label={t("Temperature")}
            value={settings.math_animator.temperature}
            onChange={(n) => patchSimple("math_animator", { temperature: n })}
            min={0}
            max={2}
            step={0.05}
            isFloat
          />
          <NumberRow
            label={t("Max tokens")}
            value={settings.math_animator.max_tokens}
            onChange={(n) => patchSimple("math_animator", { max_tokens: n })}
            min={256}
            max={200000}
            step={100}
          />
          <RepairTimeoutRow
            value={settings.math_animator.repair_timeout ?? 180}
            onChange={(value) => patchSimple("math_animator", { repair_timeout: value })}
          />
        </SettingGroup>
        <SettingGroup
          title={t("Visualize")}
          description={t("SVG / chart / diagram generation loop.")}
        >
          <NumberRow
            label={t("Temperature")}
            value={settings.visualize.temperature}
            onChange={(n) => patchSimple("visualize", { temperature: n })}
            min={0}
            max={2}
            step={0.05}
            isFloat
          />
          <NumberRow
            label={t("Max tokens")}
            help={t(
              "A reasoning model can spend most of this on internal reasoning; raise it if a canvas comes back empty.",
            )}
            value={settings.visualize.max_tokens}
            onChange={(n) => patchSimple("visualize", { max_tokens: n })}
            min={256}
            max={200000}
            step={100}
          />
        </SettingGroup>
        <SettingGroup
          title={t("Co-writer")}
          description={t("Selection edit / inline rewrite agent.")}
        >
          <NumberRow
            label={t("Temperature")}
            value={settings.co_writer.temperature}
            onChange={(n) => patchSimple("co_writer", { temperature: n })}
            min={0}
            max={2}
            step={0.05}
            isFloat
          />
          <NumberRow
            label={t("Max tokens")}
            value={settings.co_writer.max_tokens}
            onChange={(n) => patchSimple("co_writer", { max_tokens: n })}
            min={256}
            max={200000}
            step={100}
          />
        </SettingGroup>
      </FoldedSection>
    </>
  );
}

// ── Field components ───────────────────────────────────────────────────

function ContextWindowRow({ value, onChange }: {
  value: number | string;
  onChange: (value: number | string) => void;
}) {
  const { t } = useTranslation();
  const id = useId();
  const error = contextWindowError(value);
  return (
    <SettingRow
      title={t("settings.globalContext.label")}
      description={t("settings.globalContext.hint")}
      descriptionId={`${id}-help`}
      control={
        <div className="w-36 max-w-full">
          <input
            type="text"
            inputMode="numeric"
            aria-label={t("settings.globalContext.label")}
            aria-describedby={`${id}-help${error ? ` ${id}-error` : ""}`}
            aria-invalid={!!error}
            value={value}
            onChange={(event) => onChange(event.target.value)}
            onBlur={() => {
              if (!error && typeof value === "string") onChange(Number(value));
            }}
            className={`${inputClass} text-right tabular-nums`}
          />
          {error && (
            <p id={`${id}-error`} role="alert" className="mt-2 text-xs text-[var(--destructive)]">
              {t(error)}
            </p>
          )}
        </div>
      }
    />
  );
}

function RepairTimeoutRow({ value, onChange }: {
  value: number | string;
  onChange: (value: number | string) => void;
}) {
  const { t } = useTranslation();
  const id = useId();
  const input = useRef<HTMLInputElement>(null);
  useEffect(() => {
    if (!focusesRepairTimeout()) return;
    input.current?.focus();
    input.current?.scrollIntoView?.({ block: "center" });
  }, []);
  const [showError, setShowError] = useState(() => !!repairTimeoutError(value));
  const error = repairTimeoutError(value);
  const invalid = showError && !!error;
  return (
    <SettingRow
      title={t("Code repair timeout per attempt (seconds)")}
      description={t("Each code repair is timed separately, even while the model is responding. Default: 180 seconds; range: 1–3600. Applies to subsequent render attempts.")}
      descriptionId={`${id}-help`}
      control={
        <div className="w-32 max-w-full">
          <input
            type="number"
            ref={input}
            aria-label={t("Code repair timeout per attempt (seconds)")}
            aria-describedby={`${id}-help${invalid ? ` ${id}-error` : ""}`}
            aria-invalid={invalid || undefined}
            value={value}
            min={1}
            max={3600}
            step={1}
            onChange={(event) => {
              setShowError(false);
              onChange(event.target.value);
            }}
            onBlur={() => {
              setShowError(true);
              if (!error && typeof value === "string") onChange(Number(value));
            }}
            className={`${inputClass} text-right tabular-nums`}
          />
          {invalid && error && (
            <p id={`${id}-error`} role="alert" className="mt-2 text-xs text-[var(--destructive)]">
              {t(error)}
            </p>
          )}
        </div>
      }
    />
  );
}

interface ToggleRowProps {
  label: string;
  help?: string;
  value: boolean;
  onChange: (v: boolean) => void;
}

function ToggleRow({ label, help, value, onChange }: ToggleRowProps) {
  return (
    <SettingRow
      title={label}
      description={help}
      control={<Toggle checked={value} onChange={onChange} />}
    />
  );
}
