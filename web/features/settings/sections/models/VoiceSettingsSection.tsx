"use client";
import { useTranslation } from "react-i18next";
import { ModelsWorkspace } from "@/components/settings/ModelsWorkspace";
import { ModelSectionGuideBanner } from "@/components/settings/ModelSectionGuideBanner";
import { RealtimeVoiceSettingsPanel } from "@/components/settings/RealtimeVoiceSettingsPanel";
import { SettingsPageHeader } from "@/components/settings/shared";
import { useSettings } from "@/features/settings/store/SettingsStore";
import { VoicePlaybackPrefs } from "./VoicePlaybackPrefs";
export default function VoiceSettingsPage() {
  const { t } = useTranslation();
  const { reloadSettings } = useSettings();
  return (
    <div>
      <SettingsPageHeader
        title={t("settings.serviceConfig.voiceServices")}
        description={t(
          "Manage speech synthesis and transcription models using saved providers.",
        )}
      />
      <ModelSectionGuideBanner kind="voice" />
      <RealtimeVoiceSettingsPanel onSaved={() => void reloadSettings()} />
      <VoicePlaybackPrefs />
      <ModelsWorkspace page="voice" />
    </div>
  );
}
