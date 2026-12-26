"use client";

import { useCallback } from "react";
import { useTranslation } from "react-i18next";
import { useUiLayout } from "@/hooks/useUiLayout";
import type { UiLayout } from "@/lib/ui-layout";
import { classicTokens } from "./classic/tokens";
import { focusTokens } from "./focus/tokens";
import { modernTokens } from "./modern/tokens";
import type { UiLayoutTokens } from "./types";

const UI_LAYOUT_TOKENS: Record<UiLayout, UiLayoutTokens> = {
  classic: classicTokens,
  modern: modernTokens,
  focus: focusTokens,
};

/** Translated copy for a label the two UIs name differently. */
export function useUiLayoutLabel(key: keyof UiLayoutTokens["labels"]): string {
  const { t } = useTranslation();
  const label = UI_LAYOUT_TOKENS[useUiLayout()].labels[key];
  // An empty token means "this layout shows nothing here".
  return label ? t(label) : "";
}

/** How the page tree is grouped: by sidebar shelf, or by the focus layout's places. */
export function usePageArrangement(): UiLayoutTokens["pages"] {
  return UI_LAYOUT_TOKENS[useUiLayout()].pages;
}

/** How this layout arranges the composer's controls. */
export function useComposerArrangement(): UiLayoutTokens["composer"] {
  return UI_LAYOUT_TOKENS[useUiLayout()].composer;
}

/** The mode picker's name for a capability; the default one is layout copy. */
export function useCapabilityLabel(): (capability: { value: string; label: string }) => string {
  const { t } = useTranslation();
  const defaultLabel = useUiLayoutLabel("defaultCapability");
  return useCallback(
    // The layout names the default action; a surface that relabelled it
    // (the note companion's "Write together") keeps its own name.
    (capability) =>
      capability.value === "" && capability.label === "Chat"
        ? defaultLabel
        : t(capability.label),
    [defaultLabel, t],
  );
}
