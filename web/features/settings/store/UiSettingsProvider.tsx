"use client";

import { createContext, useContext, useMemo, type ReactNode } from "react";
import { useSettings, type SettingsContextValue } from "./SettingsStore";

type UiSettingsSlice = Pick<
  SettingsContextValue,
  | "contentFontScale"
  | "contentLineSpacing"
  | "updateContentFontScale"
  | "updateContentLineSpacing"
  | "resetLearningText"
  | "theme"
  | "language"
  | "responseLanguage"
  | "linkedResponseLanguageFrom"
  | "codeBlockTheme"
  | "codeBlockShowLineNumbers"
  | "codeBlockWrapLongLines"
  | "updateTheme"
  | "updateLanguage"
  | "updateResponseLanguage"
  | "updateCodeBlockTheme"
  | "updateCodeBlockShowLineNumbers"
  | "updateCodeBlockWrapLongLines"
>;

const UiSettingsContext = createContext<UiSettingsSlice | null>(null);

export function UiSettingsProvider({ children }: { children: ReactNode }) {
  const source = useSettings();
  const value = useMemo<UiSettingsSlice>(
    () => ({
      contentFontScale: source.contentFontScale,
      contentLineSpacing: source.contentLineSpacing,
      updateContentFontScale: source.updateContentFontScale,
      updateContentLineSpacing: source.updateContentLineSpacing,
      resetLearningText: source.resetLearningText,
      theme: source.theme,
      language: source.language,
      responseLanguage: source.responseLanguage,
      linkedResponseLanguageFrom: source.linkedResponseLanguageFrom,
      codeBlockTheme: source.codeBlockTheme,
      codeBlockShowLineNumbers: source.codeBlockShowLineNumbers,
      codeBlockWrapLongLines: source.codeBlockWrapLongLines,
      updateTheme: source.updateTheme,
      updateLanguage: source.updateLanguage,
      updateResponseLanguage: source.updateResponseLanguage,
      updateCodeBlockTheme: source.updateCodeBlockTheme,
      updateCodeBlockShowLineNumbers: source.updateCodeBlockShowLineNumbers,
      updateCodeBlockWrapLongLines: source.updateCodeBlockWrapLongLines,
    }),
    [
      source.contentFontScale,
      source.contentLineSpacing,
      source.updateContentFontScale,
      source.updateContentLineSpacing,
      source.resetLearningText,
      source.theme,
      source.language,
      source.responseLanguage,
      source.linkedResponseLanguageFrom,
      source.codeBlockTheme,
      source.codeBlockShowLineNumbers,
      source.codeBlockWrapLongLines,
      source.updateTheme,
      source.updateLanguage,
      source.updateResponseLanguage,
      source.updateCodeBlockTheme,
      source.updateCodeBlockShowLineNumbers,
      source.updateCodeBlockWrapLongLines,
    ],
  );
  return (
    <UiSettingsContext.Provider value={value}>
      {children}
    </UiSettingsContext.Provider>
  );
}

export function useUiSettings(): UiSettingsSlice {
  const value = useContext(UiSettingsContext);
  if (!value)
    throw new Error("useUiSettings must be used inside UiSettingsProvider");
  return value;
}
