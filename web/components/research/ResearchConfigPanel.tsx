"use client";

import { memo, useId, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import type {
  DeepResearchFormConfig,
  ResearchDepth,
  ResearchMode,
} from "@/lib/research-types";
import { LOW_ROUND_PRESETS, summarizeResearchConfig } from "@/lib/research-types";
import {
  CollapsibleConfigSection,
  INPUT_CLS,
} from "@/components/chat/home/composer-field";

interface ResearchConfigPanelProps {
  value: DeepResearchFormConfig;
  errors: Record<string, string>;
  /**
   * When provided, the panel is wrapped in a `CollapsibleConfigSection`.
   * Omit both to render bare for the chat Activity panel.
   */
  collapsed?: boolean;
  onChange: (next: DeepResearchFormConfig) => void;
  onToggleCollapsed?: () => void;
}

// Note: `label` values are i18n keys resolved via `t(...)` at render time so
// the dropdown options match the active UI language.
const MODE_OPTIONS: Array<{ value: Exclude<ResearchMode, "">; label: string }> =
  [
    { value: "notes", label: "Study Notes" },
    { value: "report", label: "Report" },
    { value: "comparison", label: "Comparison" },
    { value: "learning_path", label: "Learning Path" },
  ];

const DEPTH_OPTIONS: Array<{
  value: Exclude<ResearchDepth, "">;
  label: string;
}> = [
  { value: "quick", label: "Quick" },
  { value: "standard", label: "Standard" },
  { value: "deep", label: "Deep" },
  { value: "manual", label: "Manual" },
];

function RequiredSelect({
  label,
  value,
  missing,
  hintId,
  onChange,
  children,
}: {
  label: string;
  value: string;
  missing: boolean;
  hintId?: string;
  onChange: (value: string) => void;
  children: ReactNode;
}) {
  const { t } = useTranslation();
  const id = useId();
  return (
    <div className="flex min-w-[130px] flex-1 flex-col">
      <div className="mb-0.5 flex items-baseline justify-between gap-2 text-[10px] font-medium">
        <label htmlFor={id} className="text-[var(--muted-foreground)]">
          {label}
        </label>
        {missing ? (
          <span id={`${id}-error`} className="text-[var(--destructive)]">
            {t("Required")}
          </span>
        ) : null}
      </div>
      <select
        id={id}
        value={value}
        required
        aria-invalid={missing || undefined}
        aria-describedby={missing ? `${id}-error` : hintId}
        onChange={(e) => onChange(e.target.value)}
        className={`${INPUT_CLS} w-full focus-visible:border-[var(--ring)]`}
      >
        {children}
      </select>
    </div>
  );
}

const TRACK_COLOR =
  "color-mix(in srgb, var(--muted-foreground) 80%, transparent)";

function NumberSlider({
  label,
  hint,
  value,
  min,
  max,
  onChange,
}: {
  label: string;
  hint: string;
  value: number;
  min: number;
  max: number;
  onChange: (n: number) => void;
}) {
  const id = useId();
  const filled = `${((value - min) / (max - min)) * 100}%`;
  return (
    <div>
      <div className="flex items-baseline justify-between gap-2 text-[11px]">
        <label htmlFor={id} className="text-[var(--muted-foreground)]">
          {label}
        </label>
        {/* The slider announces its own value. */}
        <span
          aria-hidden="true"
          className="font-semibold tabular-nums text-[var(--foreground)]"
        >
          {value}
        </span>
      </div>
      <div className="flex items-center gap-2 text-[10px] tabular-nums text-[var(--muted-foreground)]">
        <span aria-hidden="true">{min}</span>
        {/* The input is taller than the line it draws, so the whole row is
            draggable while the track stays thin. */}
        <input
          id={id}
          type="range"
          min={min}
          max={max}
          step={1}
          value={value}
          aria-describedby={`${id}-hint`}
          onChange={(e) => onChange(Number(e.target.value))}
          style={{
            background: `linear-gradient(to right, var(--primary) ${filled}, ${TRACK_COLOR} ${filled}) center / 100% 4px no-repeat`,
          }}
          className="h-5 min-w-0 flex-1 cursor-pointer appearance-none rounded-full [&::-moz-range-thumb]:h-3.5 [&::-moz-range-thumb]:w-3.5 [&::-moz-range-thumb]:rounded-full [&::-moz-range-thumb]:border-0 [&::-moz-range-thumb]:bg-[var(--primary)] [&::-moz-range-track]:bg-transparent [&::-webkit-slider-thumb]:h-3.5 [&::-webkit-slider-thumb]:w-3.5 [&::-webkit-slider-thumb]:appearance-none [&::-webkit-slider-thumb]:rounded-full [&::-webkit-slider-thumb]:bg-[var(--primary)]"
        />
        <span aria-hidden="true">{max}</span>
      </div>
      <p
        id={`${id}-hint`}
        className="text-[10px] leading-4 text-[var(--muted-foreground)]"
      >
        {hint}
      </p>
    </div>
  );
}

export default memo(function ResearchConfigPanel({
  value,
  errors,
  collapsed,
  onChange,
  onToggleCollapsed,
}: ResearchConfigPanelProps) {
  const { t } = useTranslation();
  const roundsHintId = useId();
  const presetRounds = LOW_ROUND_PRESETS[value.depth];
  const update = <K extends keyof DeepResearchFormConfig>(
    key: K,
    next: DeepResearchFormConfig[K],
  ) => onChange({ ...value, [key]: next });

  const rawSummary = summarizeResearchConfig(value, t);
  const summary =
    rawSummary === t("Incomplete settings") ? undefined : rawSummary;

  const body = (
    <>
      <div className="flex flex-wrap items-end gap-x-3 gap-y-2">
        <RequiredSelect
          label={t("Mode")}
          value={value.mode}
          missing={Boolean(errors.mode)}
          onChange={(next) => update("mode", next as ResearchMode)}
        >
          <option value="">{t("Select...")}</option>
          {MODE_OPTIONS.map((option) => (
            <option key={option.value} value={option.value}>
              {t(option.label)}
            </option>
          ))}
        </RequiredSelect>
        <RequiredSelect
          label={t("Depth")}
          value={value.depth}
          missing={Boolean(errors.depth)}
          hintId={presetRounds ? roundsHintId : undefined}
          onChange={(next) => update("depth", next as ResearchDepth)}
        >
          <option value="">{t("Select...")}</option>
          {DEPTH_OPTIONS.map((option) => (
            <option key={option.value} value={option.value}>
              {t(option.label)}
            </option>
          ))}
        </RequiredSelect>
      </div>
      {presetRounds ? (
        <p
          id={roundsHintId}
          className="text-[10px] leading-4 text-[var(--muted-foreground)]"
        >
          {t(
            "Research rounds per sub-topic are limited to {{rounds}}. When the model can use research tools, the limit rises to 4. A round can make several model and tool calls, so the total varies.",
            { rounds: presetRounds },
          )}
        </p>
      ) : null}
      {value.depth === "manual" && (
        <div className="space-y-1.5 rounded-md bg-[var(--muted-foreground)]/5 px-3 py-2">
          <NumberSlider
            label={t("Sub-topics")}
            hint={t(
              "Plans up to {{planned}}. Research may add a few more if it finds new leads.",
              { planned: value.manual_subtopics ?? 3 },
            )}
            value={value.manual_subtopics ?? 3}
            min={1}
            max={10}
            onChange={(n) => update("manual_subtopics", n)}
          />
          <NumberSlider
            label={t("Iterations")}
            hint={t(
              "Most research rounds per sub-topic. When the model can use research tools, each sub-topic gets at least 4, so lower values act as 4.",
            )}
            value={value.manual_max_iterations ?? 3}
            min={1}
            max={8}
            onChange={(n) => update("manual_max_iterations", n)}
          />
        </div>
      )}
    </>
  );

  if (collapsed === undefined) {
    return <div className="space-y-2 px-3.5 py-2.5">{body}</div>;
  }

  return (
    <CollapsibleConfigSection
      collapsed={collapsed}
      summary={summary}
      onToggleCollapsed={onToggleCollapsed ?? (() => undefined)}
      bodyClassName="space-y-2 px-3.5 pb-2.5"
    >
      {body}
    </CollapsibleConfigSection>
  );
});
