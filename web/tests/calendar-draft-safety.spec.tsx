import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { flushSync } from 'react-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import CalendarPage from '@/features/calendar/components/CalendarPage'
import { setUnsavedDraft } from '@/features/calendar/store/unsaved-draft'
import { addDays, atMinutes, dateKey, startOfDay } from '@/features/calendar/model/dates'
import { setCoveredPath } from '@/lib/page-cover'
import { updateRecoveryPrincipal } from '@/lib/recovery-principal'
import type { Occurrence } from '@/features/calendar/transport/api'

const language = { language: 'en' }
const translate = (key: string, values?: Record<string, unknown>) =>
  key.replace(/{{(\w+)}}/g, (_, k) => String(values?.[k] ?? k))
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: translate, i18n: language }) }))
vi.mock('@/hooks/useActiveWorkspaceId', () => ({ useActiveWorkspaceId: () => '' }))

// Whole-page role queries are slow in jsdom, more so on a busy machine.
vi.setConfig({ testTimeout: 20_000 })

// The calendar store is a module singleton that ignores revisions it has already seen.
let revision = 0
let events: Occurrence[]
let writes: { method: string; path: string; body: Record<string, unknown> | null }[]
/** Decides how the server answers the next write; the default accepts it. */
let answerWrite: () => Promise<Response>

const today = startOfDay(new Date())
const occurrence = (fields: Partial<Occurrence> = {}): Occurrence => ({
  id: 'e1',
  event_id: 'e1',
  series_id: null,
  occurrence: atMinutes(today, 600).toISOString(),
  recurring: false,
  source: 'user',
  reminder_times: [],
  start: atMinutes(today, 600).toISOString(),
  end: atMinutes(today, 660).toISOString(),
  all_day: false,
  tzid: 'UTC',
  title: 'Weekly sync',
  notes: '',
  location: '',
  rrule: null,
  reminders: [],
  color: null,
  calendar_id: 'default',
  task_id: null,
  task_workspace_id: null,
  task_autostart: false,
  ...fields,
})

beforeEach(() => {
  updateRecoveryPrincipal({ enabled: false, authenticated: false })
  setUnsavedDraft(null)
  localStorage.clear()
  events = [occurrence()]
  writes = []
  revision++
  answerWrite = async () => Response.json({ revision: ++revision })
  vi.stubGlobal('EventSource', undefined)
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      const path = new URL(url, 'http://localhost').pathname
      if (init?.method && init.method !== 'GET') {
        writes.push({
          method: init.method,
          path,
          body: init.body ? JSON.parse(String(init.body)) : null,
        })
        return answerWrite()
      }
      if (path === '/api/calendar/calendars')
        return Response.json({
          calendars: [
            {
              id: 'default',
              name: 'Personal',
              color: '#2f6fde',
              is_default: true,
              visible: true,
              position: 0,
              created_at: '',
              updated_at: '',
            },
          ],
          revision,
        })
      if (path === '/api/calendar/events') return Response.json({ occurrences: events, revision })
      if (path === '/api/calendar/layers')
        return Response.json({ workspace_id: '', reviews: [], automations: [], footprints: [] })
      return Response.json({})
    })
  )
})
afterEach(() => {
  cleanup()
  setUnsavedDraft(null)
  setCoveredPath(null)
  vi.unstubAllGlobals()
})

const settle = () => act(async () => void (await new Promise(resolve => setTimeout(resolve, 0))))
const mount = async () => {
  const view = render(<CalendarPage />)
  await waitFor(() => expect(screen.getByRole('button', { name: 'New event' })).toBeEnabled())
  await settle()
  return view
}
/**
 * A click as browsers deliver it: React has re-rendered by the time the button's
 * own default action (submitting its form) runs. `act` would hold that back.
 */
const click = (element: Element, init?: MouseEventInit) => {
  const flush = () => flushSync(() => {})
  window.addEventListener('click', flush, { once: true })
  fireEvent.click(element, init)
  window.removeEventListener('click', flush)
}
/** A whole press, the way a pointer delivers it. */
const press = async (element: Element) => {
  fireEvent.pointerDown(element, { button: 0 })
  fireEvent.pointerUp(element, { button: 0 })
  click(element, { detail: 1 })
  // The popover starts listening for outside presses a tick after it opens.
  await settle()
}
const cell = (key: string) => document.querySelector(`.dt-cal-month [data-cal-day="${key}"]`)!
const otherDay = () => {
  // Mid-month days are always on screen, whichever day the test runs.
  const day = new Date(today.getFullYear(), today.getMonth(), today.getDate() === 14 ? 15 : 14)
  return dateKey(day)
}
const title = () => screen.queryByRole('textbox', { name: 'Event title' })
const type = (value: string) => fireEvent.change(title()!, { target: { value } })
const prompts = () => screen.queryAllByRole('alertdialog', { name: 'Discard your changes?' })
const openNew = async () => press(screen.getByRole('button', { name: 'New event' }))
const openExisting = async () => {
  await press(await screen.findByRole('button', { name: /Weekly sync/ }))
  await press(screen.getByRole('button', { name: 'Edit event' }))
}

describe('a changed event', () => {
  it('is kept when another date is pressed, and only replaced once discarded', async () => {
    await mount()
    await openNew()
    type('Unsaved draft')
    const key = otherDay()
    await press(cell(key))
    expect(prompts()).toHaveLength(1)
    expect(title()).toHaveValue('Unsaved draft')

    // Pressing on does not stack prompts.
    await press(cell(key))
    expect(prompts()).toHaveLength(1)

    await press(screen.getByRole('button', { name: 'Keep editing' }))
    expect(prompts()).toHaveLength(0)
    expect(title()).toHaveValue('Unsaved draft')
    expect(title()).toHaveFocus()

    await press(cell(key))
    await press(screen.getByRole('button', { name: 'Discard' }))
    expect(prompts()).toHaveLength(0)
    expect(title()).toHaveValue('')
    expect(screen.getByLabelText('Starts')).toHaveValue(key)
    expect(writes).toHaveLength(0)
  })

  describe.each([
    ['new', openNew],
    ['existing', openExisting],
  ])('that is %s', (kind, open) => {
    const exits = ['Close', 'Cancel', 'Escape', 'another date']
    const exit = async (way: string) => {
      if (way === 'Escape') fireEvent.keyDown(title()!, { key: 'Escape' })
      else if (way === 'another date') await press(cell(otherDay()))
      else await press(within(screen.getByRole('dialog')).getByRole('button', { name: way }))
    }

    it.each(exits)('goes on being edited, unsaved, when kept after %s', async way => {
      await mount()
      await open()
      type('Unsaved draft')
      await exit(way)
      expect(prompts()).toHaveLength(1)
      const keep = screen.getByRole('button', { name: 'Keep editing' })
      expect(keep).toHaveFocus()
      await press(keep)
      expect(writes).toHaveLength(0)
      expect(prompts()).toHaveLength(0)
      expect(title()).toHaveValue('Unsaved draft')
      expect(title()).toHaveFocus()
      // The pressed button is gone, not turned into the one that saves.
      expect(keep).not.toBeInTheDocument()

      type('Still editing')
      expect(title()).toHaveValue('Still editing')
      expect(writes).toHaveLength(0)
      await press(screen.getByRole('button', { name: 'Save' }))
      await waitFor(() => expect(title()).toBeNull())
      expect(writes).toHaveLength(1)
      expect(writes[0]).toMatchObject(
        kind === 'new'
          ? { method: 'POST', body: { title: 'Still editing' } }
          : { method: 'PATCH', body: { changes: { title: 'Still editing' } } }
      )
    })

    it.each(exits)('is dropped without being saved when discarded after %s', async way => {
      await mount()
      await open()
      type('Unsaved draft')
      await exit(way)
      await press(screen.getByRole('button', { name: 'Discard' }))
      expect(prompts()).toHaveLength(0)
      if (way === 'another date') expect(title()).toHaveValue('')
      else expect(title()).toBeNull()
      expect(writes).toHaveLength(0)
    })
  })

  it('is not submitted by an Enter still held down from another button', async () => {
    await mount()
    await openNew()
    type('Unsaved draft')
    // False once the browser's own handling, submitting the form, is called off.
    const enter = (element: Element, repeat: boolean) =>
      fireEvent.keyDown(element, { key: 'Enter', repeat })
    expect(enter(title()!, true)).toBe(false)
    expect(enter(title()!, false)).toBe(true)
    expect(enter(screen.getByRole('textbox', { name: 'Notes' }), true)).toBe(true)
    expect(writes).toHaveLength(0)
  })

  it('asks on Escape, and a second Escape goes back to editing', async () => {
    await mount()
    await openNew()
    type('Unsaved draft')
    fireEvent.keyDown(title()!, { key: 'Escape' })
    expect(prompts()).toHaveLength(1)
    fireEvent.keyDown(document.activeElement!, { key: 'Escape' })
    expect(prompts()).toHaveLength(0)
    expect(title()).toHaveValue('Unsaved draft')
    expect(writes).toHaveLength(0)
  })

  it('stays open, unprompted, while the calendar moves around it', async () => {
    await mount()
    await openNew()
    type('Unsaved draft')
    for (const button of [
      screen.getAllByRole('button', { name: 'Next' })[0],
      screen.getByRole('button', { name: 'Today' }),
      screen.getByRole('tab', { name: 'Week' }),
      screen.getByRole('tab', { name: 'Month' }),
      screen.getByRole('main'),
    ]) {
      await press(button)
      expect(title()).toHaveValue('Unsaved draft')
      expect(prompts()).toHaveLength(0)
    }
  })

  it('asks before another event, the month picker or a new event takes its place', async () => {
    await mount()
    await openNew()
    type('Unsaved draft')
    const heading = within(screen.getByRole('heading', { level: 2 })).getByRole('button')
    for (const target of [
      screen.getByRole('button', { name: /Weekly sync/ }),
      heading,
      screen.getByRole('button', { name: 'New event' }),
    ]) {
      await press(target)
      expect(prompts()).toHaveLength(1)
      expect(title()).toHaveValue('Unsaved draft')
      await press(screen.getByRole('button', { name: 'Keep editing' }))
    }
    // Discarding carries out what was asked for last.
    await press(screen.getByRole('button', { name: /Weekly sync/ }))
    await press(screen.getByRole('button', { name: 'Discard' }))
    expect(title()).toBeNull()
    expect(screen.getByRole('button', { name: 'Delete event' })).toBeInTheDocument()
  })

  it('protects edits to an existing event the same way', async () => {
    await mount()
    await openExisting()
    fireEvent.change(screen.getByRole('textbox', { name: 'Notes' }), {
      target: { value: 'Bring slides' },
    })
    await press(cell(otherDay()))
    expect(prompts()).toHaveLength(1)
    await press(screen.getByRole('button', { name: 'Keep editing' }))
    expect(screen.getByRole('textbox', { name: 'Notes' })).toHaveValue('Bring slides')
    await press(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(title()).toBeNull())
    expect(writes).toHaveLength(1)
    expect(writes[0]).toMatchObject({
      method: 'PATCH',
      path: '/api/calendar/events/e1',
      body: { changes: { notes: 'Bring slides' } },
    })
  })

  it('comes back after leaving the page, until it is saved', async () => {
    const first = await mount()
    await openExisting()
    type('Renamed sync')
    first.unmount()

    const second = await mount()
    expect(title()).toHaveValue('Renamed sync')
    expect(screen.getByRole('dialog', { name: 'Edit event' })).toBeInTheDocument()
    expect(writes).toHaveLength(0)
    await press(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(title()).toBeNull())
    expect(writes[0]).toMatchObject({ method: 'PATCH', body: { changes: { title: 'Renamed sync' } } })
    second.unmount()

    await mount()
    expect(title()).toBeNull()
  })

  it('never comes back for another account', async () => {
    updateRecoveryPrincipal({ enabled: true, authenticated: true, user_id: 'a' })
    const first = await mount()
    await openNew()
    type('Private plan')
    first.unmount()
    updateRecoveryPrincipal(null)
    updateRecoveryPrincipal({ enabled: true, authenticated: true, user_id: 'b' })
    await mount()
    expect(title()).toBeNull()
  })

  it('warns before the tab closes, only while there is something to lose', async () => {
    const leaves = () => {
      const event = new Event('beforeunload', { cancelable: true })
      window.dispatchEvent(event)
      return !event.defaultPrevented
    }
    await mount()
    await openNew()
    expect(leaves()).toBe(true)
    type('Unsaved draft')
    expect(leaves()).toBe(false)
    type('')
    expect(leaves()).toBe(true)
  })

  it('is not replaced while it is being saved, and survives a failed save', async () => {
    let answer!: (response: Response) => void
    answerWrite = () => new Promise(resolve => (answer = resolve))
    await mount()
    await openNew()
    type('Unsaved draft')
    await press(screen.getByRole('button', { name: 'Save' }))
    await press(cell(otherDay()))
    fireEvent.keyDown(document.body, { key: 'Escape' })
    expect(prompts()).toHaveLength(0)
    expect(title()).toHaveValue('Unsaved draft')
    await act(async () => answer(Response.json({ detail: 'Save failed' }, { status: 500 })))
    expect(await screen.findByRole('alert')).toHaveTextContent('Save failed')
    await press(cell(otherDay()))
    expect(prompts()).toHaveLength(1)
    expect(title()).toHaveValue('Unsaved draft')
  })

  it('ignores Escape meant for Settings, another dialog or the reminder field', async () => {
    await mount()
    await openNew()
    type('Unsaved draft')
    setCoveredPath('/calendar')
    fireEvent.keyDown(document.body, { key: 'Escape' })
    setCoveredPath(null)
    const other = document.body.appendChild(document.createElement('div'))
    other.setAttribute('role', 'dialog')
    fireEvent.keyDown(other, { key: 'Escape' })
    other.remove()
    fireEvent.click(screen.getByRole('button', { name: 'Add reminder' }))
    fireEvent.keyDown(screen.getByRole('spinbutton', { name: 'Minutes before' }), { key: 'Escape' })
    expect(screen.queryByRole('spinbutton', { name: 'Minutes before' })).not.toBeInTheDocument()
    expect(prompts()).toHaveLength(0)
    expect(title()).toHaveValue('Unsaved draft')
  })
})

describe('an unchanged event', () => {
  it('moves to the pressed date without asking', async () => {
    await mount()
    await openNew()
    const key = otherDay()
    await press(cell(key))
    expect(prompts()).toHaveLength(0)
    expect(screen.getByLabelText('Starts')).toHaveValue(key)
  })

  it('counts as unchanged once an edit is typed back', async () => {
    await mount()
    await openExisting()
    type('Something else')
    type('Weekly sync')
    fireEvent.keyDown(title()!, { key: 'Escape' })
    expect(prompts()).toHaveLength(0)
    expect(title()).toBeNull()
  })

  it('closes on an outside press', async () => {
    await mount()
    await openNew()
    await press(screen.getByRole('main'))
    expect(title()).toBeNull()
  })
})

describe('what the cards say', () => {
  it('names a one-off event being edited as an edit, and new or copied ones as new', async () => {
    await mount()
    await openNew()
    const dialog = () => screen.getByRole('dialog')
    expect(dialog()).toHaveAccessibleName('New event')
    expect(within(dialog()).getByText('New event')).toBeInTheDocument()
    await press(screen.getByRole('button', { name: 'Cancel' }))

    await openExisting()
    expect(dialog()).toHaveAccessibleName('Edit event')
    expect(within(dialog()).getByText('Edit event')).toBeInTheDocument()
    expect(within(dialog()).queryByText('New event')).not.toBeInTheDocument()
    await press(screen.getByRole('button', { name: 'Cancel' }))

    await press(screen.getByRole('button', { name: /Weekly sync/ }))
    await press(screen.getByRole('button', { name: 'Duplicate' }))
    expect(within(dialog()).getByText('New event')).toBeInTheDocument()
  })

  it('names the event a deletion is about, and when it is', async () => {
    events = [
      occurrence({ all_day: true, start: dateKey(today), end: dateKey(addDays(today, 1)) }),
    ]
    await mount()
    await press(await screen.findByRole('button', { name: /Weekly sync/ }))
    await press(screen.getByRole('button', { name: 'Delete event' }))
    const dialog = screen.getByRole('dialog')
    expect(dialog).toHaveTextContent('Delete event?')
    expect(dialog).toHaveTextContent('Weekly sync')
    expect(dialog).toHaveTextContent(
      today.toLocaleDateString('en', { month: 'short', day: 'numeric', weekday: 'short' })
    )
    expect(writes).toHaveLength(0)
  })
})
