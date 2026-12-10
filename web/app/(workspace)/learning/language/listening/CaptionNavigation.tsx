import { SkipBack, SkipForward } from 'lucide-react'
import { useCallback, useEffect, useState, type ReactNode } from 'react'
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

export type CaptionNavigationDirection = 'previous' | 'next'

export type CaptionNavigationSource = {
  cues: readonly SchemaCaptionCue[]
  loopIndex?: number
  onSeek: (time: number) => void
}

export type CaptionNavigationConfig = {
  canPrevious: boolean
  canNext: boolean
  onJump: (direction: CaptionNavigationDirection) => void
}

export function useCaptionNavigation(
  source: CaptionNavigationSource | undefined,
  playback: ListeningPlayback | null,
): CaptionNavigationConfig | undefined {
  const [pendingJump, setPendingJump] = useState<PendingJump | null>(null)
  const pending = source?.loopIndex === undefined && playback && pendingJump?.controller === playback.controller && pendingJump.cues === source?.cues &&
    pendingJump.reportedTime === playback.time ? pendingJump : null
  const navigationLoopIndex = pending ? undefined : source?.loopIndex
  const targets = playback && source
    ? adjacentCaptionStarts(source.cues, pending?.target ?? playback.time, playback.duration, navigationLoopIndex)
    : null

  useEffect(() => {
    if (!pendingJump) return
    // Allow another jump while the iframe still reports the pre-seek position.
    const timeout = window.setTimeout(() => setPendingJump(null), pending ? 500 : 0)
    return () => window.clearTimeout(timeout)
  }, [pending, pendingJump])

  const onJump = useCallback((direction: CaptionNavigationDirection) => {
    if (!playback || !source) return
    const { cues, onSeek } = source
    const time = pending?.target ?? playback.controller.currentTime()
    const target = adjacentCaptionStarts(cues, time, playback.duration, navigationLoopIndex)[direction]
    if (target === undefined) return
    onSeek(target)
    setPendingJump(Math.abs(playback.controller.currentTime() - target) < 0.01 ? null : {
      cues, controller: playback.controller, reportedTime: playback.time, target,
    })
  }, [navigationLoopIndex, pending, playback, source])

  if (!source) return undefined
  return {
    canPrevious: targets?.previous !== undefined,
    canNext: targets?.next !== undefined,
    onJump,
  }
}

export function CaptionNavigation({ navigation, children }: {
  navigation?: CaptionNavigationConfig
  children: ReactNode
}) {
  const { t } = useTranslation()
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
            disabled={!navigation.canPrevious}
            onClick={() => navigation.onJump('previous')}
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
            disabled={!navigation.canNext}
            onClick={() => navigation.onJump('next')}
          >
            <SkipForward size={17} aria-hidden />
          </Button>
        </Tooltip>
      )}
    </>
  )
}
