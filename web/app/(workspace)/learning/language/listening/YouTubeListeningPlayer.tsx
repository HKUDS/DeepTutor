import { useEffect, useRef } from 'react'
import { loadYouTubeApi, type YouTubeNamespace } from '@/lib/youtube-iframe-api'
import type { ListeningSource } from './media'

export function YouTubeListeningPlayer({
  source,
  onError,
}: {
  source: ListeningSource
  onError: () => void
}) {
  const rootRef = useRef<HTMLDivElement>(null)
  const { video_id: videoId, start_seconds: start } = source

  useEffect(() => {
    const root = rootRef.current
    if (!root) return
    const mount = document.createElement('div')
    root.appendChild(mount)
    let player: InstanceType<YouTubeNamespace['Player']> | undefined
    let cancelled = false
    let readyTimeout: number | undefined

    function reportError() {
      window.clearTimeout(readyTimeout)
      if (!cancelled) onError()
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
          onReady: () => window.clearTimeout(readyTimeout),
          onError: reportError,
        },
      })
    }).catch(reportError)

    return () => {
      cancelled = true
      window.clearTimeout(readyTimeout)
      player?.destroy()
      root.replaceChildren()
    }
  }, [videoId, start, onError])

  return <div ref={rootRef} className="absolute inset-0 size-full" />
}
