"use client";

import { useCallback, type ReactNode, type SetStateAction } from "react";
import { Check } from "lucide-react";
import { useTranslation } from "react-i18next";
import { useStagedSettings } from "@/features/settings/store/useStagedSettings";
import { useUiLayout } from "@/hooks/useUiLayout";
import { UI_LAYOUTS, writeStoredUiLayout, type UiLayout } from "@/lib/ui-layout";

const LAYOUTS: Record<UiLayout, { label: string; hint: string }> = {
  focus: { label: "layout.focus", hint: "layout.focusHint" },
  modern: { label: "layout.modern", hint: "layout.modernHint" },
  classic: { label: "layout.classic", hint: "layout.classicHint" },
};

/** One line of placeholder text, drawn in the page's own ink. */
function Line({ x, y, width, strong = false }: { x: number; y: number; width: number; strong?: boolean }) {
  return <rect x={x} y={y} width={width} height="3" rx="1.5" fill="var(--foreground)" opacity={strong ? 0.6 : 0.2} />;
}

function Mark({ x, y, on = false }: { x: number; y: number; on?: boolean }) {
  return (
    <rect x={x} y={y} width="6" height="6" rx="2" fill={on ? "var(--primary)" : "var(--foreground)"} opacity={on ? 1 : 0.3} />
  );
}

/** What each layout looks like in the active theme: where navigation sits. */
const DRAWINGS: Record<UiLayout, ReactNode> = {
  focus: (
    <>
      {[14, 28, 40, 52, 64].map((y, index) => (
        <g key={y}>
          <Mark x={9} y={y} on={index === 1} />
          <Line x={19} y={y + 1.5} width={index === 1 ? 24 : 18} strong={index === 1} />
        </g>
      ))}
      <Line x={9} y={80} width={34} />
      <Line x={9} y={88} width={28} />
      <Line x={68} y={14} width={26} strong />
      {[68, 88, 108, 128].map((x, index) => (
        <Line key={x} x={x} y={27} width={13} strong={index === 0} />
      ))}
      <rect x="68" y="33" width="13" height="1.5" fill="var(--primary)" />
      <line x1="62" y1="34.5" x2="160" y2="34.5" stroke="var(--border)" strokeWidth="0.75" />
      {[46, 58, 70, 82].map((y) => (
        <Line key={y} x={68} y={y} width={78} />
      ))}
    </>
  ),
  modern: (
    <>
      {[8, 20, 32, 44].map((x, index) => (
        <Mark key={x} x={x} y={12} on={index === 1} />
      ))}
      {[30, 40, 50, 60].map((y) => (
        <Line key={y} x={9} y={y} width={36} />
      ))}
      <rect x="8" y="84" width="34" height="9" rx="3" fill="var(--background)" />
      <Line x={66} y={9} width={16} strong />
      <Line x={86} y={9} width={24} />
      {[68, 100, 132].map((x) => (
        <rect key={x} x={x} y="26" width="24" height="26" rx="4" fill="var(--muted)" />
      ))}
      {[62, 73, 84].map((y) => (
        <Line key={y} x={68} y={y} width={78} />
      ))}
    </>
  ),
  classic: (
    <>
      {[12, 23, 34, 45, 56, 67, 78].map((y, index) => (
        <g key={y}>
          <Mark x={9} y={y} on={index === 0} />
          <Line x={19} y={y + 1.5} width={24} />
        </g>
      ))}
      <Line x={90} y={36} width={40} strong />
      <rect x="74" y="48" width="72" height="20" rx="5" fill="var(--background)" stroke="var(--border)" />
      <Line x={80} y={56} width={36} />
    </>
  ),
};

export function LayoutPicker() {
  const { t } = useTranslation();
  const layout = useUiLayout();
  const setLayout = useCallback(
    (action: SetStateAction<UiLayout>) =>
      writeStoredUiLayout(typeof action === "function" ? action(layout) : action),
    [layout],
  );
  const [staged, stage] = useStagedSettings("ui-layout", layout, setLayout);
  return (
    <div role="group" aria-label={t("Interface layout")} className="grid gap-3 py-3.5 sm:grid-cols-3">
      {UI_LAYOUTS.map((id) => {
        const selected = staged === id;
        return (
          <button
            key={id}
            type="button"
            aria-pressed={selected}
            onClick={() => stage(id)}
            className={`relative flex items-center gap-3 rounded-xl sm:flex-col sm:items-stretch sm:gap-2 border p-1.5 text-left transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)] ${
              selected
                ? "border-[var(--foreground)] bg-[var(--card)] shadow-sm"
                : "border-[var(--border)]/60 hover:border-[var(--border)] hover:bg-[var(--muted)]/25"
            }`}
          >
            <svg
              viewBox="0 0 160 100"
              aria-hidden
              className="block w-28 shrink-0 rounded-lg sm:w-full ring-1 ring-inset ring-[var(--border)]"
            >
              <rect width="160" height="100" rx="6" fill="var(--background)" />
              <rect width="54" height="100" rx="6" fill="var(--secondary)" />
              {DRAWINGS[id]}
            </svg>
            {selected && (
              <span className="absolute right-3 top-3 grid h-4 w-4 place-items-center rounded-full bg-[var(--foreground)] text-[var(--background)]">
                <Check className="h-2.5 w-2.5" strokeWidth={3} />
              </span>
            )}
            <span className="min-w-0 flex-1 px-1 pb-1 pr-6 sm:pr-1">
              <span className="block text-[13px] font-medium text-[var(--foreground)]">{t(LAYOUTS[id].label)}</span>
              <span className="mt-0.5 block text-xs leading-relaxed text-[var(--muted-foreground)]">
                {t(LAYOUTS[id].hint)}
              </span>
            </span>
          </button>
        );
      })}
    </div>
  );
}
