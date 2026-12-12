'use client'

import { useCallback, useEffect, useState } from 'react'
import type { SchemaCaptionCue } from '@/contracts/generated/api'
import { adjacentCaptionStarts } from './caption-timing'
import type { CaptionNavigationConfig, CaptionNavigationDirection } from './CaptionNavigation'
import type { ListeningPlayback, ListeningPlayerController } from './ListeningPlaybackControls'

type PendingJump = {
  cues: readonly SchemaCaptionCue[]
  controller: ListeningPlayerController
  reportedTime: number
  target: number
}

export type CaptionNavigationSource = {
  cues: readonly SchemaCaptionCue[]
  loopIndex?: number
  onSeek: (time: number) => void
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
