"use client";

import Tooltip from "@/shared/ui/Tooltip";
import { PageContainer } from "@/components/layout/FeaturePage";
import { Loader2, Save, Undo2, Check } from "lucide-react";
import { useTranslation } from "react-i18next";
import { useSettings } from "@/features/settings/store/SettingsStore";

/** A single, explicit save surface, visible only when there is work to do. */
export function SettingsToolbar() {
  const { t } = useTranslation();
  const {
    draftState,
    saving,
    applying,
    saveDraft,
    applyCatalog,
    discardDraft,
    toast,
  } = useSettings();
  const busy = saving || applying;
  if (draftState === "clean")
    return toast ? (
      <div
        role="status"
        className="shrink-0 border-t border-[color-mix(in_srgb,var(--border)_50%,transparent)] px-5 py-3 text-center text-xs text-[var(--muted-foreground)]"
      >
        {toast}
      </div>
    ) : null;
  return (
    <div
      data-tour="tour-actions"
      // The scroller above reserves `scrollbar-gutter: stable`, which narrows
      // its content box by the scrollbar width. The toolbar is its sibling, so
      // it has to reserve the same gutter or its column centers half a
      // scrollbar off the content it pins under. `overflow-y-auto` with no
      // overflowing content only makes the box a scroll container so the
      // gutter applies — it never actually scrolls.
      className="shrink-0 overflow-y-auto border-t border-[var(--border)] bg-[var(--background)] [scrollbar-gutter:stable]"
    >
      {/* Same column as the page it pins under: the toolbar used to span the
          whole pane while the content was capped and centered, so its status
          text and Apply button sat ~30-40px outside the content column. */}
      <PageContainer
        spacing="none"
        maxWidth="max-w-[780px]"
        gutter="px-6 md:px-8"
        className="flex flex-col gap-2 py-2 sm:flex-row sm:flex-wrap sm:items-center sm:justify-between sm:gap-3 sm:py-3"
      >
        <div className="min-w-0" role="status">
          <p className="text-[13px] font-medium leading-4">
            {draftState === "saved"
              ? t("Draft not applied yet")
              : t("Unsaved changes")}
          </p>
          <p
            className={`mt-0.5 text-[11px] leading-4 text-[var(--muted-foreground)] ${
              toast ? "block" : "hidden sm:block"
            }`}
          >
            {toast || t("Applies pending changes across all settings pages.")}
          </p>
        </div>
        <div className="grid w-full grid-cols-3 items-stretch gap-1.5 sm:flex sm:w-auto sm:flex-wrap sm:items-center sm:gap-2">
          <button
            type="button"
            onClick={discardDraft}
            disabled={busy}
            className="inline-flex min-h-9 items-center justify-center gap-1 rounded-lg px-1.5 py-1.5 text-center text-[11px] leading-tight text-[var(--muted-foreground)] hover:bg-[var(--accent)] disabled:opacity-40 sm:min-h-0 sm:gap-1.5 sm:px-3 sm:py-2 sm:text-xs"
          >
            <Undo2 size={14} className="hidden shrink-0 sm:block" />
            {t("Discard")}
          </button>
          <Tooltip label={t("Store these changes without putting them into effect.")} side="top">
            <button
              type="button"
              onClick={() => void saveDraft()}
              disabled={busy || draftState !== "unsaved"}
              className="inline-flex min-h-9 w-full items-center justify-center gap-1 rounded-lg border border-[var(--border)] px-1.5 py-1.5 text-center text-[11px] leading-tight disabled:opacity-40 sm:min-h-0 sm:w-auto sm:gap-1.5 sm:px-3 sm:py-2 sm:text-xs"
            >
              {saving ? (
                <Loader2 size={14} className="hidden shrink-0 animate-spin sm:block" />
              ) : (
                <Save size={14} className="hidden shrink-0 sm:block" />
              )}
              {t("Save draft")}
            </button>
          </Tooltip>
          <button
            type="button"
            onClick={applyCatalog}
            disabled={busy}
            className="inline-flex min-h-9 items-center justify-center gap-1 rounded-lg bg-[var(--foreground)] px-1.5 py-1.5 text-center text-[11px] font-medium leading-tight text-[var(--background)] transition-transform duration-150 active:scale-[0.97] disabled:opacity-40 disabled:active:scale-100 sm:min-h-0 sm:gap-1.5 sm:px-3 sm:py-2 sm:text-xs"
          >
            {applying ? (
              <Loader2 size={14} className="hidden shrink-0 animate-spin sm:block" />
            ) : (
              <Check size={14} className="hidden shrink-0 sm:block" />
            )}
            {t("Apply changes")}
          </button>
        </div>
      </PageContainer>
    </div>
  );
}
