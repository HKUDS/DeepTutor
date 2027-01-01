import { useEffect } from 'react'
import type { SchemaCaptionCue } from '@/contracts/generated/api'
import { isEditableTarget } from '@/lib/shortcuts'
import type { CaptionNavigationConfig } from './CaptionNavigation'
import type { CaptionRangeEndpoint } from './CaptionRangeEditor'
import type { ListeningPlayback } from './ListeningPlaybackControls'
import { nearestCaptionIndex, stepPlaybackRate } from './caption-timing'

const SKIP_SECONDS = 5
const SPACE_NATIVE_SELECTOR = 'button, a[href], audio, video, summary, [role="button"], [role="menuitem"], [role="menuitemradio"]'
const ARROW_NATIVE_SELECTOR = 'audio, video, [aria-keyshortcuts*="Arrow"]'
const OVERLAY_SELECTOR = '[role="menu"], [role="dialog"], [role="alertdialog"]'

export interface UseListeningShortcutsOptions {
  enabled: boolean
  isBilibili: boolean
  playback: ListeningPlayback | null
  cues: readonly SchemaCaptionCue[]
  loopIndex?: number
  canLoop: boolean
  hasRangeDraft: boolean
  hasRangeLoop: boolean
  offsetEditorOpen: boolean
  shortcutsOpen: boolean
  captionNavigation?: CaptionNavigationConfig
  onSeek: (time: number, options?: { exitCaptionLoop?: boolean }) => void
  onToggleLoop: () => void
  onToggleCaptions: () => void
  onSetRangeEndpoint: (endpoint: CaptionRangeEndpoint, index: number) => void
  onCancelRange: () => void
  onToggleShortcuts: () => void
  onCloseShortcuts: () => void
}

function matchesSelector(target: EventTarget | null, selector: string): boolean {
  const element = target as HTMLElement | null
  if (!element || typeof element.closest !== 'function') return false
  return Boolean(element.closest(selector))
}

export function useListeningShortcuts({
  enabled,
  isBilibili,
  playback,
  cues,
  loopIndex,
  canLoop,
  hasRangeDraft,
  hasRangeLoop,
  offsetEditorOpen,
  shortcutsOpen,
  captionNavigation,
  onSeek,
  onToggleLoop,
  onToggleCaptions,
  onSetRangeEndpoint,
  onCancelRange,
  onToggleShortcuts,
  onCloseShortcuts,
}: UseListeningShortcutsOptions) {
  useEffect(() => {
    if (!enabled) return

    const onKeyDown = (event: KeyboardEvent) => {
      if (event.defaultPrevented || event.isComposing) return
      if (event.metaKey || event.ctrlKey || event.altKey) return

      const target = event.target
      if (isEditableTarget(target)) return

      const isHelpKey = event.key === '?' || (event.code === 'Slash' && event.shiftKey)
      if (isHelpKey) {
        if (!shortcutsOpen && (offsetEditorOpen || matchesSelector(target, OVERLAY_SELECTOR))) return
        event.preventDefault()
        onToggleShortcuts()
        return
      }

      if (offsetEditorOpen || matchesSelector(target, OVERLAY_SELECTOR)) return

      const hasCaptions = cues.length > 0
      const canControlPlayback = Boolean(playback && !isBilibili)

      if (event.key === 'Escape') {
        if (shortcutsOpen) {
          event.preventDefault()
          onCloseShortcuts()
          return
        }
        if (hasRangeDraft || hasRangeLoop) {
          event.preventDefault()
          onCancelRange()
        }
        return
      }

      if (event.shiftKey) return

      if (event.code === 'Space' || event.key === ' ') {
        if (!canControlPlayback || !playback || matchesSelector(target, SPACE_NATIVE_SELECTOR)) return
        event.preventDefault()
        if (playback.playing) playback.controller.pause()
        else playback.controller.play()
        return
      }

      if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') {
        if (!canControlPlayback || !playback || matchesSelector(target, ARROW_NATIVE_SELECTOR)) return
        const direction = event.key === 'ArrowLeft' ? 'previous' : 'next'
        if (hasCaptions && captionNavigation) {
          event.preventDefault()
          captionNavigation.onJump(direction)
          return
        }
        if (playback.duration > 0) {
          event.preventDefault()
          const delta = direction === 'previous' ? -SKIP_SECONDS : SKIP_SECONDS
          const nextTime = Math.max(0, Math.min(playback.controller.currentTime() + delta, playback.duration))
          onSeek(nextTime)
        }
        return
      }

      const code = event.code
      const lowerKey = event.key.toLowerCase()

      if (code === 'KeyR' || lowerKey === 'r') {
        if (!canControlPlayback || !playback || !hasCaptions) return
        const index = nearestCaptionIndex(cues, playback.controller.currentTime(), loopIndex)
        if (index < 0) return
        event.preventDefault()
        onSeek(cues[index].start_seconds)
        if (!playback.playing) playback.controller.play()
        return
      }

      if (code === 'KeyL' || lowerKey === 'l') {
        if (!canControlPlayback || !hasCaptions) return
        if (loopIndex === undefined && !canLoop) return
        event.preventDefault()
        onToggleLoop()
        return
      }

      if (code === 'KeyH' || lowerKey === 'h') {
        if (!hasCaptions) return
        event.preventDefault()
        onToggleCaptions()
        return
      }

      if (code === 'BracketLeft' || event.key === '[' || code === 'BracketRight' || event.key === ']') {
        if (!canControlPlayback || !playback) return
        const direction = (code === 'BracketLeft' || event.key === '[') ? -1 : 1
        const nextRate = stepPlaybackRate(playback.rates, playback.rate, direction)
        if (nextRate === undefined) return
        event.preventDefault()
        playback.controller.setPlaybackRate(nextRate)
        return
      }

      if (code === 'KeyA' || lowerKey === 'a' || code === 'KeyB' || lowerKey === 'b') {
        if (!canControlPlayback || !playback || !hasCaptions) return
        const index = nearestCaptionIndex(cues, playback.controller.currentTime(), loopIndex)
        if (index < 0) return
        event.preventDefault()
        const endpoint: CaptionRangeEndpoint = (code === 'KeyA' || lowerKey === 'a') ? 'start' : 'end'
        onSetRangeEndpoint(endpoint, index)
      }
    }

    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [
    canLoop,
    captionNavigation,
    cues,
    enabled,
    hasRangeDraft,
    hasRangeLoop,
    isBilibili,
    loopIndex,
    offsetEditorOpen,
    onCancelRange,
    onCloseShortcuts,
    onSeek,
    onSetRangeEndpoint,
    onToggleCaptions,
    onToggleLoop,
    onToggleShortcuts,
    playback,
    shortcutsOpen,
  ])
}
