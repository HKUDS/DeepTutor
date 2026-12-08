'use client'

import { Suspense } from 'react'
import Link from 'next/link'
import { ArrowLeft, PenLine } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { pageActionClass } from '@/components/layout/FeaturePage'
import { LearningShell } from '@/components/learning/LearningShell'
import { useActiveWorkspaceId } from '@/hooks/useActiveWorkspaceId'
import { LANGUAGE_HOME } from '@/lib/learning-routes'
import { WritingPractice } from './WritingPractice'

function WorkspaceWritingPractice() {
  const workspaceId = useActiveWorkspaceId()
  return <WritingPractice key={workspaceId} workspaceId={workspaceId} />
}

export default function WritingPage() {
  const { t } = useTranslation()
  return (
    <LearningShell
      title={t('languageLearning.writing')}
      subtitle={null}
      icon={PenLine}
      back={false}
      action={
        <Link href={LANGUAGE_HOME} className={pageActionClass('secondary')}>
          <ArrowLeft size={14} aria-hidden />
          {t('navigation.languageLearning')}
        </Link>
      }
    >
      <Suspense fallback={<p role="status">{t('languageWriting.loading')}</p>}>
        <WorkspaceWritingPractice />
      </Suspense>
    </LearningShell>
  )
}
