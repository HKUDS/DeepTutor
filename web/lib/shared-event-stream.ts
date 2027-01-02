import { RECOVERY_PRINCIPAL_CHANGED, recoveryPrincipal } from './recovery-principal'

/**
 * One account-wide revision stream per browser, instead of one per tab.
 *
 * HTTP/1.1 browsers allow about six connections per origin, shared by all of
 * its tabs, and an open EventSource never gives its connection back. Visible
 * tabs therefore elect one owner with a Web Lock: the owner holds the stream
 * and tells the others about new revisions. Hidden tabs never hold it. The
 * browser frees the lock when a tab closes or crashes, and the server opens
 * every stream with the current revision, so a handover misses nothing.
 *
 * Without Web Locks (plain HTTP on a LAN address) each visible tab has to
 * open its own stream.
 */

const RETRY_MS = 15_000
// The constant is absent from EventSource substitutes.
const CLOSED = 2

type Message = { type: 'hello' } | { type: 'state'; live: boolean; revision: number | null }

export interface SharedEventStreamOptions {
  name: string
  url: () => string
  /** A message on this tab's own stream. */
  onData: (data: string) => void
  /** Another tab's stream reported this revision. Payloads stay in their own tab. */
  onRevision: (revision: number) => void
  /** Whether updates are arriving; poll while they are not. Starts as false. */
  onLive: (live: boolean) => void
}

function revisionOf(data: string): number | null {
  try {
    const revision = Number(JSON.parse(data).revision)
    return Number.isFinite(revision) ? revision : null
  } catch {
    return null
  }
}

export function openSharedEventStream(options: SharedEventStreamOptions): () => void {
  let leave: (() => void) | undefined
  let joined: string | null = null
  const join = () => {
    const account = recoveryPrincipal()
    if (leave && account === joined) return
    leave?.()
    joined = account
    leave = joinStream(options, account)
  }
  join()
  window.addEventListener(RECOVERY_PRINCIPAL_CHANGED, join)
  return () => {
    window.removeEventListener(RECOVERY_PRINCIPAL_CHANGED, join)
    leave?.()
    leave = undefined
  }
}

function joinStream(options: SharedEventStreamOptions, account: string | null): () => void {
  const key = `deeptutor:stream:${options.name}:${account ?? 'unresolved'}`
  const locks =
    typeof navigator !== 'undefined' && typeof BroadcastChannel !== 'undefined'
      ? navigator.locks
      : undefined
  // Tabs that do not know their account yet queue for the stream but share nothing.
  const channel = locks && account !== null ? new BroadcastChannel(key) : null
  let left = false
  let live = false
  let revision: number | null = null
  let source: EventSource | null = null
  let retry: ReturnType<typeof setTimeout> | undefined
  /** Withdraws this tab's claim, whether it is still queued or already granted. */
  let withdraw: (() => void) | undefined

  const setLive = (next: boolean) => {
    if (live === next) return
    live = next
    options.onLive(next)
  }
  const announce = () =>
    channel?.postMessage({ type: 'state', live, revision } satisfies Message)

  const connect = () => {
    if (typeof EventSource === 'undefined') return
    const current = new EventSource(options.url(), { withCredentials: true })
    source = current
    current.onopen = () => {
      if (source !== current) return
      setLive(true)
      announce()
    }
    current.onmessage = event => {
      if (source !== current) return
      setLive(true)
      revision = revisionOf(event.data)
      options.onData(event.data)
      announce()
    }
    current.onerror = () => {
      if (source !== current) return
      setLive(false)
      announce()
      // The browser reconnects after a dropped connection, but gives up for
      // good on an HTTP error. Let another tab try, then queue again.
      if (current.readyState !== CLOSED) return
      release()
      retry = setTimeout(claim, RETRY_MS)
    }
  }
  const release = () => {
    clearTimeout(retry)
    retry = undefined
    if (source) {
      source.close()
      source = null
      if (live) {
        setLive(false)
        announce()
      }
    }
    withdraw?.()
    withdraw = undefined
  }
  const claim = () => {
    if (left || document.hidden || withdraw || source) return
    clearTimeout(retry)
    retry = undefined
    if (!locks) {
      connect()
      return
    }
    const queued = new AbortController()
    let free: (() => void) | undefined
    withdraw = () => {
      queued.abort()
      free?.()
    }
    locks
      .request(key, { signal: queued.signal }, () => {
        if (queued.signal.aborted) return
        return new Promise<void>(resolve => {
          free = resolve
          connect()
        })
      })
      .catch(() => {
        // Withdrawn while queued, or refused: the poll covers a refusal.
      })
  }

  if (channel) {
    channel.onmessage = ({ data }: MessageEvent<Message>) => {
      if (left) return
      if (data.type === 'hello') {
        if (source) announce()
      } else if (!source) {
        setLive(data.live)
        if (data.revision !== null) options.onRevision(data.revision)
      }
    }
    channel.postMessage({ type: 'hello' } satisfies Message)
  }
  const visibility = () => {
    if (document.hidden) release()
    else claim()
  }
  document.addEventListener('visibilitychange', visibility)
  claim()

  return () => {
    document.removeEventListener('visibilitychange', visibility)
    release()
    left = true
    channel?.close()
    setLive(false)
  }
}
