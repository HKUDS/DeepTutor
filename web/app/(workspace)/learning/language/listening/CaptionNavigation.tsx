import { SkipBack, SkipForward } from 'lucide-react'
import { useEffect, useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import type { SchemaCaptionCue } from '@/contracts/generated/api'
import { Button } from '@/shared/ui/Button'
import { Tooltip } from '@/shared/ui/Tooltip'
import { adjacentCaptionStarts } from './caption-timing'
import type { ListeningPlayback, ListeningPlayerController } from './ListeningPlaybackControls'

type PendingJump = {
  cues: readonly SchemaCaptionCue[]
  controller: ListeningPlayerController
  reportedTime: number
  target: number
}

export type CaptionNavigationConfig = {
  cues: readonly SchemaCaptionCue[]
  loopIndex?: number
  onSeek: (time: number) => void
}

export function CaptionNavigation({ navigation, playback, children }: {
  navigation?: CaptionNavigationConfig
  playback: ListeningPlayback | null
  children: ReactNode
}) {
  const { t } = useTranslation()
  const [pendingJump, setPendingJump] = useState<PendingJump | null>(null)
  const pending = navigation?.loopIndex === undefined && playback && pendingJump?.controller === playback.controller && pendingJump.cues === navigation?.cues &&
    pendingJump.reportedTime === playback.time ? pendingJump : null
  const navigationLoopIndex = pending ? undefined : navigation?.loopIndex
  const targets = playback && navigation
    ? adjacentCaptionStarts(navigation.cues, pending?.target ?? playback.time, playback.duration, navigationLoopIndex)
    : null

  useEffect(() => {
    if (!pendingJump) return
    // Allow another jump while the iframe still reports the pre-seek position.
    const timeout = window.setTimeout(() => setPendingJump(null), pending ? 500 : 0)
    return () => window.clearTimeout(timeout)
  }, [pending, pendingJump])

  function jump(direction: 'previous' | 'next') {
    if (!playback || !navigation) return
    const { cues, onSeek } = navigation
    const time = pending?.target ?? playback.controller.currentTime()
    const target = adjacentCaptionStarts(cues, time, playback.duration, navigationLoopIndex)[direction]
    if (target === undefined) return
    onSeek(target)
    setPendingJump(Math.abs(playback.controller.currentTime() - target) < 0.01 ? null : {
      cues, controller: playback.controller, reportedTime: playback.time, target,
    })
  }

  const previousLabel = t('languageLearning.listening.previousCaption')
  const nextLabel = t('languageLearning.listening.nextCaption')

  return (
    <>
      {navigation && (
        <Tooltip label={previousLabel}>
          <Button
            variant="ghost"
            size="sm"
            className="w-9 px-0"
            aria-label={previousLabel}
            disabled={targets?.previous === undefined}
            onClick={() => jump('previous')}
          >
            <SkipBack size={17} aria-hidden />
          </Button>
        </Tooltip>
      )}
      {children}
      {navigation && (
        <Tooltip label={nextLabel}>
          <Button
            variant="ghost"
            size="sm"
            className="w-9 px-0"
            aria-label={nextLabel}
            disabled={targets?.next === undefined}
            onClick={() => jump('next')}
          >
            <SkipForward size={17} aria-hidden />
          </Button>
        </Tooltip>
      )}
    </>
  )
}
