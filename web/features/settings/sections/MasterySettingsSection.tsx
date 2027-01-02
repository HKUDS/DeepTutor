'use client'

import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'

import { SettingsPageHeader, SettingSection } from '@/components/settings/shared'
import { useSettings } from '@/features/settings/store/SettingsStore'
import { useStagedSettings } from '@/features/settings/store/useStagedSettings'
import { apiFetch, apiUrl } from '@/lib/api'
import { EXTENSION_ENDPOINTS } from '@/lib/settings-extensions'

type MasterySettings = { mastery_question_bank_sync: boolean }

export default function MasterySettingsSection() {
  const { t } = useTranslation()
  const { draftRevision } = useSettings()
  const [live, setLive] = useState<MasterySettings>({ mastery_question_bank_sync: true })
  const [settings, setSettings] = useStagedSettings('mastery', live, setLive)
  const [status, setStatus] = useState<'loading' | 'ready' | 'error'>('loading')

  useEffect(() => {
    let active = true
    void apiFetch(apiUrl(EXTENSION_ENDPOINTS.mastery))
      .then(async response => {
        if (!response.ok) throw new Error(`HTTP ${response.status}`)
        const value = (await response.json()) as MasterySettings
        if (active) {
          setLive(value)
          setStatus('ready')
        }
      })
      .catch(() => {
        if (active) setStatus('error')
      })
    return () => {
      active = false
    }
  }, [draftRevision])

  return (
    <div className="space-y-6">
      <SettingsPageHeader title={t('Mastery Path')} />
      <SettingSection title={t('Question Bank')}>
        <label className="flex items-start justify-between gap-4 py-3">
          <span className="min-w-0 space-y-1">
            <span className="block text-sm font-medium">
              {t('Automatically add Mastery Path questions to the Question Bank')}
            </span>
            <span className="block text-sm text-[var(--muted-foreground)]">
              {t(
                'When off, new Mastery Path assessments do not create Question Bank cards. Mastery progress, review scheduling, and existing cards are preserved.'
              )}
            </span>
          </span>
          <input
            type="checkbox"
            role="switch"
            checked={settings.mastery_question_bank_sync}
            disabled={status !== 'ready'}
            onChange={event => setSettings({ mastery_question_bank_sync: event.target.checked })}
            className="mt-1 h-4 w-4 shrink-0 accent-[var(--primary)]"
          />
        </label>
      </SettingSection>
      {status === 'error' && (
        <p role="alert" className="text-sm text-red-600">
          {t('Settings could not be loaded.')}
        </p>
      )}
    </div>
  )
}
