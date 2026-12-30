"use client";

import { useTranslation } from "react-i18next";

import { LanguageModelWorkspace } from "@/components/settings/LanguageModelWorkspace";
import { SettingsPageHeader } from "@/components/settings/shared";

export default function LlmSettingsPage() {
  const { t } = useTranslation();

  return (
    <div>
      <SettingsPageHeader
        title={t("Language models")}
        description={t("settings.globalContext.models")}
      />
      <LanguageModelWorkspace />
    </div>
  );
}
