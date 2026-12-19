import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { startLinkedTask, startsTaskNow } from '@/features/calendar/model/task-start'
import type { Occurrence } from '@/features/calendar/transport/api'

const start = Date.parse('2026-12-17T09:00:00Z')
const end = Date.parse('2026-12-17T10:00:00Z')

function occurrence(changes: Partial<Occurrence> = {}): Occurrence {
  return {
    id: 'event:2026-12-17T09:00:00Z',
    event_id: 'event',
    series_id: null,
    occurrence: '2026-12-17T09:00:00Z',
    recurring: false,
    calendar_id: 'default',
    title: 'Read chapter 3',
    notes: '',
    location: '',
    all_day: false,
    start: '2026-12-17T09:00:00Z',
    end: '2026-12-17T10:00:00Z',
    tzid: 'UTC',
    rrule: null,
    reminders: [],
    reminder_times: [],
    color: null,
    task_id: 'card',
    task_workspace_id: 'ws',
    task_autostart: true,
    source: 'user',
    ...changes,
  }
}

let card: { id: string; status: string; archived: boolean }
let moves: { url: URL; body: unknown }[]
let failBoard: boolean

beforeEach(() => {
  localStorage.clear()
  card = { id: 'card', status: 'todo', archived: false }
  moves = []
  failBoard = false
  window.history.replaceState({}, '', '/calendar?dt_workspace=')
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: string, init?: RequestInit) => {
      const url = new URL(input, 'http://localhost')
      const board = () =>
        Response.json({
          cards: [
            { title: 'Read', note: '', created_at: '', updated_at: '', due_date: null, ...card },
          ],
          colors: null,
          session_links: [],
          revision: moves.length,
        })
      if (init?.method === 'PATCH') {
        const body = JSON.parse(String(init.body))
        moves.push({ url, body })
        card = { ...card, ...body }
        return board()
      }
      if (failBoard) return Response.json({ detail: 'down' }, { status: 503 })
      return board()
    })
  )
})
afterEach(() => {
  vi.unstubAllGlobals()
  Reflect.deleteProperty(navigator, 'locks')
})

const run = (item = occurrence(), now = start) =>
  startLinkedTask(item, now, new AbortController().signal)

describe('move to In progress at start', () => {
  it('applies only to timed, linked, opted-in instances that are under way', () => {
    expect(startsTaskNow(occurrence(), start)).toBe(true)
    expect(startsTaskNow(occurrence(), end - 1)).toBe(true)
    expect(startsTaskNow(occurrence(), start - 1)).toBe(false)
    // A start missed until after the instance ended no longer moves the card.
    expect(startsTaskNow(occurrence(), end)).toBe(false)
    expect(startsTaskNow(occurrence({ task_autostart: false }), start)).toBe(false)
    expect(
      startsTaskNow(
        occurrence({ all_day: true, start: '2026-12-17', end: '2026-12-18' }),
        Date.parse('2026-12-17T12:00:00Z')
      )
    ).toBe(false)
    expect(startsTaskNow(occurrence({ task_id: null, task_workspace_id: null }), start)).toBe(false)
  })

  it('moves a To do card once, in its own workspace', async () => {
    await run()
    expect(moves).toHaveLength(1)
    expect(moves[0].body).toEqual({ status: 'doing' })
    expect(moves[0].url.pathname).toBe('/api/task-board/cards/card')
    expect(moves[0].url.searchParams.get('dt_workspace')).toBe('ws')
    // Moved back to To do by the learner: this instance leaves it there.
    card.status = 'todo'
    await run(occurrence(), start + 60_000)
    expect(moves).toHaveLength(1)
    // A later instance of the same series is a new start.
    await run(
      occurrence({
        id: 'event:2026-12-24T09:00:00Z',
        start: '2026-12-24T09:00:00Z',
        end: '2026-12-24T10:00:00Z',
      }),
      Date.parse('2026-12-24T09:00:00Z')
    )
    expect(moves).toHaveLength(2)
  })

  it.each([
    ['doing', false],
    ['done', false],
    ['todo', true],
  ])('leaves a %s card (archived: %s) where it is', async (status, archived) => {
    card = { id: 'card', status, archived }
    await run()
    card.status = 'todo'
    card.archived = false
    await run()
    expect(moves).toEqual([])
  })

  it('leaves a missing card alone', async () => {
    await run(occurrence({ task_id: 'gone' }))
    expect(moves).toEqual([])
  })

  it('retries after the board could not be read', async () => {
    failBoard = true
    await expect(run()).rejects.toThrow()
    failBoard = false
    await run()
    expect(moves).toHaveLength(1)
  })

  it('moves the card from only one of several tabs', async () => {
    let tail: Promise<unknown> = Promise.resolve()
    const request = vi.fn((_name: string, callback: () => Promise<void>) => {
      const result = tail.then(callback)
      tail = result.catch(() => {})
      return result
    })
    Object.defineProperty(navigator, 'locks', { value: { request }, configurable: true })
    // Two tabs share localStorage and the browser's lock manager.
    await Promise.all([run(), run()])
    expect(request).toHaveBeenCalledTimes(2)
    expect(new Set(request.mock.calls.map(([name]) => name)).size).toBe(1)
    expect(moves).toHaveLength(1)
  })
})
