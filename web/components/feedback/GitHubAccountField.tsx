'use client'

import { useEffect } from 'react'
import { useTranslation } from 'react-i18next'
import { GitHubApproval } from '@/components/feedback/GitHubApproval'
import { useGitHubConnection } from '@/components/feedback/useGitHubConnection'
import { feedbackGitHub, feedbackProblem } from '@/lib/feedback-api'
import { Button } from '@/shared/ui/Button'
import { InlineAlert } from '@/shared/ui/InlineAlert'

/** Connect or disconnect GitHub from the profile. It takes effect at once, without saving. */
export function GitHubAccountField() {
  const { t } = useTranslation()
  const { connection, setConnection, busy, problem, setProblem, connect, disconnect } =
    useGitHubConnection()

  useEffect(() => {
    let stopped = false
    feedbackGitHub.read().then(
      found => !stopped && setConnection(found),
      () => undefined // The rest of the profile works without it.
    )
    return () => {
      stopped = true
    }
  }, [setConnection])

  if (!connection?.available) return null
  const connected = connection.state === 'connected'
  return (
    <div role="group" aria-label={t('GitHub')} className="grid gap-3">
      <div className="flex items-center justify-between gap-3">
        <div className="min-w-0">
          <div className="text-[13px] font-medium">{t('GitHub')}</div>
          <p className="text-[12px] leading-5 text-muted-foreground">
            {!connected
              ? t('feedback.connectHint')
              : connection.login
                ? `@${connection.login}`
                : t('feedback.connected')}
          </p>
        </div>
        {connection.state !== 'waiting' && (
          <Button
            variant={connected ? 'ghost' : 'secondary'}
            size="sm"
            className="shrink-0"
            loading={busy}
            onClick={() => void (connected ? disconnect() : connect())}
          >
            {connected ? t('feedback.disconnect') : t('feedback.connect')}
          </Button>
        )}
      </div>
      {connection.state === 'waiting' && (
        <GitHubApproval connection={connection} copyFailed={() => setProblem('copy')} />
      )}
      {problem && <InlineAlert tone="danger">{t(feedbackProblem(problem))}</InlineAlert>}
    </div>
  )
}
