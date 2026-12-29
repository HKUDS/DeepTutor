'use client'

import { ArrowUpRight, Copy } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { copyText } from '@/lib/clipboard'
import type { GitHubConnection } from '@/lib/feedback-api'
import { Button } from '@/shared/ui/Button'
import { InlineAlert } from '@/shared/ui/InlineAlert'

export const externalLink =
  'inline-flex items-center gap-1 font-medium underline underline-offset-4 hover:no-underline'

/** The steps to approve DeepTutor on GitHub, with the warning about foreign codes. */
export function GitHubApproval({
  connection,
  copyFailed,
}: {
  connection: GitHubConnection
  copyFailed: () => void
}) {
  const { t } = useTranslation()
  return (
    <>
      <div className="grid gap-3 rounded-xl border border-border px-4 py-3" role="status">
        <ol className="grid list-decimal gap-3 pl-5 text-sm leading-5">
          <li>
            {t('feedback.stepCopy')}
            <div className="mt-1.5 flex flex-wrap items-center gap-3">
              <code className="select-all text-lg font-semibold tracking-widest">
                {connection.user_code}
              </code>
              <Button
                variant="ghost"
                size="sm"
                icon={<Copy aria-hidden className="h-3.5 w-3.5" />}
                onClick={() => void copyText(connection.user_code).catch(copyFailed)}
              >
                {t('Copy')}
              </Button>
            </div>
          </li>
          <li>
            {t('feedback.stepEnter')}{' '}
            <a
              href={connection.verification_uri}
              target="_blank"
              rel="noopener noreferrer"
              className={externalLink}
            >
              {t('feedback.openGitHub')}
              <ArrowUpRight aria-hidden className="h-4 w-4" />
            </a>
          </li>
          <li>{t('feedback.stepApprove')}</li>
        </ol>
        <p className="text-xs text-muted-foreground">{t('feedback.waiting')}</p>
      </div>
      <InlineAlert tone="warning" role="note">
        {t('feedback.codeWarning')}
      </InlineAlert>
    </>
  )
}
