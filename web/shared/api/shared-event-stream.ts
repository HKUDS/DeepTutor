'use client'

/**
 * Cross-tab, visibility-aware Server-Sent Events subscription.
 *
 * Over HTTP/1.1 browsers allow at most 6 connections per origin across all
 * tabs. Keeping layout-level SSE streams open per tab stalls the app once
 * three tabs are open. This helper elects one visible leader tab per stream
 * key via Web Locks (`navigator.locks`), forwards events to follower tabs
 * over `BroadcastChannel`, and suspends the stream whenever a tab is hidden.
 */

export interface SharedEventStreamOptions {
  /** Stable key used for cross-tab Web Lock and BroadcastChannel coordination. */
  key: string
  /**
   * Account identity (for example `recoveryPrincipal()`). It is part of the lock and channel
   * names so tabs signed in as different users never share a stream. When it is missing the
   * identity is unresolved, so the tab opens its own stream instead of sharing.
   */
  scope?: string | null
  /** SSE endpoint URL passed to `EventSource` with `withCredentials: true`. */
  url: string
  /** Called with each SSE message's raw data on both leader and follower tabs. */
  onMessage: (data: string) => void
  /** Called when SSE is unavailable or errors out so the caller can start fallback polling. */
  onError?: () => void
  /** Called when SSE connects or receives a live message so the caller can stop fallback polling. */
  onOpen?: () => void
  /** Called when the stream is intentionally suspended (e.g. tab hidden) to pause fallback polling. */
  onSuspend?: () => void
  /** Called when a previously hidden tab becomes visible again so the caller can refresh once. */
  onVisible?: () => void
}

type ChannelMessage =
  | { type: 'hello'; senderId: string }
  | { type: 'message'; senderId: string; data: string }
  | { type: 'open'; senderId: string }
  | { type: 'error'; senderId: string }

let instanceSeq = 0

function createSenderId(): string {
  return `${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}-${++instanceSeq}`
}

function isDocumentHidden(): boolean {
  return typeof document !== 'undefined' && Boolean(document.hidden)
}

export function openSharedEventStream(options: SharedEventStreamOptions): () => void {
  let stopped = false
  let wasHidden = isDocumentHidden()
  let activeCleanup: (() => void) | undefined

  const scopedKey = `${encodeURIComponent(options.scope ?? '')}:${options.key}`
  const lockName = `deeptutor:sse:lock:${scopedKey}`
  const channelName = `deeptutor:sse:channel:${scopedKey}`

  if (typeof EventSource === 'undefined') {
    options.onError?.()
    const handleVisibilityWithoutSse = () => {
      if (stopped) return
      if (isDocumentHidden()) {
        wasHidden = true
        options.onSuspend?.()
        return
      }
      if (wasHidden) {
        wasHidden = false
        options.onVisible?.()
      }
    }
    if (typeof document !== 'undefined') {
      document.addEventListener('visibilitychange', handleVisibilityWithoutSse)
    }
    return () => {
      stopped = true
      if (typeof document !== 'undefined') {
        document.removeEventListener('visibilitychange', handleVisibilityWithoutSse)
      }
    }
  }

  const disconnect = () => {
    activeCleanup?.()
    activeCleanup = undefined
  }

  const connect = () => {
    if (stopped || activeCleanup || isDocumentHidden()) return

    let closed = false
    let source: EventSource | null = null
    let sourceState: 'open' | 'error' | undefined
    let releaseLock: (() => void) | undefined
    const senderId = createSenderId()

    let channel: BroadcastChannel | null = null
    if (typeof BroadcastChannel !== 'undefined') {
      try {
        channel = new BroadcastChannel(channelName)
      } catch {
        channel = null
      }
    }

    const locks =
      typeof navigator !== 'undefined' &&
      navigator.locks &&
      typeof navigator.locks.request === 'function'
        ? navigator.locks
        : null
    const canShare = Boolean(channel && locks && options.scope)
    const lockController = canShare ? new AbortController() : null

    const post = (message: ChannelMessage) => {
      if (!channel || closed) return
      try {
        channel.postMessage(message)
      } catch {
        // Ignore if the channel is already closing.
      }
    }

    const openSource = () => {
      if (closed || source) return
      const nextSource = new EventSource(options.url, { withCredentials: true })
      source = nextSource
      nextSource.onmessage = event => {
        if (closed || source !== nextSource) return
        const data = typeof event.data === 'string' ? event.data : String(event.data)
        post({ type: 'message', senderId, data })
        options.onMessage(data)
      }
      nextSource.onopen = () => {
        if (closed || source !== nextSource) return
        sourceState = 'open'
        post({ type: 'open', senderId })
        options.onOpen?.()
      }
      nextSource.onerror = () => {
        if (closed || source !== nextSource) return
        sourceState = 'error'
        post({ type: 'error', senderId })
        options.onError?.()
      }
    }

    const closeSource = () => {
      if (!source) return
      const current = source
      source = null
      current.onmessage = null
      current.onopen = null
      current.onerror = null
      current.close()
    }

    if (canShare && channel && locks && lockController) {
      channel.onmessage = event => {
        if (closed) return
        const payload = event.data as Partial<ChannelMessage> | null | undefined
        if (!payload || typeof payload !== 'object' || payload.senderId === senderId) return
        if (payload.type === 'message' && typeof payload.data === 'string') {
          options.onOpen?.()
          options.onMessage(payload.data)
        } else if (payload.type === 'open') {
          options.onOpen?.()
        } else if (payload.type === 'error') {
          options.onError?.()
        } else if (payload.type === 'hello' && sourceState) {
          post({ type: sourceState, senderId })
        }
      }
      // The leader reports 'open' and 'error' once, so ask for the state this tab may have missed.
      post({ type: 'hello', senderId })

      const fallbackToDirectSource = () => {
        if (closed) return
        if (channel) {
          channel.onmessage = null
          channel.close()
          channel = null
        }
        if (!source) openSource()
      }

      const { signal } = lockController
      let request: Promise<unknown>
      try {
        request = locks.request(lockName, { signal }, () => {
          if (closed || signal.aborted) return
          openSource()
          return new Promise<void>(resolve => {
            releaseLock = resolve
            if (closed || signal.aborted) resolve()
          })
        })
      } catch {
        fallbackToDirectSource()
        request = Promise.resolve()
      }
      void request.catch(() => {
        // AbortError is expected when disconnecting before acquiring the lock.
        // For any other rejection while still active, fall back to a direct stream.
        if (!closed && !signal.aborted) {
          fallbackToDirectSource()
        }
      })
    } else {
      if (channel) {
        channel.close()
        channel = null
      }
      openSource()
    }

    activeCleanup = () => {
      if (closed) return
      closed = true
      lockController?.abort()
      closeSource()
      releaseLock?.()
      releaseLock = undefined
      if (channel) {
        channel.onmessage = null
        channel.close()
        channel = null
      }
    }
  }

  const suspend = () => {
    wasHidden = true
    disconnect()
    options.onSuspend?.()
  }

  const resume = () => {
    if (stopped || isDocumentHidden()) return
    const returning = wasHidden
    wasHidden = false
    if (returning) options.onVisible?.()
    connect()
  }

  const handleVisibilityChange = () => {
    if (stopped) return
    if (isDocumentHidden()) suspend()
    else resume()
  }

  const handlePageHide = () => {
    if (stopped) return
    suspend()
  }

  const handlePageShow = () => {
    if (stopped) return
    resume()
  }

  if (typeof document !== 'undefined') {
    document.addEventListener('visibilitychange', handleVisibilityChange)
  }
  if (typeof window !== 'undefined') {
    window.addEventListener('pagehide', handlePageHide)
    window.addEventListener('pageshow', handlePageShow)
  }

  if (!wasHidden) connect()

  return () => {
    if (stopped) return
    stopped = true
    disconnect()
    if (typeof document !== 'undefined') {
      document.removeEventListener('visibilitychange', handleVisibilityChange)
    }
    if (typeof window !== 'undefined') {
      window.removeEventListener('pagehide', handlePageHide)
      window.removeEventListener('pageshow', handlePageShow)
    }
  }
}
