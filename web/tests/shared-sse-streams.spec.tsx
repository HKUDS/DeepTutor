import { act, cleanup, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { DEFAULT_TASK_COLORS, type TaskBoard } from '@/lib/task-board-api'

interface FakeStreamInstance {
  url: string
  withCredentials: boolean
  closed: boolean
  onmessage: ((event: MessageEvent<string>) => void) | null
  onopen: (() => void) | null
  onerror: (() => void) | null
  close: ReturnType<typeof vi.fn>
  emitMessage: (payload: unknown) => void
  emitOpen: () => void
  emitError: () => void
}

function createFakeEventSource() {
  const all: FakeStreamInstance[] = []
  class FakeEventSource {
    url: string
    withCredentials: boolean
    closed = false
    onmessage: ((event: MessageEvent<string>) => void) | null = null
    onopen: (() => void) | null = null
    onerror: (() => void) | null = null
    close = vi.fn(() => {
      this.closed = true
    })

    constructor(url: string, init?: { withCredentials?: boolean }) {
      this.url = url
      this.withCredentials = Boolean(init?.withCredentials)
      all.push(this)
    }

    emitMessage(payload: unknown) {
      const data = typeof payload === 'string' ? payload : JSON.stringify(payload)
      this.onmessage?.({ data } as MessageEvent<string>)
    }

    emitOpen() {
      this.onopen?.()
    }

    emitError() {
      this.onerror?.()
    }
  }

  return {
    EventSource: FakeEventSource,
    all,
    open: () => all.filter(stream => !stream.closed),
    openFor: (substring: string) => all.filter(stream => !stream.closed && stream.url.includes(substring)),
  }
}

function createFakeBroadcastChannel() {
  const channels = new Map<string, Set<FakeBroadcastChannel>>()

  class FakeBroadcastChannel {
    readonly name: string
    closed = false
    onmessage: ((event: MessageEvent) => void) | null = null

    constructor(name: string) {
      this.name = name
      let peers = channels.get(name)
      if (!peers) {
        peers = new Set()
        channels.set(name, peers)
      }
      peers.add(this)
    }

    postMessage(data: unknown) {
      if (this.closed) throw new Error('BroadcastChannel is closed')
      const peers = channels.get(this.name)
      if (!peers) return
      for (const peer of [...peers]) {
        if (peer === this || peer.closed) continue
        peer.onmessage?.({ data: structuredClone(data) } as MessageEvent)
      }
    }

    close() {
      this.closed = true
      channels.get(this.name)?.delete(this)
    }
  }

  return { BroadcastChannel: FakeBroadcastChannel, channels }
}

interface LockWaiter {
  callback: (lock: { name: string; mode: 'exclusive' }) => unknown
  resolve: (value: unknown) => void
  reject: (reason?: unknown) => void
  signal?: AbortSignal
  onAbort?: () => void
}

function createFakeLockManager() {
  const held = new Set<string>()
  const queues = new Map<string, LockWaiter[]>()

  const pump = (name: string) => {
    if (held.has(name)) return
    const queue = queues.get(name)
    while (queue && queue.length > 0) {
      const next = queue.shift()!
      if (next.onAbort && next.signal) {
        next.signal.removeEventListener('abort', next.onAbort)
      }
      if (next.signal?.aborted) continue
      held.add(name)
      Promise.resolve()
        .then(() => next.callback({ name, mode: 'exclusive' }))
        .then(
          value => {
            held.delete(name)
            next.resolve(value)
            pump(name)
          },
          error => {
            held.delete(name)
            next.reject(error)
            pump(name)
          }
        )
      return
    }
  }

  return {
    held,
    request(
      name: string,
      optionsOrCallback: { signal?: AbortSignal } | ((lock: { name: string; mode: 'exclusive' }) => unknown),
      maybeCallback?: (lock: { name: string; mode: 'exclusive' }) => unknown
    ) {
      const options = typeof optionsOrCallback === 'function' ? {} : optionsOrCallback
      const callback = typeof optionsOrCallback === 'function' ? optionsOrCallback : maybeCallback!
      const signal = options.signal

      return new Promise((resolve, reject) => {
        if (signal?.aborted) {
          reject(new DOMException('The lock request is aborted.', 'AbortError'))
          return
        }
        const waiter: LockWaiter = { callback, resolve, reject, signal }
        let queue = queues.get(name)
        if (!queue) {
          queue = []
          queues.set(name, queue)
        }
        queue.push(waiter)
        if (signal) {
          waiter.onAbort = () => {
            const idx = queue!.indexOf(waiter)
            if (idx !== -1) {
              queue!.splice(idx, 1)
              reject(new DOMException('The lock request is aborted.', 'AbortError'))
            }
          }
          signal.addEventListener('abort', waiter.onAbort, { once: true })
        }
        pump(name)
      })
    },
  }
}

function makeBoard(workspace: string, title: string, revision: number): TaskBoard {
  return {
    cards: [
      {
        id: `${workspace}-1`,
        title,
        note: '',
        due_date: null,
        status: 'todo',
        archived: false,
        workspace_id: workspace || null,
        created_at: '',
        updated_at: '',
      },
    ],
    colors: DEFAULT_TASK_COLORS,
    session_links: [],
    revision,
  }
}

async function loadTabModules(userId: string | null = 'same-user') {
  vi.resetModules()
  const [calendar, taskBoard, principal] = await Promise.all([
    import('@/features/calendar/store/calendar-store'),
    import('@/lib/task-board-store'),
    import('@/lib/recovery-principal'),
  ])
  principal.updateRecoveryPrincipal(
    userId === null ? null : { enabled: true, authenticated: true, user_id: userId }
  )
  return { calendar, taskBoard }
}

async function flushMicrotasks() {
  await act(async () => {
    await Promise.resolve()
    await Promise.resolve()
    await Promise.resolve()
  })
}

let docHidden = false
let streams: ReturnType<typeof createFakeEventSource>
let locks: ReturnType<typeof createFakeLockManager>
let stoppers: Array<() => void>
let calendarFetchCount = 0
let taskBoardFetchCount = 0

function setDocumentHidden(hidden: boolean) {
  docHidden = hidden
  document.dispatchEvent(new Event('visibilitychange'))
}

function setLocks(value: unknown) {
  Object.defineProperty(navigator, 'locks', {
    configurable: true,
    value,
  })
}

beforeEach(() => {
  docHidden = false
  stoppers = []
  calendarFetchCount = 0
  taskBoardFetchCount = 0
  Object.defineProperty(document, 'hidden', {
    configurable: true,
    get: () => docHidden,
  })
  streams = createFakeEventSource()
  locks = createFakeLockManager()
  const broadcast = createFakeBroadcastChannel()
  vi.stubGlobal('EventSource', streams.EventSource)
  vi.stubGlobal('BroadcastChannel', broadcast.BroadcastChannel)
  setLocks(locks)
  window.history.replaceState({}, '', '/chat?dt_workspace=study')
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: string) => {
      const url = new URL(input, window.location.origin)
      if (url.pathname === '/api/calendar/calendars') {
        calendarFetchCount++
        return Response.json({ calendars: [], revision: calendarFetchCount })
      }
      if (url.pathname === '/api/task-board') {
        taskBoardFetchCount++
        const workspace = url.searchParams.get('dt_workspace') ?? ''
        return Response.json(makeBoard(workspace, `Fetched ${workspace || 'general'}`, 1))
      }
      return Response.json({})
    })
  )
})

afterEach(() => {
  vi.useRealTimers()
  cleanup()
  for (const stop of stoppers.splice(0)) stop()
  vi.unstubAllGlobals()
  delete (document as unknown as Record<string, unknown>).hidden
  delete (navigator as unknown as Record<string, unknown>).locks
  window.history.replaceState({}, '', '/')
})

describe('shared SSE streams across tabs and tab visibility', () => {
  it('holds only one calendar stream and one task-board stream across three open tabs and broadcasts updates', async () => {
    const tab1 = await loadTabModules()
    const tab2 = await loadTabModules()
    const tab3 = await loadTabModules()

    function View({
      id,
      tab,
    }: {
      id: string
      tab: Awaited<ReturnType<typeof loadTabModules>>
    }) {
      const revision = tab.calendar.useCalendarRevision()
      const { board } = tab.taskBoard.useTaskBoard()
      return (
        <div>
          <output data-testid={`cal-${id}`}>{revision}</output>
          <output data-testid={`tb-${id}`}>{board?.cards[0]?.title ?? ''}</output>
        </div>
      )
    }

    render(
      <>
        <View id="1" tab={tab1} />
        <View id="2" tab={tab2} />
        <View id="3" tab={tab3} />
      </>
    )

    stoppers.push(tab1.calendar.startCalendarSync(), tab1.taskBoard.startTaskBoardSync())
    stoppers.push(tab2.calendar.startCalendarSync(), tab2.taskBoard.startTaskBoardSync())
    stoppers.push(tab3.calendar.startCalendarSync(), tab3.taskBoard.startTaskBoardSync())

    await flushMicrotasks()

    expect(streams.openFor('/api/calendar/stream')).toHaveLength(1)
    expect(streams.openFor('/api/task-board/events')).toHaveLength(1)
    expect(streams.open()).toHaveLength(2)

    const calendarStream = streams.openFor('/api/calendar/stream')[0]
    const taskStream = streams.openFor('/api/task-board/events')[0]

    await act(async () => {
      calendarStream.emitMessage({ revision: 7 })
      taskStream.emitMessage(makeBoard('study', 'Broadcasted card', 5))
    })

    expect(screen.getByTestId('cal-1')).toHaveTextContent('7')
    expect(screen.getByTestId('cal-2')).toHaveTextContent('7')
    expect(screen.getByTestId('cal-3')).toHaveTextContent('7')
    expect(screen.getByTestId('tb-1')).toHaveTextContent('Broadcasted card')
    expect(screen.getByTestId('tb-2')).toHaveTextContent('Broadcasted card')
    expect(screen.getByTestId('tb-3')).toHaveTextContent('Broadcasted card')
  })

  it('promotes a follower tab to leader when the leader closes', async () => {
    const tab1 = await loadTabModules()
    const tab2 = await loadTabModules()
    const tab3 = await loadTabModules()

    function View({
      id,
      tab,
    }: {
      id: string
      tab: Awaited<ReturnType<typeof loadTabModules>>
    }) {
      const revision = tab.calendar.useCalendarRevision()
      const { board } = tab.taskBoard.useTaskBoard()
      return (
        <div>
          <output data-testid={`cal-${id}`}>{revision}</output>
          <output data-testid={`tb-${id}`}>{board?.cards[0]?.title ?? ''}</output>
        </div>
      )
    }

    render(
      <>
        <View id="1" tab={tab1} />
        <View id="2" tab={tab2} />
        <View id="3" tab={tab3} />
      </>
    )

    const stopCal1 = tab1.calendar.startCalendarSync()
    const stopTb1 = tab1.taskBoard.startTaskBoardSync()
    stoppers.push(
      tab2.calendar.startCalendarSync(),
      tab2.taskBoard.startTaskBoardSync(),
      tab3.calendar.startCalendarSync(),
      tab3.taskBoard.startTaskBoardSync()
    )

    await flushMicrotasks()

    const firstCal = streams.openFor('/api/calendar/stream')[0]
    const firstTb = streams.openFor('/api/task-board/events')[0]

    await act(async () => {
      stopCal1()
      stopTb1()
    })
    expect(firstCal.closed).toBe(true)
    expect(firstTb.closed).toBe(true)

    await waitFor(() => {
      expect(streams.openFor('/api/calendar/stream')).toHaveLength(1)
      expect(streams.openFor('/api/task-board/events')).toHaveLength(1)
    })

    const nextCal = streams.openFor('/api/calendar/stream')[0]
    const nextTb = streams.openFor('/api/task-board/events')[0]
    expect(nextCal).not.toBe(firstCal)
    expect(nextTb).not.toBe(firstTb)

    await act(async () => {
      nextCal.emitMessage({ revision: 12 })
      nextTb.emitMessage(makeBoard('study', 'After failover', 9))
    })

    expect(screen.getByTestId('cal-2')).toHaveTextContent('12')
    expect(screen.getByTestId('cal-3')).toHaveTextContent('12')
    expect(screen.getByTestId('tb-2')).toHaveTextContent('After failover')
    expect(screen.getByTestId('tb-3')).toHaveTextContent('After failover')
  })

  it('keys task-board leadership and broadcast channels by workspace while sharing one calendar stream', async () => {
    const tabA1 = await loadTabModules()
    const tabA2 = await loadTabModules()
    const tabB = await loadTabModules()

    function View({
      id,
      tab,
    }: {
      id: string
      tab: Awaited<ReturnType<typeof loadTabModules>>
    }) {
      const { board } = tab.taskBoard.useTaskBoard()
      return <output data-testid={`tb-${id}`}>{board?.cards[0]?.title ?? ''}</output>
    }

    render(
      <>
        <View id="a1" tab={tabA1} />
        <View id="a2" tab={tabA2} />
        <View id="b" tab={tabB} />
      </>
    )

    window.history.replaceState({}, '', '/chat?dt_workspace=alpha')
    stoppers.push(tabA1.calendar.startCalendarSync(), tabA1.taskBoard.startTaskBoardSync())
    stoppers.push(tabA2.calendar.startCalendarSync(), tabA2.taskBoard.startTaskBoardSync())

    window.history.replaceState({}, '', '/chat?dt_workspace=beta')
    stoppers.push(tabB.calendar.startCalendarSync(), tabB.taskBoard.startTaskBoardSync())

    await flushMicrotasks()

    expect(streams.openFor('/api/calendar/stream')).toHaveLength(1)
    expect(streams.openFor('/api/task-board/events')).toHaveLength(2)

    const alphaStream = streams.openFor('/api/task-board/events?dt_workspace=alpha')[0]
    const betaStream = streams.openFor('/api/task-board/events?dt_workspace=beta')[0]
    expect(alphaStream).toBeDefined()
    expect(betaStream).toBeDefined()

    await act(async () => {
      alphaStream.emitMessage(makeBoard('alpha', 'Alpha update', 4))
      betaStream.emitMessage(makeBoard('beta', 'Beta update', 4))
    })

    expect(screen.getByTestId('tb-a1')).toHaveTextContent('Alpha update')
    expect(screen.getByTestId('tb-a2')).toHaveTextContent('Alpha update')
    expect(screen.getByTestId('tb-b')).toHaveTextContent('Beta update')
  })

  it('never shares streams between tabs signed in as different users', async () => {
    const userA = await loadTabModules('user-a')
    const userB = await loadTabModules('user-b')

    stoppers.push(userA.calendar.startCalendarSync(), userA.taskBoard.startTaskBoardSync())
    stoppers.push(userB.calendar.startCalendarSync(), userB.taskBoard.startTaskBoardSync())
    await flushMicrotasks()

    expect(streams.openFor('/api/calendar/stream')).toHaveLength(2)
    expect(streams.openFor('/api/task-board/events')).toHaveLength(2)
  })

  it('opens a direct stream per tab while the account identity is unresolved', async () => {
    const unresolvedA = await loadTabModules(null)
    const unresolvedB = await loadTabModules(null)

    stoppers.push(unresolvedA.calendar.startCalendarSync())
    stoppers.push(unresolvedB.calendar.startCalendarSync())
    await flushMicrotasks()

    expect(streams.openFor('/api/calendar/stream')).toHaveLength(2)
  })

  it('closes streams and releases locks when a tab is hidden, then refreshes and reconnects when shown', async () => {
    const tab = await loadTabModules()

    stoppers.push(tab.calendar.startCalendarSync(), tab.taskBoard.startTaskBoardSync())
    await flushMicrotasks()

    expect(streams.openFor('/api/calendar/stream')).toHaveLength(1)
    expect(streams.openFor('/api/task-board/events')).toHaveLength(1)
    expect(locks.held.size).toBe(2)

    const calBefore = calendarFetchCount
    const tbBefore = taskBoardFetchCount

    await act(async () => {
      setDocumentHidden(true)
    })
    await flushMicrotasks()

    expect(streams.open()).toHaveLength(0)
    expect(locks.held.size).toBe(0)

    await act(async () => {
      setDocumentHidden(false)
    })
    await flushMicrotasks()

    expect(streams.openFor('/api/calendar/stream')).toHaveLength(1)
    expect(streams.openFor('/api/task-board/events')).toHaveLength(1)
    expect(calendarFetchCount).toBeGreaterThan(calBefore)
    expect(taskBoardFetchCount).toBeGreaterThan(tbBefore)
  })

  it('does not open streams while a tab starts hidden, and connects once visible', async () => {
    docHidden = true
    const tab = await loadTabModules()

    stoppers.push(tab.calendar.startCalendarSync(), tab.taskBoard.startTaskBoardSync())
    await flushMicrotasks()

    expect(streams.open()).toHaveLength(0)
    expect(locks.held.size).toBe(0)

    const calBefore = calendarFetchCount
    const tbBefore = taskBoardFetchCount

    await act(async () => {
      setDocumentHidden(false)
    })
    await flushMicrotasks()

    expect(streams.openFor('/api/calendar/stream')).toHaveLength(1)
    expect(streams.openFor('/api/task-board/events')).toHaveLength(1)
    expect(calendarFetchCount).toBeGreaterThan(calBefore)
    expect(taskBoardFetchCount).toBeGreaterThan(tbBefore)
  })

  it('still closes hidden streams and reconnects on visibility when Web Locks are unavailable', async () => {
    setLocks(undefined)
    const tab = await loadTabModules()

    stoppers.push(tab.calendar.startCalendarSync(), tab.taskBoard.startTaskBoardSync())
    await flushMicrotasks()

    expect(streams.openFor('/api/calendar/stream')).toHaveLength(1)
    expect(streams.openFor('/api/task-board/events')).toHaveLength(1)

    await act(async () => {
      setDocumentHidden(true)
    })
    await flushMicrotasks()

    expect(streams.open()).toHaveLength(0)

    await act(async () => {
      setDocumentHidden(false)
    })
    await flushMicrotasks()

    expect(streams.openFor('/api/calendar/stream')).toHaveLength(1)
    expect(streams.openFor('/api/task-board/events')).toHaveLength(1)
  })

  it('closes streams and releases locks on pagehide and resumes on pageshow', async () => {
    const tab = await loadTabModules()

    stoppers.push(tab.calendar.startCalendarSync(), tab.taskBoard.startTaskBoardSync())
    await flushMicrotasks()

    expect(streams.open()).toHaveLength(2)
    expect(locks.held.size).toBe(2)

    const calBefore = calendarFetchCount
    const tbBefore = taskBoardFetchCount

    await act(async () => {
      window.dispatchEvent(new Event('pagehide'))
    })
    await flushMicrotasks()

    expect(streams.open()).toHaveLength(0)
    expect(locks.held.size).toBe(0)

    await act(async () => {
      window.dispatchEvent(new Event('pageshow'))
    })
    await flushMicrotasks()

    expect(streams.openFor('/api/calendar/stream')).toHaveLength(1)
    expect(streams.openFor('/api/task-board/events')).toHaveLength(1)
    expect(calendarFetchCount).toBeGreaterThan(calBefore)
    expect(taskBoardFetchCount).toBeGreaterThan(tbBefore)
  })

  it('polls in a tab that joins after the shared stream failed, until the stream recovers', async () => {
    const leader = await loadTabModules()
    const late = await loadTabModules()

    // The leader's own fallback runs on real timers, so only the late tab polls below.
    stoppers.push(leader.calendar.startCalendarSync())
    await flushMicrotasks()
    const [stream] = streams.openFor('/api/calendar/stream')
    stream.emitError()

    vi.useFakeTimers()
    stoppers.push(late.calendar.startCalendarSync())
    await vi.advanceTimersByTimeAsync(0)
    const fetchesAfterJoin = calendarFetchCount

    await vi.advanceTimersByTimeAsync(15_000)
    expect(calendarFetchCount).toBe(fetchesAfterJoin + 1)
    expect(streams.openFor('/api/calendar/stream')).toEqual([stream])

    stream.emitOpen()
    await vi.advanceTimersByTimeAsync(30_000)
    expect(calendarFetchCount).toBe(fetchesAfterJoin + 1)
  })

  it('skips a closed follower when handing off leadership and falls back if Web Locks reject', async () => {
    const tab1 = await loadTabModules()
    const tab2 = await loadTabModules()
    const tab3 = await loadTabModules()

    const stop1 = tab1.calendar.startCalendarSync()
    const stop2 = tab2.calendar.startCalendarSync()
    const stop3 = tab3.calendar.startCalendarSync()
    stoppers.push(stop3)

    await flushMicrotasks()
    expect(streams.openFor('/api/calendar/stream')).toHaveLength(1)

    // Follower 2 closes before ever acquiring the lock; leader 1 then closes.
    stop2()
    stop1()

    await waitFor(() => {
      expect(streams.openFor('/api/calendar/stream')).toHaveLength(1)
    })
    stop3()
    expect(streams.openFor('/api/calendar/stream')).toHaveLength(0)

    // If navigator.locks.request rejects (e.g. restricted context), fall back cleanly.
    setLocks({
      request: () => Promise.reject(new DOMException('Blocked', 'SecurityError')),
    })
    const tab4 = await loadTabModules()
    stoppers.push(tab4.calendar.startCalendarSync())
    await waitFor(() => {
      expect(streams.openFor('/api/calendar/stream')).toHaveLength(1)
    })
  })
})
