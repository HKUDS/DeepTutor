// Broadcasts conversation eviction across shell-level surfaces.
//
// `(utility)` pages such as `/space/chat-history` and `/agents` share the
// persistent `ChatRuntimeProvider` mounted in `app/(shell)/layout.tsx`.
// Emitting an eviction event lets those surfaces drop deleted or moved
// transcripts from the chat runtime without coupling UI sections or tests
// directly to `ChatStateAdapterProvider`.

const EVICT_EVENT = 'sessions:evicted'

type EvictionListener = (sessionId: string) => void

export function notifySessionEvicted(sessionId: string): void {
  if (typeof window === 'undefined' || !sessionId) return
  window.dispatchEvent(new CustomEvent<string>(EVICT_EVENT, { detail: sessionId }))
}

export function subscribeSessionEvictions(listener: EvictionListener): () => void {
  if (typeof window === 'undefined') return () => {}
  const handler = (event: Event) => {
    const sessionId = (event as CustomEvent<string>).detail
    if (sessionId) listener(sessionId)
  }
  window.addEventListener(EVICT_EVENT, handler)
  return () => window.removeEventListener(EVICT_EVENT, handler)
}
