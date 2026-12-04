'use client'

import { useTranslation } from 'react-i18next'
import { Code2, Eye } from 'lucide-react'
import Tooltip from '@/shared/ui/Tooltip'

export interface SourceModeHeaderProps {
  lineCount: number
  charCount: number
  onExitSourceMode: () => void
}

export function SourceModeHeader({
  lineCount,
  charCount,
  onExitSourceMode,
}: SourceModeHeaderProps) {
  const { t } = useTranslation()

  return (
    <div className="dt-editor-source-header">
      <span className="dt-editor-source-badge">
        <Code2 size={13} />
        {t('Source code mode')}
      </span>
      <span className="dt-editor-source-meta">
        {lineCount} · {charCount}
      </span>
      <Tooltip label={t('Exit source code mode')}>
        <button
          type="button"
          className="dt-editor-source-exit"
          onClick={onExitSourceMode}
          aria-label={t('Exit source code mode')}
        >
          <Eye size={13} />
          <span>{t('Exit source code mode')}</span>
        </button>
      </Tooltip>
    </div>
  )
}
