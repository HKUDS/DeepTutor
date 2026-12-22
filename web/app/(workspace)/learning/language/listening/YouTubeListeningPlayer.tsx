import { useEffect, useRef } from 'react'
import { youtubePlayerController } from '@/lib/video-player-controller'
import { loadYouTubeApi, type YouTubeNamespace } from '@/lib/youtube-iframe-api'
import type { ListeningPlayerController, ReportListeningPlayback } from './ListeningPlaybackControls'
import type { ListeningSource } from './media'

const PLAYBACK_POLL_MS = 250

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
    let controller: ListeningPlayerController | undefined
    let cancelled = false
    let failed = false
    let readyTimeout: number | undefined
    let progressTimer: number | undefined
    let state = -1
    let playing = false
    let queuedTime: number | null = start > 0 ? start : null
    let progressSample: { time: number; at: number } | undefined
    let rates: readonly number[] = []

    function reportPlayback() {
      if (!cancelled && !failed && controller) onPlayback(controller, playing, rates, state === 0)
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
            const youtubeController = youtubePlayerController(target)
            const currentTime = () => queuedTime ?? youtubeController.currentTime()
            controller = {
              ...youtubeController,
              currentTime,
              progressTime: () => {
                const time = currentTime()
                if (state !== 1) return time
                const now = performance.now()
                if (progressSample?.time !== time) progressSample = { time, at: now }
                const elapsed = Math.min(now - progressSample.at, PLAYBACK_POLL_MS) / 1000
                return time + elapsed * youtubeController.playbackRate()
              },
              seek: (seconds) => {
                progressSample = undefined
                if (playing || state === 2) {
                  youtubeController.seek(seconds)
                } else {
                  // Seeking a cued or ended YouTube video starts playback.
                  queuedTime = seconds
                  target.cueVideoById(videoId, seconds)
                  reportPlayback()
                }
              },
            }
            rates = target.getAvailablePlaybackRates()
            reportPlayback()
            progressTimer = window.setInterval(reportPlayback, PLAYBACK_POLL_MS)
          },
          onStateChange: ({ data }) => {
            // Buffering can occur during a seek, so retain the play/pause state.
            progressSample = undefined
            state = data
            if (data !== 3) playing = data === 1
            if (data === 0 || data === 1 || data === 2) queuedTime = null
            if (data === 1 || data === 5) readRates()
            reportPlayback()
          },
          onPlaybackRateChange: () => {
            progressSample = undefined
            reportPlayback()
          },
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
