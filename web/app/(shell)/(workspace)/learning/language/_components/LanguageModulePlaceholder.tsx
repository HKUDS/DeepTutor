'use client'

import Link from 'next/link'
import { ArrowLeft, Languages } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { pageActionClass } from '@/components/layout/FeaturePage'
import { LearningShell } from '@/components/learning/LearningShell'
import { LANGUAGE_HOME } from '@/lib/learning-routes'

export function LanguageModulePlaceholder({ titleKey }: { titleKey: string }) {
  const { t } = useTranslation()
  return (
    <LearningShell
      title={t(titleKey)}
      subtitle={t('Coming soon')}
      icon={Languages}
      back={false}
      action={
        <Link href={LANGUAGE_HOME} className={pageActionClass('secondary')}>
          <ArrowLeft size={14} aria-hidden />
          {t('navigation.languageLearning')}
        </Link>
      }
    >
      {null}
    </LearningShell>
  )
}
