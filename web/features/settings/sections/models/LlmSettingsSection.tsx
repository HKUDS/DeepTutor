"use client";

import { useTranslation } from "react-i18next";

import { ModelCatalogStatusBar } from "@/components/settings/ModelCatalogStatusBar";
import { ModelsWorkspace } from "@/components/settings/ModelsWorkspace";
import { ModelSectionGuideBanner } from "@/components/settings/ModelSectionGuideBanner";
import { SettingsPageHeader } from "@/components/settings/shared";
import { useSettings } from "@/features/settings/store/SettingsStore";

export default function LlmSettingsPage() {
  const { t } = useTranslation();
  const { catalog, settingsLoading } = useSettings();
  // The guide says at least one model is required; once one is in use it only
  // pushes the list down.
  const needsModel = !settingsLoading && !catalog.services.llm.active_profile_id;

  return (
    <div>
      <SettingsPageHeader
        title={t("Language models")}
        description={t("settings.globalContext.models")}
      />
      {needsModel && <ModelSectionGuideBanner kind="llm" />}
      <ModelsWorkspace page="llm" />
      <ModelCatalogStatusBar />
    </div>
  );
}
