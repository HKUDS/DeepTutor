import { useEffect, useRef } from 'react'
import { youtubePlayerController, type PlayerController } from '@/lib/video-player-controller'
import { loadYouTubeApi, type YouTubeNamespace } from '@/lib/youtube-iframe-api'
import type { ReportListeningPlayback } from './ListeningPlaybackControls'
import type { ListeningSource } from './media'

export function YouTubeListeningPlayer({
  source,
  onError,
  onPlayback,
}: {
  source: ListeningSource
  onError: () => void
  onPlayback: ReportListeningPlayback
}) {
  const rootRef = useRef<HTMLDivElement>(null)
  const { video_id: videoId, start_seconds: start } = source

  useEffect(() => {
    const root = rootRef.current
    if (!root) return
    const mount = document.createElement('div')
    root.appendChild(mount)
    let player: InstanceType<YouTubeNamespace['Player']> | undefined
    let controller: PlayerController | undefined
    let cancelled = false
    let failed = false
    let readyTimeout: number | undefined
    let progressTimer: number | undefined
    let playing = false
    let rates: readonly number[] = []

    function reportPlayback() {
      if (!cancelled && !failed && controller) onPlayback(controller, playing, rates)
    }

    function readRates() {
      const availableRates = player?.getAvailablePlaybackRates() ?? []
      if (availableRates.length > 0) rates = availableRates
    }

    function reportError() {
      window.clearTimeout(readyTimeout)
      window.clearInterval(progressTimer)
      if (cancelled || failed) return
      failed = true
      onError()
    }

    void loadYouTubeApi().then((youtube) => {
      if (cancelled) return
      readyTimeout = window.setTimeout(reportError, 12_000)
      player = new youtube.Player(mount, {
        videoId,
        host: 'https://www.youtube.com',
        width: '100%',
        height: '100%',
        playerVars: { origin: window.location.origin, playsinline: 1, rel: 0, start },
        events: {
          onReady: ({ target }) => {
            if (cancelled || failed) return
            window.clearTimeout(readyTimeout)
            controller = youtubePlayerController(target)
            rates = target.getAvailablePlaybackRates()
            reportPlayback()
            progressTimer = window.setInterval(reportPlayback, 250)
          },
          onStateChange: ({ data }) => {
            // Buffering can occur during a seek, so retain the play/pause state.
            if (data !== 3) playing = data === 1
            if (data === 1 || data === 5) readRates()
            reportPlayback()
          },
          onPlaybackRateChange: reportPlayback,
          onError: reportError,
        },
      })
    }).catch(reportError)

    return () => {
      cancelled = true
      window.clearTimeout(readyTimeout)
      window.clearInterval(progressTimer)
      player?.destroy()
      root.replaceChildren()
    }
  }, [videoId, start, onError, onPlayback])

  return <div ref={rootRef} className="absolute inset-0 size-full" />
}
