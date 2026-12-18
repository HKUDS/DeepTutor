"use client";

import { useState } from "react";
import { useTranslation } from "react-i18next";

import { LocalAgentConnections } from "@/components/settings/LocalAgentConnections";
import { ModelsWorkspace } from "@/components/settings/ModelsWorkspace";
import { ModelSectionGuideBanner } from "@/components/settings/ModelSectionGuideBanner";
import { SettingsPageHeader } from "@/components/settings/shared";

import { FallbackChainEditor } from "./FallbackChainEditor";

export default function LlmSettingsPage() {
  const { t } = useTranslation();
  const [savingFallbacks, setSavingFallbacks] = useState(false);

  return (
    <div>
      <SettingsPageHeader
        title={t("Language models")}
        description={t(
          "Manage language models and their context, capabilities, and connection tests.",
        )}
      />
      <ModelSectionGuideBanner kind="llm" />
      <LocalAgentConnections disabled={savingFallbacks} />
      <FallbackChainEditor saving={savingFallbacks} setSaving={setSavingFallbacks} />
      <ModelsWorkspace page="llm" />
    </div>
  );
}
