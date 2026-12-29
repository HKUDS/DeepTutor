"use client";

import { CapabilityAccessProvider } from "@/components/access/CapabilityAccessContext";
import CapabilityGate from "@/components/access/CapabilityGate";
import SettingsMain from "@/components/settings/SettingsMain";
import { SettingsTourOverlay } from "@/components/settings/SettingsTourOverlay";
import { SettingsAccessProvider } from "@/features/settings/navigation/SettingsAccessProvider";
import {
  ModelCatalogProvider,
  SettingsDraftProvider,
  SettingsProvider,
  UiSettingsProvider,
} from "@/features/settings/store";

/** Settings owns its navigation and state, independently of the page behind it. */
export default function SettingsWindow({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <CapabilityAccessProvider>
      <CapabilityGate>
        <SettingsProvider>
          <SettingsAccessProvider>
            <UiSettingsProvider>
              <ModelCatalogProvider>
                <SettingsDraftProvider>
                  <SettingsMain>{children}</SettingsMain>
                  {/* Mounted once at the window level so the cross-route guided
                      tour survives navigation between the hub and its sub-pages. */}
                  <SettingsTourOverlay />
                </SettingsDraftProvider>
              </ModelCatalogProvider>
            </UiSettingsProvider>
          </SettingsAccessProvider>
        </SettingsProvider>
      </CapabilityGate>
    </CapabilityAccessProvider>
  );
}
