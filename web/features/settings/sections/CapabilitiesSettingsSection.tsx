"use client";

import { useCallback, useEffect, useId, useRef, useState } from "react";
import { Loader2 } from "lucide-react";
import { useTranslation } from "react-i18next";

import { apiFetch, apiUrl } from "@/lib/api";
import {
  EXTENSION_ENDPOINTS,
  normalizeSettingsExtensionPayload,
  repairTimeoutError,
} from "@/lib/settings-extensions";
import {
  SettingRow,
  SettingSection,
  SettingsPageHeader,
  inputClass,
} from "@/components/settings/shared";
import { useSettings } from "@/features/settings/store/SettingsStore";
import { useModules } from "@/hooks/useModules";

// ── Shape mirrors deeptutor/services/config/capabilities_settings.py ──────

interface SimpleLLMBlock {
  temperature: number;
  max_tokens: number;
}

interface ChatBlock {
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

interface MathVerifyBlock {
  enabled?: boolean;
  capabilities?: string[];
  show_undecidable?: boolean;
  max_formulas_per_message?: number;
  per_formula_timeout_s?: number;
}

const DEFAULT_MATH_VERIFY_CAPABILITIES = [
  "chat",
  "deep_solve",
  "mastery_path",
  "ask_questions",
] as const;

const MATH_VERIFY_CAPABILITY_OPTIONS: ReadonlyArray<{
  value: string;
  labelKey: string;
}> = [
  { value: "chat", labelKey: "Chat" },
  { value: "deep_solve", labelKey: "Deep Solve" },
  { value: "mastery_path", labelKey: "Guided Learning" },
  { value: "ask_questions", labelKey: "Ask Questions" },
  { value: "deep_research", labelKey: "Deep Research" },
  { value: "immersive_reading", labelKey: "Immersive Reading" },
];

interface CapabilitiesSettingsDTO {
  chat: ChatBlock;
  solve: SimpleLLMBlock & SolveExtras;
  research: SimpleLLMBlock & ResearchExtras;
  question: SimpleLLMBlock & QuestionExtras;
  co_writer: SimpleLLMBlock;
  vision_solver: SimpleLLMBlock;
  math_animator: SimpleLLMBlock & { repair_timeout?: number | string };
  visualize: SimpleLLMBlock;
  math_verify?: MathVerifyBlock;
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

export default function CapabilitiesSettingsPage() {
  const { t } = useTranslation();
  const { modules } = useModules();
  const mathVerifyMod = Array.isArray(modules)
    ? modules.find((m) => m.id === "math-verify")
    : undefined;
  const showMathVerifySection =
    !mathVerifyMod || (mathVerifyMod.installed && mathVerifyMod.enabled);
  const { registerExtension, pendingExtensionPayload, draftRevision } =
    useSettings();
  const [settings, setSettings] = useState<CapabilitiesSettingsDTO | null>(
    null,
  );
  const [serverSnapshot, setServerSnapshot] =
    useState<CapabilitiesSettingsDTO | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const res = await apiFetch(apiUrl(EXTENSION_ENDPOINTS.capabilities));
      if (!res.ok) {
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
        setLoadError(
          t(
            "The backend returned an unexpected payload for /api/capabilities/settings. Restart the backend to pick up the latest schema.",
          ),
        );
        return;
      }
      const pending = pendingExtensionPayload("capabilities") as
        CapabilitiesSettingsDTO | undefined;
      setSettings(pending ?? data);
      setServerSnapshot(data);
      setLoadError(null);
    } catch (err) {
      setLoadError(
        err instanceof Error
          ? err.message
          : t("Failed to load capability settings."),
      );
    }
  }, [pendingExtensionPayload, t]);

  useEffect(() => {
    const timer = window.setTimeout(() => {
      void load();
    }, 0);
    return () => window.clearTimeout(timer);
    // Re-read when a draft is discarded so the page drops its stale copy.
  }, [draftRevision, load]);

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
      body: JSON.stringify(
        normalizeSettingsExtensionPayload("capabilities", current),
      ),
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
    registerExtension("capabilities", { dirty, save, payload: settings });
    return () => registerExtension("capabilities", null);
  }, [dirty, save, settings, registerExtension]);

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
    K extends
      "solve" | "co_writer" | "vision_solver" | "math_animator" | "visualize",
  >(cap: K, value: Partial<CapabilitiesSettingsDTO[K]>) {
    if (!settings) return;
    setSettings({ ...settings, [cap]: { ...settings[cap], ...value } });
  }

  function patchSolveExtras(value: Partial<SolveExtras>) {
    if (!settings) return;
    setSettings({ ...settings, solve: { ...settings.solve, ...value } });
  }

  function patchMathVerify(value: Partial<MathVerifyBlock>) {
    if (!settings) return;
    setSettings({
      ...settings,
      math_verify: {
        ...(settings.math_verify ?? {}),
        ...value,
      },
    });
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

  if (loadError) {
    return (
      <div className="grid h-[60vh] place-items-center px-6">
        <div className="max-w-xl rounded-lg border border-[var(--border)] bg-[var(--background)] p-4 text-[13px] text-[var(--muted-foreground)]">
          <div className="mb-2 font-medium text-[var(--foreground)]">
            {t("Couldn't load capability settings")}
          </div>
          <div>{loadError}</div>
          <button
            type="button"
            onClick={() => void load()}
            className="mt-3 rounded-md border border-[var(--border)] bg-[var(--card)] px-3 py-1 text-[12px] hover:bg-[var(--muted)]"
          >
            {t("Retry")}
          </button>
        </div>
      </div>
    );
  }

  if (!settings) {
    return (
      <div className="grid h-[60vh] place-items-center text-[13px] text-[var(--muted-foreground)]">
        <Loader2 className="h-4 w-4 animate-spin" />
      </div>
    );
  }

  return (
    <div data-tour="tour-capabilities">
      <SettingsPageHeader
        title={t("Capabilities")}
        description={t("Per-capability LLM parameters and runtime knobs.")}
      />

      <SettingSection
        title={t("Chat")}
        description={t(
          "Exploring agent loop followed by a respond stage. Stage budgets cap max_tokens per LLM round.",
        )}
      >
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

      <SettingSection
        title={t("Solve")}
        description={t(
          "Deep solve runs as one agent loop with a plan / finish-step / replan spine.",
        )}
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
      </SettingSection>

      <SettingSection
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
      </SettingSection>

      <SettingSection
        title={t("Research")}
        description={t(
          "Deep research pipeline. Iteration count is controlled per request via the depth selector (quick / standard / deep / manual) in the chat input, not here.",
        )}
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
      </SettingSection>

      <SettingSection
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
          onChange={(value) =>
            patchSimple("math_animator", { repair_timeout: value })
          }
        />
      </SettingSection>

      <SettingSection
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
      </SettingSection>

      <SettingSection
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
      </SettingSection>

      {showMathVerifySection && (
        <SettingSection
          title={t("mathVerify.settings.title")}
          description={t("mathVerify.settings.description")}
        >
          <ToggleRow
            label={t("mathVerify.settings.enabled")}
            help={t("mathVerify.settings.enabledHelp")}
            value={settings.math_verify?.enabled ?? false}
            onChange={(enabled) => patchMathVerify({ enabled })}
          />
          <SettingRow
            title={t("mathVerify.settings.capabilities")}
            description={t("mathVerify.settings.capabilitiesHelp")}
            control={
              <div className="flex max-w-md flex-wrap justify-end gap-1.5">
                {MATH_VERIFY_CAPABILITY_OPTIONS.map((opt) => {
                  const activeCaps =
                    settings.math_verify?.capabilities ??
                    Array.from(DEFAULT_MATH_VERIFY_CAPABILITIES);
                  const checked = activeCaps.includes(opt.value);
                  return (
                    <button
                      key={opt.value}
                      type="button"
                      aria-pressed={checked}
                      onClick={() => {
                        const next = checked
                          ? activeCaps.filter((c) => c !== opt.value)
                          : [...activeCaps, opt.value];
                        patchMathVerify({ capabilities: next });
                      }}
                      className={
                        "rounded-full border px-2.5 py-1 text-xs transition-colors " +
                        (checked
                          ? "border-[var(--primary)] bg-[var(--primary)]/10 font-medium text-[var(--foreground)]"
                          : "border-[var(--border)] bg-transparent text-[var(--muted-foreground)] hover:text-[var(--foreground)]")
                      }
                    >
                      {t(opt.labelKey)}
                    </button>
                  );
                })}
              </div>
            }
          />
          <ToggleRow
            label={t("mathVerify.settings.showUndecidable")}
            help={t("mathVerify.settings.showUndecidableHelp")}
            value={settings.math_verify?.show_undecidable ?? false}
            onChange={(show_undecidable) =>
              patchMathVerify({ show_undecidable })
            }
          />
          <NumberRow
            label={t("mathVerify.settings.maxFormulas")}
            help={t("mathVerify.settings.maxFormulasHelp")}
            value={settings.math_verify?.max_formulas_per_message ?? 50}
            onChange={(max_formulas_per_message) =>
              patchMathVerify({ max_formulas_per_message })
            }
            min={1}
            max={200}
            step={1}
          />
          <NumberRow
            label={t("mathVerify.settings.perFormulaTimeout")}
            help={t("mathVerify.settings.perFormulaTimeoutHelp")}
            value={settings.math_verify?.per_formula_timeout_s ?? 2}
            onChange={(per_formula_timeout_s) =>
              patchMathVerify({ per_formula_timeout_s })
            }
            min={0.5}
            max={10}
            step={0.5}
            isFloat
          />
        </SettingSection>
      )}
    </div>
  );
}

// ── Field components (mirrors memory page) ─────────────────────────────

interface NumberRowProps {
  label: string;
  help?: string;
  value: number;
  onChange: (n: number) => void;
  min?: number;
  max?: number;
  step?: number;
  isFloat?: boolean;
}

function RepairTimeoutRow({
  value,
  onChange,
}: {
  value: number | string;
  onChange: (value: number | string) => void;
}) {
  const { t } = useTranslation();
  const id = useId();
  const input = useRef<HTMLInputElement>(null);
  useEffect(() => {
    if (new URLSearchParams(window.location.search).get("focus") !== "repair-timeout") return;
    input.current?.focus();
    input.current?.scrollIntoView?.({ block: "center" });
  }, []);
  const [showError, setShowError] = useState(() => !!repairTimeoutError(value));
  const error = repairTimeoutError(value);
  const invalid = showError && !!error;
  return (
    <SettingRow
      title={t("Code repair timeout per attempt (seconds)")}
      description={t(
        "Each code repair is timed separately, even while the model is responding. Default: 180 seconds; range: 1–3600. Applies to subsequent render attempts.",
      )}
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
            <p
              id={`${id}-error`}
              role="alert"
              className="mt-2 text-xs text-[var(--destructive)]"
            >
              {t(error)}
            </p>
          )}
        </div>
      }
    />
  );
}

function NumberRow({
  label,
  help,
  value,
  onChange,
  min,
  max,
  step = 1,
  isFloat = false,
}: NumberRowProps) {
  const descriptionId = useId();
  return (
    <SettingRow
      title={label}
      description={help}
      descriptionId={descriptionId}
      control={
        <div className="w-32 max-w-full">
          <input
            type="number"
            aria-label={label}
            aria-describedby={help ? descriptionId : undefined}
            value={value}
            min={min}
            max={max}
            step={step}
            onChange={(e) => {
              const n = e.target.valueAsNumber;
              if (Number.isFinite(n)) onChange(isFloat ? n : Math.trunc(n));
            }}
            className={`${inputClass} text-right tabular-nums`}
          />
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
      control={
        <button
          type="button"
          role="switch"
          aria-checked={value}
          onClick={() => onChange(!value)}
          className={
            "relative inline-flex h-5 w-9 items-center rounded-full transition " +
            (value ? "bg-[var(--primary)]" : "bg-[var(--muted)]")
          }
        >
          <span
            className={
              "inline-block h-4 w-4 transform rounded-full bg-white shadow transition " +
              (value ? "translate-x-4" : "translate-x-0.5")
            }
          />
        </button>
      }
    />
  );
}
