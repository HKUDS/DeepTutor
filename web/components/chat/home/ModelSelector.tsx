"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AlertCircle, Bot, Brain, Check, ChevronDown, ChevronRight } from "lucide-react";
import { useTranslation } from "react-i18next";
import { useLingerExpand } from "@/hooks/use-linger-expand";
import { useOutsideClick } from "@/hooks/use-outside-click";
import Tooltip from "@/shared/ui/Tooltip";
import ToolbarLabel from "./ToolbarLabel";
import ProviderIcon from "@/components/common/ProviderIcon";
import type { LLMSelection } from "@/features/chat/model/protocol";
import {
  llmSelectionKey,
  sameLLMSelection,
  type LLMOption,
} from "@/lib/llm-options";
import {
  effectiveReasoningEffort,
  resolveReasoningControl,
  type ReasoningControlMode,
} from "@/lib/reasoning-effort";

/** Widest the dropdown may grow, and the gap it keeps from the viewport. */
const MENU_MAX_WIDTH = 280;
const MENU_VIEWPORT_MARGIN = 8;

/**
 * Horizontal offset that keeps a right-aligned dropdown inside the viewport.
 *
 * The menu is anchored to the trigger's right edge. When the trigger sits near
 * the middle of a phone screen, that puts most of the 280px panel past the
 * left edge, so rows are clipped. Shifting the panel back by this offset keeps
 * both edges on screen without moving the trigger.
 */
export function menuViewportOffset(
  triggerRight: number,
  viewportWidth: number,
  menuWidth = MENU_MAX_WIDTH,
  margin = MENU_VIEWPORT_MARGIN,
): number {
  const width = Math.min(menuWidth, viewportWidth - margin * 2);
  if (width <= 0) return 0;
  const rightAlignedLeft = triggerRight - width;
  const minLeft = margin;
  const maxLeft = Math.max(minLeft, viewportWidth - width - margin);
  const clampedLeft = Math.min(Math.max(rightAlignedLeft, minLeft), maxLeft);
  return Math.round(clampedLeft - rightAlignedLeft);
}

const MENU_MAX_HEIGHT = 280;
const MENU_MIN_HEIGHT = 120;
const MENU_GAP = 6;

/**
 * Which side the menu opens on and how tall it may be, so it never runs past
 * `bounds` (the part of the page that is actually visible). It keeps the side
 * it was asked for unless that side is cramped and the other has more room.
 */
export function menuVerticalFit(
  trigger: { top: number; bottom: number },
  bounds: { top: number; bottom: number },
  preferred: "top" | "bottom",
): { side: "top" | "bottom"; maxHeight: number } {
  const room = {
    top: trigger.top - bounds.top - MENU_GAP - MENU_VIEWPORT_MARGIN,
    bottom: bounds.bottom - trigger.bottom - MENU_GAP - MENU_VIEWPORT_MARGIN,
  };
  const other = preferred === "top" ? "bottom" : "top";
  const side =
    room[preferred] < MENU_MIN_HEIGHT && room[other] > room[preferred]
      ? other
      : preferred;
  return {
    side,
    maxHeight: Math.round(Math.max(0, Math.min(MENU_MAX_HEIGHT, room[side]))),
  };
}

/** The viewport, less what scrolling or clipping ancestors cut off. */
function visibleBounds(element: HTMLElement): { top: number; bottom: number } {
  let top = 0;
  let bottom = window.innerHeight;
  for (let node = element.parentElement; node; node = node.parentElement) {
    if (node === document.body) break;
    if (getComputedStyle(node).overflowY === "visible") continue;
    const rect = node.getBoundingClientRect();
    top = Math.max(top, rect.top);
    bottom = Math.min(bottom, rect.bottom);
  }
  return { top, bottom };
}

/**
 * Left edge (viewport coordinates) for the reasoning flyout attached to the
 * model menu. Prefer its right side, fall back to the left, and clamp into the
 * viewport when neither side has room. On a phone the shifted menu leaves no
 * 200px gutter on either side, so the flyout stacks over the menu instead of
 * disappearing past the edge.
 */
export function flyoutViewportLeft(
  menuLeft: number,
  menuRight: number,
  viewportWidth: number,
  flyoutWidth: number,
  gap = 6,
  margin = 8,
): number {
  const maxLeft = Math.max(margin, viewportWidth - flyoutWidth - margin);
  const rightSide = menuRight + gap;
  if (rightSide + flyoutWidth <= viewportWidth - margin) {
    return Math.round(rightSide);
  }
  const leftSide = menuLeft - gap - flyoutWidth;
  if (leftSide >= margin) return Math.round(leftSide);
  return Math.round(Math.min(Math.max(rightSide, margin), maxLeft));
}

function formatContextWindow(value?: number) {
  if (!value) return "";
  if (value >= 1_000_000) return `${Math.round(value / 1_000_000)}M ctx`;
  if (value >= 1_000) return `${Math.round(value / 1_000)}k ctx`;
  return `${value} ctx`;
}

function providerLabel(option: LLMOption) {
  return (
    option.provider_label || option.provider || option.profile_name || "LLM"
  );
}

function isToggleThinkingOn(
  control: Extract<ReasoningControlMode, { kind: "toggle" }>,
  effort: string | null | undefined,
): boolean {
  const normalized = (effort ?? "").trim().toLowerCase();
  if (normalized === "") return control.defaultOn;
  return (
    normalized !== "none" &&
    normalized !== "minimal" &&
    normalized !== "minimum"
  );
}

function ReasoningFlyout({
  option,
  control,
  isSelectedModel,
  currentEffort,
  top,
  left,
  onSelectReasoning,
  onCloseMenu,
  onMouseEnter,
  onMouseLeave,
}: {
  option: LLMOption;
  control: Exclude<ReasoningControlMode, { kind: "none" }>;
  isSelectedModel: boolean;
  currentEffort: string | null;
  top: number;
  left: number;
  onSelectReasoning: (selection: LLMSelection, effort: string | null) => void;
  onCloseMenu: () => void;
  onMouseEnter: () => void;
  onMouseLeave: () => void;
}) {
  const { t } = useTranslation();
  const optionSelection: LLMSelection = {
    profile_id: option.profile_id,
    model_id: option.model_id,
  };
  if (control.kind === "toggle") {
    const isThinkingOn = isToggleThinkingOn(
      control,
      isSelectedModel ? currentEffort : null,
    );
    return (
      <div
        role="region"
        aria-label={t("Reasoning effort")}
        style={{ top, left }}
        onMouseEnter={onMouseEnter}
        onMouseLeave={onMouseLeave}
        className="absolute z-50"
      >
        <div className="w-[176px] rounded-xl border border-[var(--border)] bg-[var(--popover)] p-1.5 shadow-lg backdrop-blur-md">
          <Tooltip
            label={
              isThinkingOn
                ? t("reasoning.toggle.onHint")
                : t("reasoning.toggle.offHint")
            }
            side="top"
            as="div"
            className="block w-full"
          >
            <button
              type="button"
              role="switch"
              aria-checked={isThinkingOn}
              aria-label={t("Reasoning effort")}
              onClick={() => {
                onSelectReasoning(
                  optionSelection,
                  isThinkingOn ? control.offValue : control.onValue,
                );
              }}
              className={`flex w-full items-center gap-2 rounded-lg px-2.5 py-1.5 text-left text-[12.5px] font-medium transition-colors active:scale-[0.98] ${
                isThinkingOn
                  ? "bg-[var(--primary)]/10 text-[var(--primary)] hover:bg-[var(--primary)]/15"
                  : "text-[var(--foreground)] hover:bg-[var(--muted)]/55"
              }`}
            >
              <Brain size={14} strokeWidth={1.8} className="shrink-0" />
              <span className="min-w-0 flex-1 whitespace-nowrap">
                {t("reasoning.toggle.label")}
              </span>
              <span
                aria-hidden="true"
                className={`relative inline-flex h-4 w-7 shrink-0 items-center rounded-full transition-colors ${
                  isThinkingOn
                    ? "bg-[var(--primary)]"
                    : "bg-[var(--muted-foreground)]/30"
                }`}
              >
                <span
                  className={`inline-block h-3 w-3 rounded-full bg-white shadow-xs transition-transform ${
                    isThinkingOn ? "translate-x-3.5" : "translate-x-0.5"
                  }`}
                />
              </span>
            </button>
          </Tooltip>
        </div>
      </div>
    );
  }

  const options = control.options;
  if (!options.some((item) => item.value)) return null;
  const selected = isSelectedModel
    ? (effectiveReasoningEffort(option, currentEffort) ?? "")
    : "";

  return (
    <div
      role="region"
      aria-label={t("Reasoning effort")}
      style={{ top, left }}
      onMouseEnter={onMouseEnter}
      onMouseLeave={onMouseLeave}
      className="absolute z-50"
    >
      <div className="w-[196px] overflow-hidden rounded-xl border border-[var(--border)] bg-[var(--popover)] py-1 shadow-lg backdrop-blur-md">
        <div className="flex items-center gap-1.5 border-b border-[var(--border)]/50 px-3 py-1.5 text-[11px] font-medium text-[var(--muted-foreground)]">
          <Brain size={12} strokeWidth={1.8} className="shrink-0" />
          <span className="truncate">{t("reasoning.toggle.label")}</span>
        </div>
        {options.map((item) => {
          const isSelected = isSelectedModel && item.value === selected;
          return (
            <button
              key={item.value || "default"}
              type="button"
              onClick={() => {
                onSelectReasoning(optionSelection, item.value || null);
                onCloseMenu();
              }}
              className={`flex w-full items-center gap-2 px-3 py-1.5 text-left transition-colors active:bg-[var(--muted)]/70 ${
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
    </div>
  );
}

function ModelOptionRow({
  option,
  selected,
  hasReasoningFlyout,
  flyoutActive,
  onSelect,
  onHoverEnter,
  onHoverLeave,
}: {
  option: LLMOption;
  selected: boolean;
  hasReasoningFlyout: boolean;
  flyoutActive: boolean;
  onSelect: () => void;
  onHoverEnter?: (rowEl: HTMLButtonElement) => void;
  onHoverLeave?: () => void;
}) {
  const { t } = useTranslation();
  // Official model ID as the primary label (what gets sent to the API),
  // per design. The user-given nickname and profile live in the tooltip.
  const modelLabel = option.model || option.model_name;
  const contextWindow = formatContextWindow(option.context_window);
  // Long model ids ("google/gemini-3-flash-preview") get ellipsized by the
  // inline layout; hovering the row reveals the full id as an overlay. The
  // scrollWidth check at mouseenter time keeps the overlay away from rows
  // that aren't actually truncated.
  const nameRef = useRef<HTMLSpanElement>(null);
  const [revealFull, setRevealFull] = useState(false);
  return (
    <button
      type="button"
      aria-label={`${option.model_name} | ${option.profile_name}`}
      onClick={onSelect}
      onMouseEnter={(event) => {
        const el = nameRef.current;
        setRevealFull(!!el && el.scrollWidth > el.clientWidth + 1);
        onHoverEnter?.(event.currentTarget);
      }}
      onMouseLeave={() => {
        setRevealFull(false);
        onHoverLeave?.();
      }}
      onFocus={(event) => {
        onHoverEnter?.(event.currentTarget);
      }}
      className={`relative flex w-full items-center gap-2 px-3 py-1.5 text-left transition-colors active:bg-[var(--muted)]/70 ${
        selected
          ? "bg-[var(--primary)]/[0.06]"
          : flyoutActive
            ? "bg-[var(--muted)]/45"
            : "hover:bg-[var(--muted)]/45"
      }`}
    >
      <ProviderIcon
        provider={option.provider}
        size={14}
        className={
          selected ? "text-[var(--primary)]" : "text-[var(--muted-foreground)]"
        }
      />
      <span
        ref={nameRef}
        className="min-w-0 truncate text-[12.5px] font-medium text-[var(--foreground)]"
      >
        {modelLabel}
      </span>
      {option.is_active_default && (
        <span className="shrink-0 rounded-full bg-[var(--muted)] px-1.5 py-px text-[9px] font-semibold uppercase tracking-wide text-[var(--muted-foreground)]">
          {t("Default")}
        </span>
      )}
      <span className="min-w-0 flex-1 truncate text-[11px] text-[var(--muted-foreground)]">
        {providerLabel(option)}
      </span>
      {contextWindow ? (
        <span className="shrink-0 text-[11px] text-[var(--muted-foreground)]">
          {contextWindow}
        </span>
      ) : null}
      {selected && (
        <Check
          size={14}
          strokeWidth={2}
          className="shrink-0 text-[var(--primary)]"
        />
      )}
      {hasReasoningFlyout && (
        <ChevronRight
          size={13}
          strokeWidth={1.8}
          className={`shrink-0 transition-colors ${
            flyoutActive
              ? "text-[var(--foreground)]"
              : "text-[var(--muted-foreground)]/60"
          }`}
        />
      )}
      {revealFull && (
        <span className="pointer-events-none absolute inset-x-1.5 top-1/2 z-10 -translate-y-1/2 break-all rounded-lg border border-[var(--border)] bg-[var(--popover)] px-2 py-1 text-[12px] font-medium text-[var(--foreground)] shadow-md">
          {modelLabel}
        </span>
      )}
    </button>
  );
}

export default function ModelSelector({
  options,
  activeDefault,
  value,
  loading,
  error,
  allowSystemDefault = false,
  systemDefaultLabel,
  systemDefaultDetail,
  helperText,
  placement = "top",
  pinned = false,
  compact = false,
  onChange,
  onSelectReasoning,
  onRefresh,
}: {
  options: LLMOption[];
  activeDefault: LLMSelection | null;
  value: LLMSelection | null;
  loading: boolean;
  error: boolean;
  allowSystemDefault?: boolean;
  systemDefaultLabel?: string;
  systemDefaultDetail?: string;
  helperText?: string;
  placement?: "top" | "bottom";
  /** Optional always-visible label for surfaces outside the composer. */
  pinned?: boolean;
  /** Tighter control for the composer tray. */
  compact?: boolean;
  onChange: (selection: LLMSelection | null) => void;
  /** When provided, hovering a reasoning-capable model opens a side flyout for
   *  toggling Deep Thinking or choosing a reasoning effort level. */
  onSelectReasoning?: (selection: LLMSelection, effort: string | null) => void;
  onRefresh?: () => void;
}) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const [menuOffset, setMenuOffset] = useState(0);
  const [menuFit, setMenuFit] = useState({ side: placement, maxHeight: MENU_MAX_HEIGHT });
  const closeFlyoutTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const [hoveredFlyout, setHoveredFlyout] = useState<{
    key: string;
    option: LLMOption;
    control: Exclude<ReasoningControlMode, { kind: "none" }>;
    top: number;
    left: number;
  } | null>(null);
  const {
    expanded,
    linger,
    triggerProps: lingerProps,
  } = useLingerExpand(open, 1200, pinned);

  const selectedSelection = allowSystemDefault
    ? value
    : (value ?? activeDefault);
  const selectedKey = llmSelectionKey(selectedSelection);
  const selectedOption = useMemo(
    () =>
      options.find((option) => sameLLMSelection(option, selectedSelection)) ??
      null,
    [options, selectedSelection],
  );

  const clearFlyoutTimer = useCallback(() => {
    if (closeFlyoutTimerRef.current) {
      clearTimeout(closeFlyoutTimerRef.current);
      closeFlyoutTimerRef.current = null;
    }
  }, []);

  const scheduleFlyoutClose = useCallback(() => {
    clearFlyoutTimer();
    closeFlyoutTimerRef.current = setTimeout(() => {
      setHoveredFlyout(null);
    }, 130);
  }, [clearFlyoutTimer]);

  const closeMenu = useCallback(() => {
    clearFlyoutTimer();
    setHoveredFlyout(null);
    setOpen(false);
    linger();
  }, [clearFlyoutTimer, linger]);

  useEffect(() => clearFlyoutTimer, [clearFlyoutTimer]);

  useOutsideClick(rootRef, open, closeMenu);

  // Keep the right-aligned panel on screen on narrow layouts: the composer's
  // model trigger can sit near the middle of a phone, where 280px to its left
  // is past the viewport edge and the row labels get clipped.
  const syncMenuOffset = useCallback(() => {
    const root = rootRef.current;
    if (!root) return;
    const rect = root.getBoundingClientRect();
    setMenuOffset(menuViewportOffset(rect.right, window.innerWidth));
    setMenuFit(menuVerticalFit(rect, visibleBounds(root), placement));
    // A nested flyout's left edge was computed for the previous viewport.
    // Close it on resize; the next hover recomputes it instead of clipping.
    setHoveredFlyout(null);
  }, [placement]);

  const openMenu = useCallback(() => {
    syncMenuOffset();
    setOpen(true);
  }, [syncMenuOffset]);

  useEffect(() => {
    if (!open) return;
    window.addEventListener("resize", syncMenuOffset);
    return () => window.removeEventListener("resize", syncMenuOffset);
  }, [open, syncMenuOffset]);

  const selectedReasoningActive = useMemo(() => {
    if (!onSelectReasoning || !selectedOption) return false;
    const control = resolveReasoningControl(selectedOption);
    if (control.kind === "none") return false;
    if (control.kind === "toggle") {
      return isToggleThinkingOn(control, value?.reasoning_effort ?? null);
    }
    const effort = effectiveReasoningEffort(
      selectedOption,
      value?.reasoning_effort ?? null,
    );
    return Boolean(effort && effort !== "none");
  }, [onSelectReasoning, selectedOption, value?.reasoning_effort]);

  const handleRowHoverEnter = useCallback(
    (
      option: LLMOption,
      optionKey: string,
      control: ReasoningControlMode,
      rowEl: HTMLButtonElement,
    ) => {
      clearFlyoutTimer();
      if (!onSelectReasoning || control.kind === "none") {
        setHoveredFlyout(null);
        return;
      }
      if (control.kind === "levels" && !control.options.some((i) => i.value)) {
        setHoveredFlyout(null);
        return;
      }
      const menuEl = menuRef.current;
      let top = 0;
      let left = 0;
      if (menuEl) {
        const menuRect = menuEl.getBoundingClientRect();
        const rowRect = rowEl.getBoundingClientRect();
        const rawTop = rowRect.top - menuRect.top;
        const estimatedHeight = control.kind === "toggle" ? 48 : 180;
        const maxTop = Math.max(0, menuRect.height - estimatedHeight);
        top = Math.max(0, Math.min(rawTop, maxTop));
        if (typeof window !== "undefined") {
          const flyoutWidth = control.kind === "toggle" ? 176 : 196;
          left = Math.round(
            flyoutViewportLeft(
              menuRect.left,
              menuRect.right,
              window.innerWidth,
              flyoutWidth,
            ) - menuRect.left,
          );
        }
      }
      setHoveredFlyout({ key: optionKey, option, control, top, left });
    },
    [clearFlyoutTimer, onSelectReasoning],
  );

  const defaultLabel = systemDefaultLabel || t("System default");
  const defaultDetail =
    systemDefaultDetail || t("Use the active default model from Settings");
  const canRefresh = error && Boolean(onRefresh);
  const disabled =
    loading ||
    (!canRefresh && (error || (options.length === 0 && !allowSystemDefault)));
  const label = loading
    ? t("Loading models")
    : error
      ? canRefresh
        ? t("Refresh models")
        : t("Models unavailable")
      : allowSystemDefault && !selectedSelection
        ? defaultLabel
        : selectedOption?.model ||
          selectedOption?.model_name ||
          t("Select model");
  const menuPlacementClass =
    menuFit.side === "bottom" ? "top-full mt-1.5" : "bottom-full mb-1.5";

  return (
    <div ref={rootRef} className="relative">
      {/* The model name shares the composer selectors' spring and hover delay. */}
      <Tooltip label={canRefresh ? t("Refresh models") : label} suppressed={open} side="top">
        <button
          type="button"
          disabled={disabled}
          onClick={() => {
            if (open) closeMenu();
            if (canRefresh) {
              onRefresh?.();
            } else if (!open) {
              openMenu();
            }
          }}
          aria-label={canRefresh ? t("Refresh models") : t("Select model")}
          aria-expanded={open}
          {...lingerProps}
          className={`inline-flex shrink-0 items-center rounded-lg font-medium transition-[background-color,color,transform] duration-150 active:scale-[0.97] ${compact ? "h-6 px-1.5 text-[12px]" : "h-8 px-2 text-[14px]"} ${
            disabled
              ? "cursor-not-allowed text-[var(--border)]"
              : open
                ? "bg-[var(--muted)] text-[var(--foreground)]"
                : "text-[var(--muted-foreground)] hover:bg-[var(--muted)]/55 hover:text-[var(--foreground)]"
          }`}
        >
          {error ? (
            <AlertCircle size={compact ? 14 : 16} strokeWidth={1.7} className="shrink-0" />
          ) : (
            <ProviderIcon provider={selectedOption?.provider} size={compact ? 14 : 16} />
          )}
          <ToolbarLabel expanded={expanded} fullWidth>
            <span className="min-w-0">{label}</span>
            {selectedReasoningActive && (
              <Brain
                size={compact ? 12 : 13}
                strokeWidth={1.9}
                className="shrink-0 text-[var(--primary)]"
              />
            )}
            <ChevronDown
              size={compact ? 12 : 13}
              className={`shrink-0 transition-transform ${open ? "rotate-180" : ""}`}
            />
          </ToolbarLabel>
        </button>
      </Tooltip>

      {open && !disabled && (
        <div
          ref={menuRef}
          data-testid="model-selector-menu"
          style={menuOffset ? { transform: `translateX(${menuOffset}px)` } : undefined}
          className={`absolute right-0 z-50 ${menuPlacementClass} w-[min(280px,calc(100vw-32px))] rounded-xl border border-[var(--border)] bg-[var(--popover)] shadow-lg backdrop-blur-md`}
        >
          <div className="flex flex-col overflow-hidden rounded-xl" style={{ maxHeight: menuFit.maxHeight }}>
            {helperText ? (
              <div className="shrink-0 border-b border-[var(--border)]/50 px-3 py-1.5 text-[11px] text-[var(--muted-foreground)]">
                {helperText}
              </div>
            ) : null}
            <div
              className="min-h-0 overflow-y-auto overscroll-contain py-1"
              onScroll={() => setHoveredFlyout(null)}
            >
              {allowSystemDefault && (
                <button
                  type="button"
                  aria-label={defaultDetail}
                  onMouseEnter={() => {
                    clearFlyoutTimer();
                    setHoveredFlyout(null);
                  }}
                  onClick={() => {
                    onChange(null);
                    closeMenu();
                  }}
                  className={`flex w-full items-center gap-2 px-3 py-1.5 text-left transition-colors active:bg-[var(--muted)]/70 ${
                    selectedKey === ""
                      ? "bg-[var(--primary)]/[0.06]"
                      : "hover:bg-[var(--muted)]/45"
                  }`}
                >
                  <Bot
                    size={14}
                    strokeWidth={1.7}
                    className={`shrink-0 ${
                      selectedKey === ""
                        ? "text-[var(--primary)]"
                        : "text-[var(--muted-foreground)]"
                    }`}
                  />
                  <span className="min-w-0 flex-1 truncate text-[12.5px] font-medium text-[var(--foreground)]">
                    {defaultLabel}
                  </span>
                  {selectedKey === "" && (
                    <Check
                      size={14}
                      strokeWidth={2}
                      className="shrink-0 text-[var(--primary)]"
                    />
                  )}
                </button>
              )}
              {options.map((option) => {
                const optionSelection = {
                  profile_id: option.profile_id,
                  model_id: option.model_id,
                };
                const optionKey = llmSelectionKey(optionSelection);
                const control = onSelectReasoning
                  ? resolveReasoningControl(option)
                  : ({ kind: "none" } as const);
                const hasReasoningFlyout =
                  control.kind === "toggle" ||
                  (control.kind === "levels" &&
                    control.options.some((item) => item.value));
                return (
                  <ModelOptionRow
                    key={optionKey}
                    option={option}
                    selected={optionKey === selectedKey}
                    hasReasoningFlyout={hasReasoningFlyout}
                    flyoutActive={hoveredFlyout?.key === optionKey}
                    onSelect={() => {
                      onChange(optionSelection);
                      closeMenu();
                    }}
                    onHoverEnter={
                      onSelectReasoning
                        ? (rowEl) =>
                            handleRowHoverEnter(
                              option,
                              optionKey,
                              control,
                              rowEl,
                            )
                        : undefined
                    }
                    onHoverLeave={
                      onSelectReasoning ? scheduleFlyoutClose : undefined
                    }
                  />
                );
              })}
            </div>
          </div>

          {onSelectReasoning && hoveredFlyout && (
            <ReasoningFlyout
              option={hoveredFlyout.option}
              control={hoveredFlyout.control}
              isSelectedModel={hoveredFlyout.key === selectedKey}
              currentEffort={value?.reasoning_effort ?? null}
              top={hoveredFlyout.top}
              left={hoveredFlyout.left}
              onSelectReasoning={onSelectReasoning}
              onCloseMenu={closeMenu}
              onMouseEnter={clearFlyoutTimer}
              onMouseLeave={scheduleFlyoutClose}
            />
          )}
        </div>
      )}
    </div>
  );
}
