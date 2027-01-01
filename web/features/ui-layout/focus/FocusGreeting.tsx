'use client'

import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useFocusProfile } from './useFocusProfile'

export function FocusGreeting({ fallback }: { fallback: string }) {
  const { t } = useTranslation()
  const { name } = useFocusProfile()
  const [hour] = useState(() => new Date().getHours())
  if (!name) return fallback
  if (hour >= 5 && hour < 12) return t('profileMenu.morning', { name })
  if (hour >= 12 && hour < 17) return t('profileMenu.afternoon', { name })
  return t('profileMenu.evening', { name })
}
