'use client'
import { useTranslation } from 'react-i18next'
import { ModelsWorkspace } from '@/components/settings/ModelsWorkspace'
import { ModelSectionGuideBanner } from '@/components/settings/ModelSectionGuideBanner'
import { WebFetchBackendCard } from '@/components/settings/WebFetchBackendCard'
import { SettingsPageHeader } from '@/components/settings/shared'
import { ChatGPTPlanSearchCard } from '@/components/settings/ChatGPTPlanSearchCard'
import { useSettings } from '@/features/settings/store/SettingsStore'
import { CHATGPT_PLAN_PROVIDER } from '@/lib/chatgpt-plan'
export default function SearchSettingsPage() {
  const { t } = useTranslation()
  const { providers, catalogEditable } = useSettings()
  return (
    <div>
      <SettingsPageHeader
        title={t('Search')}
        description={t('Configure and test search engines using saved providers.')}
      />
      <ModelSectionGuideBanner kind="search" />
      {catalogEditable &&
        providers.llm?.some(provider => provider.value === CHATGPT_PLAN_PROVIDER) && (
          <ChatGPTPlanSearchCard />
        )}
      <ModelsWorkspace page="search" />
      <WebFetchBackendCard />
    </div>
  )
}
