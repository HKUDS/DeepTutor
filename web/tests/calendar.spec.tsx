import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import CalendarPage from '@/features/calendar/components/CalendarPage'
import CalendarRuntime from '@/features/calendar/components/CalendarRuntime'
import TaskBoardRuntime from '@/components/tasks/TaskBoardRuntime'
import { DEFAULT_TASK_COLORS } from '@/lib/task-board-api'
import { dateKey, addDays, addMonths, monthWeeks } from '@/features/calendar/model/dates'
import {
  buildRule,
  changeFrequency,
  describeRule,
  detectPreset,
  parseRule,
} from '@/features/calendar/model/recurrence'
import { layoutDay } from '@/features/calendar/model/layout'
import { draftFromOccurrence, draftToInput } from '@/features/calendar/model/draft'
import { setUnsavedDraft } from '@/features/calendar/store/unsaved-draft'
import type { Occurrence } from '@/features/calendar/transport/api'

const language = { language: 'en' }
const translate = (key: string, values?: Record<string, unknown>) =>
  key.replace(/{{(\w+)}}/g, (_, k) => String(values?.[k] ?? k))
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: translate, i18n: language }) }))
vi.mock('@/hooks/useAuthStatus', () => ({
  useAuthStatus: () => ({
    loading: false,
    learningPolicy: null,
    enabled: false,
    authenticated: true,
  }),
}))
vi.mock('@/hooks/useActiveWorkspaceId', () => ({ useActiveWorkspaceId: () => '' }))

let events: Occurrence[]
// Like the server's, the mock revision only grows: the calendar store is a module singleton
// that ignores revisions it has already seen in an earlier test.
let revision = 0
let failSave: boolean
let cards: { id: string; title: string; status: string; workspace_id: string | null }[]
let taskRequests: { method?: string; url: string; body?: unknown }[]
const calendar = {
  id: 'default',
  name: '',
  color: '#2f6fde',
  is_default: true,
  visible: true,
  position: 0,
  created_at: '',
  updated_at: '',
}

beforeEach(() => {
  setUnsavedDraft(null)
  events = []
  failSave = false
  cards = []
  taskRequests = []
  window.history.replaceState({}, '', '/calendar?dt_workspace=')
  vi.stubGlobal('EventSource', undefined)
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      const path = new URL(url, 'http://localhost').pathname
      if (path === '/api/task-board')
        return Response.json({
          cards: cards.map(card => ({
            note: '',
            archived: false,
            created_at: '',
            updated_at: '',
            due_date: null,
            ...card,
          })),
          session_links: [],
          colors: DEFAULT_TASK_COLORS,
          revision: cards.length,
        })
      if (path === '/api/calendar/calendars')
        return Response.json({ calendars: [calendar], revision })
      if (path === '/api/calendar/task-blocks') return Response.json({})
      if (path === '/api/calendar/layers')
        return Response.json({ workspace_id: '', reviews: [], automations: [], footprints: [] })
      if (path === '/api/calendar/export.ics')
        return new Response('BEGIN:VCALENDAR\r\nEND:VCALENDAR\r\n', {
          status: 200,
          headers: {
            'Content-Type': 'text/calendar; charset=utf-8',
            'Content-Disposition': 'attachment; filename="calendar.ics"',
          },
        })
      if (path === '/api/calendar/events' && init?.method === 'POST') {
        if (failSave) return Response.json({ detail: 'Save failed' }, { status: 500 })
        const fields = JSON.parse(String(init.body))
        const id = String(++revision)
        events.push({
          ...fields,
          id,
          event_id: id,
          occurrence: fields.start,
          series_id: null,
          recurring: false,
          reminder_times: [],
        })
        return Response.json({ event: events.at(-1), revision })
      }
      const link = path.match(/^\/api\/calendar\/events\/([^/]+)\/task$/)
      if (link) {
        const body = init?.body ? JSON.parse(String(init.body)) : undefined
        taskRequests.push({ method: init?.method, url, body })
        const event = events.find(item => item.event_id === link[1])!
        if (init?.method === 'POST') {
          cards.push({ id: 'card', title: event.title, status: 'todo', workspace_id: '' })
          event.task_id = 'card'
          event.task_workspace_id = ''
        } else {
          event.task_id = null
          event.task_workspace_id = null
        }
        return Response.json({ task_id: 'card', task_workspace_id: '', revision: ++revision })
      }
      const autostart = path.match(/^\/api\/calendar\/events\/([^/]+)\/task\/autostart$/)
      if (autostart) {
        const body = JSON.parse(String(init?.body))
        taskRequests.push({ method: init?.method, url, body })
        events.find(item => item.event_id === autostart[1])!.task_autostart = body.enabled
        return Response.json({ revision: ++revision })
      }
      if (path === '/api/calendar/events') return Response.json({ occurrences: events, revision })
      if (init?.method === 'DELETE') {
        events = []
        return Response.json({ revision: ++revision, undo_token: 'undo' })
      }
      return Response.json({ revision: ++revision })
    })
  )
})
afterEach(() => vi.unstubAllGlobals())
const mount = () =>
  render(
    <CalendarRuntime>
      <TaskBoardRuntime>
        <CalendarPage />
      </TaskBoardRuntime>
    </CalendarRuntime>
  )

it('creates an event, shows it in the agenda, and deletes it with undo available', async () => {
  mount()
  await waitFor(() => expect(screen.getByRole('button', { name: 'New event' })).toBeEnabled())
  fireEvent.click(screen.getByRole('button', { name: 'New event' }))
  fireEvent.change(screen.getByRole('textbox', { name: 'Event title' }), {
    target: { value: 'Study algebra' },
  })
  fireEvent.click(screen.getByRole('button', { name: 'Save' }))
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  expect(events[0].title).toBe('Study algebra')
  fireEvent.click(screen.getByRole('tab', { name: 'Agenda' }))
  fireEvent.click(await screen.findByRole('button', { name: /Study algebra/ }))
  fireEvent.click(screen.getByRole('button', { name: 'Delete event' }))
  fireEvent.click(screen.getByRole('button', { name: 'Delete' }))
  expect(await screen.findByRole('button', { name: 'Undo' })).toBeInTheDocument()
  expect(events).toHaveLength(0)
})

it('adds an event to the task board and unlinks it while keeping the card', async () => {
  mount()
  await waitFor(() => expect(screen.getByRole('button', { name: 'New event' })).toBeEnabled())
  fireEvent.click(screen.getByRole('button', { name: 'New event' }))
  fireEvent.change(screen.getByRole('textbox', { name: 'Event title' }), {
    target: { value: 'Read chapter 3' },
  })
  fireEvent.click(screen.getByRole('button', { name: 'Save' }))
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  fireEvent.click(screen.getByRole('tab', { name: 'Agenda' }))
  fireEvent.click(await screen.findByRole('button', { name: /Read chapter 3/ }))
  expect(screen.queryByRole('button', { name: 'Unlink' })).not.toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Add to Task Board' }))
  await waitFor(() => expect(taskRequests).toHaveLength(1))
  expect(taskRequests[0]).toMatchObject({
    method: 'POST',
    body: { occurrence: events[0].occurrence, untitled: 'Untitled' },
  })

  fireEvent.click(await screen.findByRole('button', { name: /Read chapter 3/ }))
  expect(await screen.findByText('Time block for “Read chapter 3”')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Add to Task Board' })).not.toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Unlink' }))
  await waitFor(() => expect(taskRequests).toHaveLength(2))
  expect(taskRequests[1].method).toBe('DELETE')
  expect(new URL(taskRequests[1].url, 'http://localhost').searchParams.get('occurrence')).toBe(
    events[0].occurrence
  )
  expect(cards).toHaveLength(1)
  fireEvent.click(await screen.findByRole('button', { name: /Read chapter 3/ }))
  expect(await screen.findByRole('button', { name: 'Add to Task Board' })).toBeInTheDocument()
})

it('offers moving the card to In progress at start only for timed linked events', async () => {
  const timed = new Date(Date.now() + 3600_000)
  const linked = {
    notes: '',
    location: '',
    tzid: 'UTC',
    rrule: null,
    reminders: [],
    reminder_times: [],
    color: null,
    calendar_id: 'default',
    series_id: null,
    recurring: false,
    source: 'user' as const,
    task_id: 'card',
    task_workspace_id: '',
    task_autostart: false,
  }
  cards = [{ id: 'card', title: 'Read chapter 3', status: 'todo', workspace_id: '' }]
  events = [
    {
      ...linked,
      id: 'timed',
      event_id: 'timed',
      title: 'Timed session',
      all_day: false,
      start: timed.toISOString(),
      end: new Date(timed.getTime() + 3600_000).toISOString(),
      occurrence: timed.toISOString(),
    },
    {
      ...linked,
      id: 'day',
      event_id: 'day',
      title: 'All-day session',
      all_day: true,
      start: dateKey(timed),
      end: dateKey(addDays(timed, 1)),
      occurrence: dateKey(timed),
    },
  ]
  mount()
  await waitFor(() => expect(screen.getByRole('button', { name: 'New event' })).toBeEnabled())
  fireEvent.click(screen.getByRole('tab', { name: 'Agenda' }))
  fireEvent.click(await screen.findByRole('button', { name: /All-day session/ }))
  expect(await screen.findByText('Time block for “Read chapter 3”')).toBeInTheDocument()
  expect(
    screen.queryByRole('checkbox', { name: 'Move to In progress at start' })
  ).not.toBeInTheDocument()

  const detail = screen.getByText('Time block for “Read chapter 3”').closest('.dt-cal-detail')
  expect(detail).not.toBeNull()
  fireEvent.click(within(detail as HTMLElement).getByRole('button', { name: 'Close' }))
  fireEvent.click(await screen.findByRole('button', { name: /Timed session/ }))
  const toggle = await screen.findByRole('checkbox', { name: 'Move to In progress at start' })
  expect(toggle).not.toBeChecked()
  fireEvent.click(toggle)
  await waitFor(() => expect(toggle).toBeChecked())
  expect(taskRequests).toEqual([
    {
      method: 'PUT',
      url: '/api/calendar/events/timed/task/autostart?dt_workspace=',
      body: { occurrence: events[0].occurrence, enabled: true },
    },
  ])
})

it('retains the editor draft when saving fails', async () => {
  mount()
  await waitFor(() => expect(screen.getByRole('button', { name: 'New event' })).toBeEnabled())
  fireEvent.click(screen.getByRole('button', { name: 'New event' }))
  fireEvent.change(screen.getByRole('textbox', { name: 'Event title' }), {
    target: { value: 'Keep this draft' },
  })
  failSave = true
  fireEvent.click(screen.getByRole('button', { name: 'Save' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Save failed')
  expect(screen.getByRole('textbox', { name: 'Event title' })).toHaveValue('Keep this draft')
  expect(events).toHaveLength(0)
})

it('exports one calendar and all calendars from the rail', async () => {
  const createObjectURL = vi.fn(() => 'blob:ics')
  const revokeObjectURL = vi.fn()
  const originalCreate = URL.createObjectURL
  const originalRevoke = URL.revokeObjectURL
  URL.createObjectURL = createObjectURL
  URL.revokeObjectURL = revokeObjectURL
  try {
    mount()
    fireEvent.click(await screen.findByRole('button', { name: 'Calendar options' }))
    fireEvent.click(screen.getByRole('menuitem', { name: 'Export .ics' }))
  await waitFor(() =>
    expect(
      vi
        .mocked(fetch)
        .mock.calls.some(
          ([url]) =>
            String(url).includes('/api/calendar/export.ics') && String(url).includes('calendar_id=default')
        )
    ).toBe(true)
  )
  fireEvent.click(screen.getByRole('button', { name: 'Export all calendars' }))
  await waitFor(() =>
    expect(
      vi.mocked(fetch).mock.calls.some(([url]) => {
        const value = String(url)
        return value.includes('/api/calendar/export.ics') && !value.includes('calendar_id=')
      })
    ).toBe(true)
  )
    expect(createObjectURL).toHaveBeenCalled()
  } finally {
    URL.createObjectURL = originalCreate
    URL.revokeObjectURL = originalRevoke
  }
})

it('does not trigger calendar shortcuts while typing in the editor', async () => {
  mount()
  await waitFor(() => expect(screen.getByRole('button', { name: 'New event' })).toBeEnabled())
  fireEvent.keyDown(window, { key: 'c' })
  const title = screen.getByRole('textbox', { name: 'Event title' })
  fireEvent.keyDown(title, { key: 'w' })
  expect(screen.getByRole('tab', { name: 'Month' })).toHaveAttribute('aria-selected', 'true')
  fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Cancel' }))
  await act(async () => {
    fireEvent.keyDown(window, { key: 'w' })
  })
  expect(screen.getByRole('tab', { name: 'Week' })).toHaveAttribute('aria-selected', 'true')
})

it('jumps to a chosen month and year from the toolbar heading and toggles closed', async () => {
  mount()
  await waitFor(() => expect(screen.getByRole('button', { name: 'New event' })).toBeEnabled())
  const heading = screen.getByRole('heading', { level: 2 })
  const toggle = within(heading).getByRole('button')
  fireEvent.click(toggle)
  expect(screen.getByRole('dialog', { name: 'Calendar' })).toBeInTheDocument()
  // Let AnchoredPopover attach its document pointerdown listener before toggling closed.
  await act(async () => {
    await new Promise(resolve => setTimeout(resolve, 0))
  })
  fireEvent.pointerDown(toggle)
  fireEvent.click(toggle)
  expect(screen.queryByRole('dialog', { name: 'Calendar' })).not.toBeInTheDocument()

  fireEvent.click(toggle)
  const dialog = within(screen.getByRole('dialog', { name: 'Calendar' }))
  const currentYear = new Date().getFullYear()
  const targetYear = currentYear + 14
  fireEvent.click(dialog.getByRole('button', { name: String(currentYear) }))
  fireEvent.click(dialog.getByRole('button', { name: 'Next' }))
  fireEvent.click(dialog.getByRole('button', { name: String(targetYear) }))
  fireEvent.click(dialog.getByRole('button', { name: 'Feb' }))
  expect(screen.queryByRole('dialog', { name: 'Calendar' })).not.toBeInTheDocument()
  expect(heading).toHaveTextContent(`February ${targetYear}`)
  await waitFor(() =>
    expect(
      vi.mocked(fetch).mock.calls.some(([url]) => String(url).includes(`${targetYear}-`))
    ).toBe(true)
  )
})

it('picks a month and year from the mini calendar and keeps year synced when stepping', async () => {
  mount()
  await waitFor(() => expect(screen.getByRole('button', { name: 'New event' })).toBeEnabled())
  const rail = within(screen.getByRole('complementary', { name: 'Calendar sidebar' }))
  const currentYear = new Date().getFullYear()
  const prevYear = currentYear - 1

  fireEvent.click(rail.getByRole('button', { name: new RegExp(String(currentYear)) }))
  fireEvent.click(rail.getByRole('button', { name: 'Previous year' }))
  fireEvent.click(rail.getByRole('button', { name: 'Jan' }))
  expect(rail.getByRole('grid', { name: `January ${prevYear}` })).toBeInTheDocument()

  fireEvent.click(rail.getByRole('button', { name: `January ${prevYear}` }))
  fireEvent.click(rail.getByRole('button', { name: 'Previous month' }))
  expect(rail.getByRole('button', { name: String(prevYear - 1) })).toBeInTheDocument()
})

describe('calendar models', () => {
  it('clamps month navigation and covers the leap day once', () => {
    expect(dateKey(addMonths(new Date(2024, 0, 31), 1))).toBe('2024-02-29')
    const days = monthWeeks(new Date(2024, 1, 1), 1)
      .flat()
      .map(dateKey)
    expect(days.filter(day => day === '2024-02-29')).toHaveLength(1)
    expect(new Set(days).size).toBe(days.length)
    expect(dateKey(addDays(new Date(2024, 1, 29), 1))).toBe('2024-03-01')
  })
  it('lays simultaneous events in separate columns and reuses freed width', () => {
    const boxes = layoutDay([
      { id: 'a', start: 60, end: 180 },
      { id: 'b', start: 90, end: 120 },
      { id: 'c', start: 240, end: 300 },
    ])
    expect(boxes.find(b => b.id === 'a')!.left).not.toBe(boxes.find(b => b.id === 'b')!.left)
    expect(boxes.find(b => b.id === 'c')!.width).toBe(1)
  })
  it('preserves custom recurrence parts when editing known fields', () => {
    const rule = parseRule('FREQ=WEEKLY;INTERVAL=2;BYDAY=MO,FR;COUNT=12;WKST=MO')!
    expect(buildRule(rule, false)).toContain('WKST=MO')
    expect(buildRule(rule, false)).toContain('COUNT=12')
  })
  it('preserves BYDAY for monthly and yearly rules', () => {
    for (const text of ['FREQ=MONTHLY;BYDAY=MO,TU', 'FREQ=YEARLY;BYDAY=MO']) {
      const rule = parseRule(text)!
      expect(buildRule(rule, false)).toBe(text)
    }
    // An ordinal monthly weekday still takes the MONTHLY path.
    const ordinal = parseRule('FREQ=MONTHLY;BYDAY=3TH')!
    expect(buildRule(ordinal, false)).toBe('FREQ=MONTHLY;BYDAY=3TH')
  })
  it('preserves imported weekday constraints until the user changes frequency', () => {
    for (const text of ['FREQ=MONTHLY;BYDAY=MO,TU', 'FREQ=YEARLY;BYDAY=1MO', 'FREQ=YEARLY;BYDAY=1MO,2WE']) {
      const rule = parseRule(text)!
      expect(detectPreset(text, new Date(2026, 0, 1))).toBe('custom')
      expect(buildRule(changeFrequency(rule, rule.freq), false)).toBe(text)
      expect(buildRule(changeFrequency(rule, 'WEEKLY'), false)).toBe('FREQ=WEEKLY')
    }
    const weekly = parseRule('FREQ=WEEKLY;BYDAY=MO;COUNT=2')!
    for (const freq of ['MONTHLY', 'YEARLY'] as const) {
      expect(buildRule(changeFrequency(weekly, freq), false)).toBe(`FREQ=${freq};COUNT=2`)
    }
  })
  it('describes monthly and yearly rules that keep a weekday list by their days', () => {
    const start = new Date(2026, 11, 14)
    expect(describeRule('FREQ=MONTHLY;BYDAY=MO,TU', start, 'en', translate)).toBe(
      'Monthly on Monday, Tuesday'
    )
    expect(describeRule('FREQ=MONTHLY;INTERVAL=2;BYDAY=MO,WE,FR', start, 'en', translate)).toBe(
      'Every 2 months on Mon, Wed, Fri'
    )
    expect(describeRule('FREQ=YEARLY;BYDAY=MO', start, 'en', translate)).toBe('Annually on Monday')
    expect(describeRule('FREQ=YEARLY;INTERVAL=2;BYDAY=MO', start, 'en', translate)).toBe(
      'Every 2 years on Monday'
    )
    // Rules without a weekday list keep the start-date wording.
    expect(describeRule('FREQ=MONTHLY', start, 'en', translate)).toBe('Monthly on day 14')
    expect(describeRule('FREQ=YEARLY', start, 'en', translate)).toBe('Annually on December 14')
    // An ordinal monthly weekday keeps its own wording.
    expect(describeRule('FREQ=MONTHLY;BYDAY=3TH', start, 'en', translate)).toBe(
      'Monthly on the third Thursday'
    )
  })
  it('preserves the event timezone when editing from another browser zone', () => {
    const occurrence: Occurrence = {
      id: 'test',
      event_id: 'test',
      series_id: null,
      occurrence: '2026-03-29T07:00:00Z',
      recurring: false,
      source: 'user',
      reminder_times: [],
      start: '2026-03-29T07:00:00Z',
      end: '2026-03-29T08:00:00Z',
      all_day: false,
      tzid: 'Europe/Berlin',
      title: 'Meeting',
      notes: '',
      location: '',
      rrule: null,
      reminders: [],
      color: null,
      calendar_id: 'default',
      task_id: null,
      task_workspace_id: null,
      task_autostart: false,
    }
    expect(draftToInput(draftFromOccurrence(occurrence)).tzid).toBe('Europe/Berlin')
  })
})

it('drops weekly BYDAY when the editor switches to monthly or yearly', () => {
  const weekly = parseRule('FREQ=WEEKLY;BYDAY=TH')!
  const monthly = changeFrequency(weekly, 'MONTHLY')
  expect(monthly.byDay).toEqual([])
  expect(buildRule(monthly, false)).toBe('FREQ=MONTHLY')

  const yearly = changeFrequency(weekly, 'YEARLY')
  expect(yearly.byDay).toEqual([])
  expect(buildRule(yearly, false)).toBe('FREQ=YEARLY')
})
