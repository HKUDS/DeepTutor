"use client";

import { PageHeader } from '@/components/layout/FeaturePage'
import { ChevronDown } from 'lucide-react'
import { createContext, useContext, useId } from 'react'
import type {
  CatalogProfile,
  ServiceName,
} from "@/features/settings/store/SettingsStore";
import type { AppLanguage } from "@/i18n/init";

// Tailwind 3 silently drops `<color>-[var(--token)]/NN`: our tokens are hex
// literals, so it cannot split them into channels and emits no rule at all.
// Every tint, hover and ring here therefore goes through color-mix, which does
// compile. See reference: the old `focus:border` alone gave these controls no
// hover affordance and no visible focus ring.
//
// `leading-5` is load-bearing rather than decoration. Without it a control
// inherits its line height from whatever wraps it, so the same class rendered
// 34px tall inside a `text-xs` label and 39px tall next to one — two fields of
// the same kind, side by side in one grid row, at different heights and with
// their tops out of line. Height now follows the class rather than the parent.
// `block` is there for the same reason from the other side: an inline-block
// control sits on a line box, so the parent's strut left a few pixels above it
// that a control in a differently-worded column did not have.
export const fieldControlClass =
  "block min-h-9 w-full rounded-lg border border-[color-mix(in_srgb,var(--border)_55%,transparent)] px-3 py-2 text-[13.5px] leading-5 text-[var(--foreground)] outline-none transition-[border-color,box-shadow,background-color] duration-150 hover:border-[color-mix(in_srgb,var(--foreground)_18%,var(--border))] focus:border-[var(--ring)] focus:ring-2 focus:ring-[color-mix(in_srgb,var(--ring)_14%,transparent)] disabled:cursor-not-allowed disabled:opacity-60 disabled:hover:border-[color-mix(in_srgb,var(--border)_55%,transparent)]";

export const inputClass = `${fieldControlClass} bg-transparent placeholder:text-[color-mix(in_srgb,var(--muted-foreground)_75%,transparent)]`;

export const nativeSelectClass = `${fieldControlClass.replace(/^block\s+/, "")} bg-[var(--background)] cursor-pointer`;

// `appearance-none` strips the platform arrow, so `dt-select` paints one back;
// a long label has to stop before it. Avoid `display: block` on `<select>` so
// Chromium's internal UA button never wraps onto a second line.
export const selectClass = `${nativeSelectClass} dt-select appearance-none truncate pr-9`;

export const selectOptionClass =
  "bg-[var(--background)] text-[var(--foreground)]";

// Nested panel inside a settings editor (provider probe, connection test, add
// form). These used to be `bg-[var(--muted)]/20`, which Tailwind 3 compiles to
// nothing at all for a hex custom property — so the panels had no fill and the
// pages read as a stack of hairlines. color-mix does compile.
export const subPanelClass =
  "rounded-xl bg-[color-mix(in_srgb,var(--muted)_38%,var(--background))] ring-1 ring-inset ring-[color-mix(in_srgb,var(--foreground)_5%,transparent)]";

export function stringifyExtraHeaders(
  value: CatalogProfile["extra_headers"],
): string {
  if (!value) return "";
  if (typeof value === "string") return value;
  try {
    return JSON.stringify(value);
  } catch {
    return "";
  }
}

export function statusDotClass(configured: boolean, hasError: boolean): string {
  if (hasError) return "bg-red-400";
  if (configured) return "bg-emerald-500";
  return "bg-[var(--border)]";
}

/**
 * Hairline between two items of the settings status strip. Lives here rather
 * than inside the strip because items that can render nothing (MemoryUsageItem)
 * have to draw their own leading rule — otherwise hiding the item leaves a
 * dangling separator behind.
 */
export function StatusStripDivider() {
  return (
    <span
      aria-hidden
      className="hidden h-7 w-px shrink-0 bg-[color-mix(in_srgb,var(--border)_70%,transparent)] sm:block"
    />
  );
}

export function activeProfileDetail(
  profile: CatalogProfile | null,
  service: ServiceName,
  t: (key: string) => string,
): string {
  if (!profile) return t("No profile");
  if (service === "search") return profile.provider || t("No provider");
  return profile.base_url || t("No endpoint");
}

export function activeModelDetail(
  profile: CatalogProfile | null,
  model: { model?: string; name?: string } | null,
  service: ServiceName,
  t: (key: string) => string,
): string {
  if (service === "search") return profile?.provider || t("No provider");
  return model?.model || model?.name || t("No model selected");
}

// Category-label typography. English looks good with uppercase + wide tracking;
// CJK glyphs are already square blocks so we drop both and bump size a hair.
export function labelClass(
  size: "sm" | "md" | "lg",
  language: AppLanguage | string,
): string {
  if (
    language === "zh" ||
    language === "ja" ||
    language === "ko" ||
    language.startsWith("zh-")
  ) {
    if (size === "sm") return "text-[10.5px] font-medium";
    if (size === "lg") return "text-[12px] font-medium";
    return "text-[11px] font-medium";
  }
  if (size === "sm")
    return "text-[9.5px] font-semibold uppercase tracking-[0.16em]";
  if (size === "lg") return "text-[11px] uppercase tracking-[0.16em]";
  return "text-[10px] font-semibold uppercase tracking-[0.16em]";
}

// Lets a control inside a row take its accessible name from the row title.
// `Toggle` consumes this so switches stop announcing only "switch".
const SettingRowLabelContext = createContext<string | undefined>(undefined);

export function useSettingRowLabelId() {
  return useContext(SettingRowLabelContext);
}

// One-row settings group used on simple pages (Appearance, Status etc.).
// Title + optional description on the left, control flushed right. Matches
// the visual rhythm used on Codex-style preferences pages.
export function SettingRow({
  title,
  description,
  descriptionId,
  control,
}: {
  title: string;
  description?: string;
  descriptionId?: string;
  control: React.ReactNode;
}) {
  const titleId = useId();
  return (
    <div className="flex flex-col items-start justify-between gap-3 sm:flex-row sm:gap-6 border-t border-[color-mix(in_srgb,var(--border)_30%,transparent)] py-3.5 first:border-t-0">
      <div className="min-w-0 flex-1">
        <div id={titleId} className="text-[14px] font-medium text-[var(--foreground)]">
          {title}
        </div>
        {description && (
          <p id={descriptionId} className="mt-1 text-[13px] leading-relaxed text-[var(--muted-foreground)]">
            {description}
          </p>
        )}
      </div>
      <div className="w-full max-w-full shrink-0 sm:w-auto">
        <SettingRowLabelContext.Provider value={titleId}>
          {control}
        </SettingRowLabelContext.Provider>
      </div>
    </div>
  );
}

// Page-level section group. Title + optional description, then children.
// Settings renders as a floating preferences card (see SettingsMain), so each
// section is its own card: one hairline-bordered surface with a quiet header,
// and the rows inside keep dividing themselves with hairlines.
export function SettingSection({
  title,
  description,
  children,
}: {
  title: string;
  description?: string;
  children: React.ReactNode;
}) {
  return (
    <section className="mb-4 rounded-xl bg-[color-mix(in_srgb,var(--muted)_26%,var(--background))] px-4 ring-1 ring-inset ring-[color-mix(in_srgb,var(--foreground)_5.5%,transparent)] md:px-5">
      <header className="pb-1 pt-3.5">
        <h2 className="text-[13.5px] font-semibold tracking-tight text-[var(--foreground)]">
          {title}
        </h2>
        {description && (
          <p className="mt-1 text-[12.5px] leading-relaxed text-[var(--muted-foreground)]">
            {description}
          </p>
        )}
      </header>
      <div>{children}</div>
    </section>
  );
}

/** A section most people never open: its title says what is inside. */
export function FoldedSection({
  title,
  description,
  defaultOpen = false,
  children,
}: {
  title: string;
  description?: string;
  defaultOpen?: boolean;
  children: React.ReactNode;
}) {
  return (
    <details
      open={defaultOpen}
      className="group mb-4 rounded-xl bg-[color-mix(in_srgb,var(--muted)_26%,var(--background))] px-4 ring-1 ring-inset ring-[color-mix(in_srgb,var(--foreground)_5.5%,transparent)] md:px-5"
    >
      <summary className="flex cursor-pointer list-none items-center justify-between gap-4 rounded-sm py-3.5 focus-visible:outline focus-visible:outline-2 focus-visible:outline-[var(--ring)] [&::-webkit-details-marker]:hidden">
        <span className="min-w-0">
          <span className="block text-[13.5px] font-semibold tracking-tight text-[var(--foreground)]">
            {title}
          </span>
          {description && (
            <span className="mt-1 block text-[12.5px] leading-relaxed text-[var(--muted-foreground)]">
              {description}
            </span>
          )}
        </span>
        <ChevronDown
          size={16}
          aria-hidden
          className="shrink-0 text-[var(--muted-foreground)] transition-transform group-open:rotate-180"
        />
      </summary>
      <div className="pb-2">{children}</div>
    </details>
  );
}

/** A titled run of rows inside a section that holds several. */
export function SettingGroup({
  title,
  description,
  children,
}: {
  title: string;
  description?: string;
  children: React.ReactNode;
}) {
  return (
    <div className="border-t border-[color-mix(in_srgb,var(--border)_30%,transparent)] pt-4">
      <h3 className="text-[13px] font-medium text-[var(--foreground)]">{title}</h3>
      {description && (
        <p className="mt-1 text-[12.5px] leading-relaxed text-[var(--muted-foreground)]">
          {description}
        </p>
      )}
      {children}
    </div>
  );
}

// Page heading shared across settings sub-pages. The global Save Draft / Apply
// toolbar (which also shows where this module persists to) lives above this, so
// each page just owns its title row. Settings is a compact preferences card,
// not a feature page: the heading stays at card scale (20px) instead of the
// 30/32px feature-page title, which is scoped to `.dt-page-title`.
export function SettingsPageHeader({
  title,
  description,
  actions,
}: {
  title: string;
  description?: string;
  // The page's primary action belongs on the title row. Workspace pages used to
  // repeat a second description line just to have somewhere to hang the button,
  // which left a dead band between the heading and the content.
  actions?: React.ReactNode;
}) {
  return (
    <header
      data-page-header
      data-level={1}
      className="mb-5 flex min-w-0 flex-col gap-3 sm:flex-row sm:items-end sm:justify-between"
    >
      <div className="min-w-0">
        <h1
          data-tour="tour-page-heading"
          className="text-[20px] font-semibold leading-tight tracking-[-0.02em] text-[var(--foreground)]"
        >
          {title}
        </h1>
        {description && (
          <p className="mt-1 max-w-2xl text-[12.5px] leading-relaxed text-[var(--muted-foreground)]">
            {description}
          </p>
        )}
      </div>
      {actions && (
        <div
          data-page-actions
          className="flex max-w-full shrink-0 flex-wrap items-center gap-2 [&>div]:max-w-full [&>div]:flex-wrap"
        >
          {actions}
        </div>
      )}
    </header>
  );
}
