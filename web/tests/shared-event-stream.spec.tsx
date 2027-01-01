import { act, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'

/** Every tab is its own copy of the modules; locks, channels and streams are the browser's. */
type Stream = {
  url: string
  readyState: number
  onopen?: () => void
  onmessage?: (event: { data: string }) => void
  onerror?: () => void
  close: () => void
}
let streams: Stream[]
let hidden: boolean
let boardRevision: number
let boardReads: string[]
let cleanups: (() => void)[]

const open = (kind = '') => streams.filter(s => s.readyState !== 2 && s.url.includes(kind))
const advance = (ms: number) => act(async () => void (await vi.advanceTimersByTimeAsync(ms)))
const settle = () => advance(0)
const board = (workspace: string) => ({
  cards: [{ id: 'card', title: `${workspace} r${boardRevision}`, workspace_id: workspace }],
  session_links: [],
  revision: boardRevision,
})

function fakeLocks() {
  const queues = new Map<string, (() => Promise<void>)[]>()
  return {
    request(name: string, { signal }: { signal: AbortSignal }, grant: () => Promise<void> | void) {
      return new Promise<void>((resolve, reject) => {
        const queue = queues.get(name) ?? []
        queues.set(name, queue)
        let held = false
        const run = async () => {
          held = true
          await grant()
          queue.shift()
          resolve()
          void queue[0]?.()
        }
        queue.push(run)
        signal.addEventListener('abort', () => {
          if (held) return
          queue.splice(queue.indexOf(run), 1)
          reject(new DOMException('Aborted', 'AbortError'))
        })
        if (queue.length === 1) queueMicrotask(() => queue[0] === run && !held && void run())
      })
    },
  }
}

function setHidden(value: boolean) {
  hidden = value
  act(() => void document.dispatchEvent(new Event('visibilitychange')))
}
function deliver(stream: Stream, revision: number, workspace = 'a') {
  boardRevision = revision
  stream.readyState = 1
  const data = JSON.stringify(stream.url.includes('calendar') ? { revision } : board(workspace))
  act(() => {
    stream.onopen?.()
    stream.onmessage?.({ data })
  })
}
async function openTab({ workspace = 'a', user = 'one' }: { workspace?: string; user?: string | null } = {}) {
  vi.resetModules()
  window.history.replaceState({}, '', `/?dt_workspace=${workspace}`)
  const principal = await import('@/lib/recovery-principal')
  const signIn = (id: string) =>
    act(() =>
      principal.updateRecoveryPrincipal({ enabled: true, authenticated: true, user_id: id })
    )
  if (user) signIn(user)
  const calendarStore = await import('@/features/calendar/store/calendar-store')
  const boardStore = await import('@/lib/task-board-store')
  const stopCalendar = calendarStore.startCalendarSync()
  const stopBoard = boardStore.startTaskBoardSync()
  const calendar = renderHook(() => calendarStore.useCalendarRevision())
  const tasks = renderHook(() => boardStore.useTaskBoard())
  let closed = false
  const close = () => {
    if (closed) return
    closed = true
    act(() => {
      stopCalendar()
      stopBoard()
    })
  }
  cleanups.push(close)
  await settle()
  return {
    close,
    signIn,
    calendar: () => calendar.result.current,
    card: () => tasks.result.current.board?.cards[0]?.title,
  }
}

beforeEach(() => {
  vi.useFakeTimers()
  streams = []
  hidden = false
  boardRevision = 1
  boardReads = []
  cleanups = []
  vi.spyOn(document, 'hidden', 'get').mockImplementation(() => hidden)
  Object.defineProperty(navigator, 'locks', { configurable: true, value: fakeLocks() })
  const channels = new Set<{ name: string; onmessage?: (event: { data: unknown }) => void }>()
  vi.stubGlobal(
    'BroadcastChannel',
    class {
      onmessage?: (event: { data: unknown }) => void
      constructor(public name: string) {
        channels.add(this)
      }
      postMessage(data: unknown) {
        for (const peer of channels)
          if (peer !== this && peer.name === this.name)
            queueMicrotask(() => channels.has(peer) && peer.onmessage?.({ data }))
      }
      close() {
        channels.delete(this)
      }
    }
  )
  vi.stubGlobal(
    'EventSource',
    class {
      readyState = 0
      constructor(public url: string) {
        streams.push(this)
      }
      close() {
        this.readyState = 2
      }
    }
  )
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: string) => {
      const url = new URL(input, window.location.origin)
      if (url.pathname !== '/api/task-board') return Response.json({ calendars: [], revision: 0 })
      const workspace = url.searchParams.get('dt_workspace')!
      boardReads.push(workspace)
      return Response.json(board(workspace))
    })
  )
})
afterEach(() => {
  cleanups.forEach(close => close())
  Reflect.deleteProperty(navigator, 'locks')
  vi.useRealTimers()
  vi.unstubAllGlobals()
  window.history.replaceState({}, '', '/')
})

it('holds one stream of each kind however many tabs and workspaces are open', async () => {
  const tabs = []
  for (const workspace of ['a', 'a', 'a', 'b', 'c', 'd', 'e', 'f']) tabs.push(await openTab({ workspace }))
  // Six is all an HTTP/1.1 origin gets; the rest must stay free for ordinary requests.
  expect(open('/calendar/stream')).toHaveLength(1)
  expect(open('/task-board/events')).toHaveLength(1)
  expect(streams).toHaveLength(2)

  deliver(open('/calendar/stream')[0], 7)
  deliver(open('/task-board/events')[0], 7)
  await settle()
  expect(tabs.map(tab => tab.calendar())).toEqual(Array(8).fill(7))
  // The owner shows workspace a: the others learn the revision, never its cards.
  expect(tabs.map(tab => tab.card())).toEqual(
    ['a', 'a', 'a', 'b', 'c', 'd', 'e', 'f'].map(workspace => `${workspace} r7`)
  )
})

it('hands the streams to another tab when the owner closes', async () => {
  const first = await openTab()
  const second = await openTab({ workspace: 'b' })
  open().forEach(stream => deliver(stream, 2))
  await settle()
  first.close()
  await settle()
  expect(open()).toHaveLength(2)
  expect(open('/task-board/events')[0].url).toContain('dt_workspace=b')
  open().forEach(stream => deliver(stream, 3, 'b'))
  await settle()
  expect([second.calendar(), second.card()]).toEqual([3, 'b r3'])
  second.close()
  await settle()
  expect(open()).toHaveLength(0)
})

it('holds nothing while hidden and catches up when shown', async () => {
  const tab = await openTab()
  setHidden(true)
  await settle()
  expect(open()).toHaveLength(0)
  const reads = boardReads.length
  await advance(60_000)
  expect(open()).toHaveLength(0)
  expect(boardReads).toHaveLength(reads)
  setHidden(false)
  await settle()
  expect(open()).toHaveLength(2)
  open().forEach(stream => deliver(stream, 5))
  await settle()
  expect([tab.calendar(), tab.card()]).toEqual([5, 'a r5'])
})

it('never opens a stream for a tab loaded in the background', async () => {
  hidden = true
  await openTab()
  expect(streams).toHaveLength(0)
  setHidden(false)
  await settle()
  expect(open()).toHaveLength(2)
})

it('lets the browser reconnect a dropped stream, polling in every tab meanwhile', async () => {
  await openTab()
  await openTab({ workspace: 'b' })
  open().forEach(stream => deliver(stream, 2))
  await settle()
  boardReads = []
  await advance(9_000)
  expect(boardReads).toEqual([])
  const events = open('/task-board/events')[0]
  events.readyState = 0
  events.onerror?.()
  await advance(3_000)
  expect(boardReads.sort()).toEqual(['a', 'b'])
  expect(open('/task-board/events')).toEqual([events])
  deliver(events, 3)
  await settle()
  boardReads = []
  await advance(9_000)
  expect(boardReads).toEqual([])
})

it('reopens a stream the server refused, starting with another tab', async () => {
  await openTab()
  await openTab({ workspace: 'b' })
  const refuse = (stream: Stream) => {
    stream.readyState = 2
    stream.onerror?.()
  }
  refuse(open('/task-board/events')[0])
  await settle()
  const [next] = open('/task-board/events')
  expect(next.url).toContain('dt_workspace=b')
  refuse(next)
  await settle()
  expect(open('/task-board/events')).toHaveLength(0)
  await advance(15_000)
  expect(open('/task-board/events')).toHaveLength(1)
})

it('keeps accounts apart and moves a tab once its account is known', async () => {
  const one = await openTab({ user: 'one' })
  const shared = open()
  const late = await openTab({ user: null })
  // Not knowing its account, the late tab holds its own streams and hears nothing of the others.
  expect(open()).toHaveLength(4)
  shared.forEach(stream => deliver(stream, 4))
  await settle()
  expect(one.calendar()).toBe(4)
  expect(late.calendar()).toBe(0)
  late.signIn('two')
  await settle()
  expect(open()).toHaveLength(4)
  shared.forEach(stream => deliver(stream, 5))
  await settle()
  expect(one.calendar()).toBe(5)
  expect(late.calendar()).toBe(0)
  late.signIn('one')
  await settle()
  expect(open()).toEqual(shared)
  expect(late.calendar()).toBe(5)
})

it('falls back to one stream per visible tab without Web Locks', async () => {
  Reflect.deleteProperty(navigator, 'locks')
  await openTab()
  await openTab()
  expect(open()).toHaveLength(4)
  setHidden(true)
  expect(open()).toHaveLength(0)
})

it('keeps polling after a hidden tab is shown again without EventSource', async () => {
  vi.stubGlobal('EventSource', undefined)
  const tab = await openTab()
  await advance(3_000)
  setHidden(true)
  await settle()
  boardReads = []
  await advance(60_000)
  expect(boardReads).toEqual([])
  setHidden(false)
  await settle()
  // The refresh on return is one read; only a running poll picks up a later change.
  boardRevision = 9
  boardReads = []
  await advance(9_000)
  expect(boardReads).toEqual(['a', 'a', 'a'])
  expect(tab.card()).toBe('a r9')
})
