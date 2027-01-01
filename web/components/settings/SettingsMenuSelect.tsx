"use client";

import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type KeyboardEvent as ReactKeyboardEvent,
  type ReactNode,
} from "react";
import { createPortal } from "react-dom";
import { Check, ChevronDown } from "lucide-react";

export type MenuSelectOption = {
  id: string;
  label: string;
  subtitle?: string;
  icon?: ReactNode;
  badge?: string;
  disabled?: boolean;
};

type MenuCoords = {
  top?: number;
  bottom?: number;
  left: number;
  minWidth: number;
  maxWidth: number;
  maxHeight: number;
};

/**
 * Custom anchored menu select for Settings rows and dialogs.
 *
 * Renders its popup through a body portal so cards with `overflow: hidden` never
 * clip the option list, and avoids browser-drawn native `<select>` popups and
 * platform disclosure-arrow glitches.
 */
export function SettingsMenuSelect({
  value,
  options,
  onChange,
  label,
  placeholder,
  disabled = false,
  busy = false,
  fullWidth = false,
  variant = "field",
  triggerText,
  align,
  className = "",
  triggerClassName = "",
  leading,
}: {
  value: string;
  options: MenuSelectOption[];
  onChange: (id: string) => void;
  label: string;
  placeholder?: string;
  disabled?: boolean;
  busy?: boolean;
  fullWidth?: boolean;
  variant?: "field" | "ghost";
  /** Overrides the closed button text (e.g. a quiet "Change ⌄" trigger). */
  triggerText?: string;
  align?: "start" | "end";
  className?: string;
  triggerClassName?: string;
  leading?: ReactNode;
}) {
  const [open, setOpen] = useState(false);
  const [activeId, setActiveId] = useState(value);
  const [coords, setCoords] = useState<MenuCoords | null>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const optionRefs = useRef(new Map<string, HTMLButtonElement>());

  const current = options.find((option) => option.id === value);
  const selectable = options.filter((option) => !option.disabled);
  const effectiveAlign = align ?? (fullWidth ? "start" : "end");

  const computeCoords = useCallback((): MenuCoords | null => {
    const trigger = triggerRef.current;
    if (!trigger || typeof window === "undefined") return null;
    const rect = trigger.getBoundingClientRect();
    const viewportW = window.innerWidth;
    const viewportH = window.innerHeight;
    const margin = 12;
    const gap = 6;
    const floorWidth = variant === "ghost" || !fullWidth ? 220 : 140;
    const minWidth = Math.min(Math.max(rect.width, floorWidth), viewportW - margin * 2);
    const maxWidth = Math.min(Math.max(rect.width, 360), viewportW - margin * 2);
    const spaceBelow = viewportH - rect.bottom - margin - gap;
    const spaceAbove = rect.top - margin - gap;
    const openUp = spaceBelow < 220 && spaceAbove > spaceBelow;

    let left =
      effectiveAlign === "end" ? rect.right - minWidth : rect.left;
    if (left + minWidth > viewportW - margin) {
      left = viewportW - margin - minWidth;
    }
    if (left < margin) left = margin;

    return openUp
        ? {
          bottom: viewportH - rect.top + gap,
          left,
          minWidth,
          maxWidth,
          maxHeight: Math.max(140, Math.min(360, spaceAbove)),
        }
      : {
          top: rect.bottom + gap,
          left,
          minWidth,
          maxWidth,
          maxHeight: Math.max(140, Math.min(360, spaceBelow)),
        };
  }, [effectiveAlign, fullWidth, variant]);

  const updatePosition = useCallback(() => {
    const nextCoords = computeCoords();
    if (!nextCoords) return;
    setCoords((prev) =>
      prev &&
      prev.top === nextCoords.top &&
      prev.bottom === nextCoords.bottom &&
      prev.left === nextCoords.left &&
      prev.minWidth === nextCoords.minWidth &&
      prev.maxWidth === nextCoords.maxWidth &&
      prev.maxHeight === nextCoords.maxHeight
        ? prev
        : nextCoords,
    );
  }, [computeCoords]);

  const firstSelectableId = selectable[0]?.id;

  useLayoutEffect(() => {
    if (!open) return;
    const frame = window.requestAnimationFrame(() => {
      const target =
        optionRefs.current.get(value) ??
        (firstSelectableId ? optionRefs.current.get(firstSelectableId) : undefined);
      target?.focus({ preventScroll: true });
      target?.scrollIntoView?.({ block: "nearest" });
    });
    return () => window.cancelAnimationFrame(frame);
  }, [firstSelectableId, open, value]);

  useEffect(() => {
    if (!open) return;
    const onPointerDown = (event: MouseEvent) => {
      const node = event.target as Node | null;
      if (!node) return;
      if (triggerRef.current?.contains(node) || menuRef.current?.contains(node)) {
        return;
      }
      setOpen(false);
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      event.preventDefault();
      event.stopPropagation();
      setOpen(false);
      triggerRef.current?.focus();
    };
    const onScrollOrResize = (event: Event) => {
      if (menuRef.current && event.target instanceof Node && menuRef.current.contains(event.target)) {
        return;
      }
      updatePosition();
    };
    window.addEventListener("mousedown", onPointerDown, true);
    window.addEventListener("keydown", onKeyDown, true);
    window.addEventListener("resize", onScrollOrResize);
    window.addEventListener("scroll", onScrollOrResize, true);
    return () => {
      window.removeEventListener("mousedown", onPointerDown, true);
      window.removeEventListener("keydown", onKeyDown, true);
      window.removeEventListener("resize", onScrollOrResize);
      window.removeEventListener("scroll", onScrollOrResize, true);
    };
  }, [open, updatePosition]);

  const choose = (option: MenuSelectOption) => {
    if (option.disabled) return;
    setOpen(false);
    triggerRef.current?.focus();
    if (option.id !== value) onChange(option.id);
  };

  const moveActive = (from: string, delta: number) => {
    if (!selectable.length) return;
    const index = selectable.findIndex((option) => option.id === from);
    const nextIndex =
      index === -1
        ? delta > 0
          ? 0
          : selectable.length - 1
        : (index + delta + selectable.length) % selectable.length;
    const next = selectable[nextIndex];
    if (!next) return;
    setActiveId(next.id);
    const btn = optionRefs.current.get(next.id);
    btn?.focus();
    btn?.scrollIntoView?.({ block: "nearest" });
  };

  const onMenuKeyDown = (event: ReactKeyboardEvent<HTMLDivElement>) => {
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      moveActive(activeId, event.key === "ArrowDown" ? 1 : -1);
    } else if (event.key === "Home" && selectable[0]) {
      event.preventDefault();
      setActiveId(selectable[0].id);
      optionRefs.current.get(selectable[0].id)?.focus();
    } else if (event.key === "End" && selectable.length) {
      event.preventDefault();
      const last = selectable[selectable.length - 1];
      setActiveId(last.id);
      optionRefs.current.get(last.id)?.focus();
    }
  };

  const leadIcon = variant === "ghost" ? leading : (leading ?? current?.icon);
  const displayLabel = triggerText ?? current?.label ?? placeholder ?? value;
  const baseTriggerStyle =
    variant === "ghost"
      ? "inline-flex h-8 items-center gap-1.5 rounded-lg px-2.5 text-[13px] font-normal text-[var(--muted-foreground)] outline-none transition-colors hover:bg-[color-mix(in_srgb,var(--foreground)_6%,transparent)] hover:text-[var(--foreground)] focus-visible:ring-2 focus-visible:ring-[color-mix(in_srgb,var(--ring)_24%,transparent)] disabled:cursor-not-allowed disabled:opacity-45"
      : `inline-flex h-9 items-center justify-between gap-2 rounded-lg bg-[color-mix(in_srgb,var(--muted)_46%,var(--background))] px-3 text-left text-[13px] leading-5 text-[var(--foreground)] ring-1 ring-inset ring-[color-mix(in_srgb,var(--foreground)_7%,transparent)] outline-none transition-[box-shadow,background-color] duration-150 hover:bg-[color-mix(in_srgb,var(--muted)_62%,var(--background))] focus-visible:ring-2 focus-visible:ring-[var(--ring)] disabled:cursor-not-allowed disabled:opacity-55 ${fullWidth ? "w-full" : "max-w-full"}`;

  return (
    <div className={`${fullWidth ? "w-full" : "inline-flex max-w-full"} ${className}`}>
      <button
        ref={triggerRef}
        type="button"
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-label={label}
        disabled={disabled || busy}
        onClick={() => {
          setActiveId(value);
          if (!open) setCoords(computeCoords());
          setOpen((prev) => !prev);
        }}
        className={`${baseTriggerStyle} ${triggerClassName}`}
      >
        <span className="flex min-w-0 flex-1 items-center gap-2">
          {leadIcon && <span className="shrink-0">{leadIcon}</span>}
          <span
            className={`min-w-0 truncate ${!triggerText && !current && placeholder ? "text-[var(--muted-foreground)]" : ""}`}
          >
            {displayLabel}
          </span>
        </span>
        <ChevronDown
          size={13}
          strokeWidth={1.6}
          aria-hidden
          className={`shrink-0 text-[var(--muted-foreground)] transition-transform duration-150 ${open ? "rotate-180" : ""}`}
        />
      </button>

      {open &&
        coords &&
        typeof document !== "undefined" &&
        createPortal(
          <div
            ref={menuRef}
            role="listbox"
            aria-label={label}
            onKeyDown={onMenuKeyDown}
            onMouseDown={(e) => e.stopPropagation()}
            style={{
              position: "fixed",
              top: coords.top,
              bottom: coords.bottom,
              left: coords.left,
              minWidth: coords.minWidth,
              maxWidth: coords.maxWidth,
              maxHeight: coords.maxHeight,
            }}
            className="z-[80] overflow-y-auto rounded-xl bg-[var(--card)] p-1 ring-1 ring-[color-mix(in_srgb,var(--foreground)_10%,transparent)] shadow-[0_18px_44px_-12px_rgba(0,0,0,0.34)]"
          >
            {options.map((option) => {
              const isCurrent = option.id === value;
              const isActive = option.id === activeId;
              return (
                <button
                  key={option.id}
                  ref={(node) => {
                    if (node) optionRefs.current.set(option.id, node);
                    else optionRefs.current.delete(option.id);
                  }}
                  type="button"
                  role="option"
                  tabIndex={-1}
                  aria-selected={isCurrent}
                  disabled={option.disabled}
                  onMouseEnter={() => setActiveId(option.id)}
                  onFocus={() => setActiveId(option.id)}
                  onClick={() => choose(option)}
                  className={`flex w-full items-center justify-between gap-2.5 rounded-lg px-2.5 py-1.5 text-left text-[12.5px] leading-5 outline-none transition-colors disabled:cursor-not-allowed disabled:opacity-45 ${
                    isActive
                      ? "bg-[var(--accent)] text-[var(--foreground)]"
                      : isCurrent
                        ? "bg-[color-mix(in_srgb,var(--accent)_55%,transparent)] font-medium text-[var(--foreground)]"
                        : "text-[var(--foreground)] hover:bg-[var(--accent)]"
                  }`}
                >
                  <span className="flex min-w-0 flex-1 items-center gap-2">
                    {option.icon && <span className="shrink-0">{option.icon}</span>}
                    <span className="min-w-0 flex-1">
                      <span className="block truncate">{option.label}</span>
                      {option.subtitle && (
                        <span className="block truncate text-[11.5px] text-[var(--muted-foreground)]">
                          {option.subtitle}
                        </span>
                      )}
                    </span>
                  </span>
                  <span className="flex shrink-0 items-center gap-1.5">
                    {option.badge && (
                      <span className="rounded bg-[var(--muted)] px-1.5 py-0.5 text-[11px] text-[var(--muted-foreground)]">
                        {option.badge}
                      </span>
                    )}
                    {isCurrent && (
                      <Check
                        size={13.5}
                        strokeWidth={1.8}
                        className="text-[var(--primary)]"
                        aria-hidden
                      />
                    )}
                  </span>
                </button>
              );
            })}
          </div>,
          document.body,
        )}
    </div>
  );
}
