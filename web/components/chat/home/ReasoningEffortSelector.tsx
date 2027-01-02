"use client";

import { useMemo, useRef, useState } from "react";
import { Brain, Check } from "lucide-react";
import { useTranslation } from "react-i18next";
import { useOutsideClick } from "@/hooks/use-outside-click";
import Tooltip from "@/shared/ui/Tooltip";
import type { LLMOption } from "@/lib/llm-options";
import {
  effectiveReasoningEffort,
  resolveReasoningControl,
  type ReasoningControlMode,
} from "@/lib/reasoning-effort";

/**
 * Per-conversation reasoning control rendered beside the model selector in the
 * composer. Automatically adapts to provider capabilities:
 * - Multi-level menu when the provider/model advertises distinct effort tiers
 *   (e.g. Codex OAuth, GPT-5, Gemini 2.5/3, Claude 3.7/4+, GLM-5.3).
 * - Simple one-click "Thinking" on/off toggle for binary-thinking providers
 *   (DeepSeek, DashScope, VolcEngine, SiliconFlow, etc.) and generic/custom
 *   endpoints.
 * - Hidden when the selected model does not support reasoning controls.
 */
const TRIGGER_BASE =
  "inline-flex shrink-0 items-center rounded-lg font-medium duration-150 active:scale-[0.97]";
const IDLE_TONE =
  "text-[var(--muted-foreground)] hover:bg-[var(--muted)]/55 hover:text-[var(--foreground)]";

export default function ReasoningEffortSelector({
  option,
  value,
  onChange,
  disabled = false,
  compact = false,
}: {
  /** The option backing the conversation's current model selection. */
  option: LLMOption | null;
  /** The conversation's override, or null for the provider default. */
  value: string | null;
  onChange: (value: string | null) => void;
  disabled?: boolean;
  /** Tighter control for the composer tray. */
  compact?: boolean;
}) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);

  const control = useMemo<ReasoningControlMode>(
    () => resolveReasoningControl(option),
    [option],
  );

  useOutsideClick(rootRef, open, () => setOpen(false));

  if (!option || control.kind === "none") return null;

  if (control.kind === "toggle") {
    const normalized = (value ?? "").trim().toLowerCase();
    const isThinkingOn =
      normalized === ""
        ? control.defaultOn
        : normalized !== "none" &&
          normalized !== "minimal" &&
          normalized !== "minimum";

    return (
      <Tooltip
        label={
          isThinkingOn
            ? t("reasoning.toggle.onHint")
            : t("reasoning.toggle.offHint")
        }
        side="top"
      >
        <button
          type="button"
          disabled={disabled}
          aria-pressed={isThinkingOn}
          aria-label={t("Reasoning effort")}
          onClick={() =>
            onChange(isThinkingOn ? control.offValue : control.onValue)
          }
          className={`${TRIGGER_BASE} border transition-[background-color,color,border-color,transform] ${compact ? "h-6 gap-1 px-1.5 text-[12px]" : "h-8 gap-1.5 px-2.5 text-[13px]"} ${
            disabled
              ? "cursor-not-allowed border-transparent text-[var(--border)]"
              : isThinkingOn
                ? "border-[var(--primary)]/35 bg-[var(--primary)]/10 text-[var(--primary)] hover:bg-[var(--primary)]/15"
                : `border-transparent ${IDLE_TONE}`
          }`}
        >
          <Brain size={compact ? 13 : 15} strokeWidth={1.8} className="shrink-0" />
          <span className="min-w-0 whitespace-nowrap">
            {t("reasoning.toggle.label")}
          </span>
        </button>
      </Tooltip>
    );
  }

  const options = control.options;
  if (!options.some((item) => item.value)) return null;

  // A stored override the selected model does not support is not a
  // selectable level: render Auto as selected instead (#641). The composer
  // resets the persisted override once the model options are loaded.
  const selected = effectiveReasoningEffort(option, value) ?? "";
  const selectedLabel =
    options.find((item) => item.value === selected)?.label ?? selected;

  return (
    <div
      ref={rootRef}
      className="relative"
      onKeyDown={(event) => {
        if (event.key === "Escape") {
          setOpen(false);
          rootRef.current?.querySelector<HTMLButtonElement>("button")?.focus();
        }
        if (open && (event.key === "ArrowDown" || event.key === "ArrowUp")) {
          event.preventDefault();
          const items = Array.from(
            rootRef.current?.querySelectorAll<HTMLButtonElement>(
              "[data-effort-option]",
            ) ?? [],
          );
          const index = items.indexOf(
            document.activeElement as HTMLButtonElement,
          );
          const next =
            index < 0
              ? event.key === "ArrowDown"
                ? 0
                : items.length - 1
              : (index + (event.key === "ArrowDown" ? 1 : -1) + items.length) %
                items.length;
          items[next]?.focus();
        }
      }}
    >
      <Tooltip label={t("Reasoning effort")} suppressed={open} side="top">
        <button
          type="button"
          disabled={disabled}
          onClick={() => setOpen((current) => !current)}
          aria-label={t("Reasoning effort")}
          aria-expanded={open}
          aria-haspopup="dialog"
          className={`${TRIGGER_BASE} motion-reduce:transition-none focus-visible:outline focus-visible:outline-2 focus-visible:outline-[var(--ring)] gap-1 transition-[background-color,color,transform] ${compact ? "h-6 px-1.5 text-[12px]" : "h-8 px-2 text-[14px]"} ${
            disabled
              ? "cursor-not-allowed text-[var(--border)]"
              : open
                ? "bg-[var(--muted)] text-[var(--foreground)]"
                : IDLE_TONE
          }`}
        >
          <Brain
            size={compact ? 14 : 16}
            strokeWidth={1.7}
            className="shrink-0"
          />
          <span className="min-w-0 whitespace-nowrap">
            {selected ? t(selectedLabel) : t("Auto")}
          </span>
        </button>
      </Tooltip>

      {open && !disabled && (
        <div
          role="dialog"
          aria-label={t("Reasoning effort")}
          className="absolute right-0 bottom-full z-50 mb-1.5 w-[min(192px,calc(100vw-32px))] overflow-hidden rounded-xl border border-[var(--border)] bg-[var(--popover)] py-1 shadow-lg backdrop-blur-md"
        >
          <div className="px-3 py-2 text-[11px] text-[var(--muted-foreground)] truncate">
            {option.model_name}
          </div>
          {options.map((item) => {
            const isSelected = item.value === selected;
            return (
              <button
                key={item.value || "default"}
                data-effort-option
                aria-pressed={isSelected}
                type="button"
                onClick={() => {
                  onChange(item.value || null);
                  setOpen(false);
                  rootRef.current
                    ?.querySelector<HTMLButtonElement>("button")
                    ?.focus();
                }}
                className={`flex w-full items-center gap-2 px-3 py-1.5 text-left transition-colors motion-reduce:transition-none focus-visible:outline focus-visible:outline-2 focus-visible:outline-inset focus-visible:outline-[var(--ring)] active:bg-[var(--muted)]/70 ${
                  isSelected
                    ? "bg-[var(--primary)]/[0.06]"
                    : "hover:bg-[var(--muted)]/45"
                }`}
              >
                <span
                  className={`min-w-0 flex-1 truncate text-[12.5px] font-medium ${
                    isSelected
                      ? "text-[var(--primary)]"
                      : "text-[var(--foreground)]"
                  }`}
                >
                  {t(item.label)}
                </span>
                {isSelected && (
                  <Check
                    size={14}
                    strokeWidth={2}
                    className="shrink-0 text-[var(--primary)]"
                  />
                )}
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
}
