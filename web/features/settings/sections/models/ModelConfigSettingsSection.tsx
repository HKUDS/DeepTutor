'use client'

import { useTranslation } from 'react-i18next'

import { HarnessLimits } from '@/components/settings/HarnessLimits'
import { SettingsPageHeader } from '@/components/settings/shared'
import { TaskModelsWorkspace } from '@/components/settings/TaskModelsWorkspace'
import { useSettings } from '@/features/settings/store/SettingsStore'
import CapabilitySettings from '@/features/settings/sections/CapabilitiesSettingsSection'

import { FallbackChainEditor } from './FallbackChainEditor'

/**
 * How DeepTutor uses the models it has: which one does what, how much a
 * conversation may hold, how often a call is tried again and how long it may
 * take. Accounts, keys and the models themselves are on the pages beside it.
 */
export default function ModelConfigSettingsPage() {
  const { t } = useTranslation()
  const { catalogEditable } = useSettings()
  return (
    <div>
      <SettingsPageHeader
        title={t('settings.modelConfig.title')}
        description={t('settings.modelConfig.hint')}
      />
      {catalogEditable && (
        <>
          <TaskModelsWorkspace />
          <FallbackChainEditor />
        </>
      )}
      <CapabilitySettings>
        <HarnessLimits />
      </CapabilitySettings>
    </div>
  )
}
