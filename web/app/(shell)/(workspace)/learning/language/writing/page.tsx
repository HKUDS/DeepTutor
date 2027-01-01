'use client'

import { Suspense } from 'react'
import { useTranslation } from 'react-i18next'
import { FeaturePage } from '@/components/layout/FeaturePage'
import { useActiveWorkspaceId } from '@/hooks/useActiveWorkspaceId'
import { WritingPractice } from './WritingPractice'
import styles from './writing-sheet.module.css'

function WorkspaceWritingPractice() {
  const workspaceId = useActiveWorkspaceId()
  return <WritingPractice key={workspaceId} workspaceId={workspaceId} />
}

export default function WritingPage() {
  const { t } = useTranslation()
  return (
    <FeaturePage className={styles.writingPalette}>
      <Suspense fallback={<p role="status">{t('languageWriting.loading')}</p>}>
        <WorkspaceWritingPractice />
      </Suspense>
    </FeaturePage>
  )
}
