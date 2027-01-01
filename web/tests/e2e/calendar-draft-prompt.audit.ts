import { expect, test, type Page } from '@playwright/test'
import { isBackendPath } from '../../lib/proxy-policy'
import { emptyLearningIndex } from './fixtures/learning-index'
import { sourceModuleInventory } from './fixtures/modules'
import { emptyTaskBoard } from './fixtures/task-board'

/**
 * The event editor's "Discard your changes?" prompt, answered in a real browser.
 *
 * A browser submits a form as a click's default action, after React has already
 * re-rendered for that click. jsdom only imitates that order, and it submits
 * nothing on Enter, so whether an answer saves the event is settled here.
 */

const TITLE = 'Weekly sync'
const DRAFT = 'Unsaved draft'

const ui = { theme: 'light', language: 'en', response_language: 'en' }
/** What the shell around the calendar reads while it loads. */
const SHELL: Record<string, unknown> = {
  '/api/auth/status': { enabled: false, authenticated: true, role: 'admin', is_admin: true },
  '/api/capabilities/registered': { capabilities: ['chat'] },
  '/api/dashboard/learning-index': emptyLearningIndex,
  '/api/knowledge-bases/list': { knowledge_bases: [] },
  '/api/mastery-paths/topics/index': { topics: [] },
  '/api/modules': sourceModuleInventory,
  '/api/partners/navigation': { partners: [], groups: [], sessions: [], unavailable: [] },
  '/api/reading/workspaces/index': { collections: [] },
  '/api/sessions': { sessions: [] },
  '/api/settings': { catalog: {}, ui },
  '/api/settings/display': { content_font_scale: 100, content_line_spacing: 'normal' },
  '/api/settings/llm-options': { options: [], active: null },
  '/api/settings/page-customization': {
    chat: { hidden_modes: [], controls: {}, starters: {} },
    learning: { hidden_features: [] },
  },
  '/api/settings/ui': ui,
  '/api/settings/user-profile': { profile: { name: '', bio: '' } },
  '/api/settings/workspace/registrations': { workspaces: [] },
  '/api/system/update': {
    current_version: '0.0.0',
    check_enabled: false,
    checked_at: '',
    cached: true,
    check_error: '',
    update_available: false,
    release: null,
    installation: { mode: 'source', automatic_update: false, command: '', reason: '' },
    launcher_managed: false,
    is_admin: true,
    job: null,
  },
  '/api/task-board': emptyTaskBoard,
}
/** Answered with 204, which tells an EventSource not to reconnect. */
const STREAMS = ['/api/calendar/stream', '/api/task-board/events']

/** Requests no answer was prepared for. All are blocked, and any one fails the test. */
let unexpected: string[]
test.use({ serviceWorkers: 'block' })
test.beforeEach(() => {
  unexpected = []
})
test.afterEach(() => {
  expect(unexpected, 'requests that would have left the test').toEqual([])
})

/**
 * Opens the calendar on made-up data and returns the writes it makes. Only the
 * app's own pages and assets are let through; every backend request, stream and
 * socket is answered here or blocked.
 */
async function openCalendar(page: Page, baseURL: string | undefined) {
  const start = new Date()
  start.setHours(10, 0, 0, 0)
  const iso = start.toISOString()
  const event = {
    id: 'e1',
    event_id: 'e1',
    series_id: null,
    occurrence: iso,
    recurring: false,
    source: 'user',
    reminder_times: [],
    start: iso,
    end: new Date(start.getTime() + 3600_000).toISOString(),
    all_day: false,
    tzid: 'UTC',
    title: TITLE,
    notes: '',
    location: '',
    rrule: null,
    reminders: [],
    color: null,
    calendar_id: 'default',
    task_id: null,
    task_workspace_id: null,
  }
  const calendar = {
    id: 'default',
    name: 'Personal',
    color: '#2f6fde',
    is_default: true,
    visible: true,
    position: 0,
    created_at: '',
    updated_at: '',
  }
  const writes: string[] = []
  await page.addInitScript(() => {
    localStorage.setItem('deeptutor-theme', 'light')
    localStorage.setItem('deeptutor-language', 'en')
    localStorage.setItem('deeptutor.modelgo_sidebar_promo_dismissed_v1', '1')
  })
  const calendarReads: Record<string, unknown> = {
    '/api/calendar/calendars': { calendars: [calendar], revision: 1 },
    '/api/calendar/events': { occurrences: [event], revision: 1 },
    '/api/calendar/layers': { workspace_id: '', reviews: [], automations: [], footprints: [] },
    '/api/calendar/task-blocks': {},
  }
  const answers = { ...SHELL, ...calendarReads }
  const saves = ['POST /api/calendar/events', 'PATCH /api/calendar/events/e1']
  const app = new URL(baseURL ?? '').origin
  // On the context, so a popup or a worker is held to the same rule as the page.
  await page.context().route('**/*', route => {
    const request = route.request()
    const method = request.method()
    const { origin, pathname } = new URL(request.url())
    const call = `${method} ${pathname}`
    if (isBackendPath(pathname)) {
      if (saves.includes(call)) {
        writes.push(`${call} ${request.postData() ?? ''}`)
        return route.fulfill({ json: { revision: 2 } })
      }
      if (method === 'GET' && STREAMS.includes(pathname)) return route.fulfill({ status: 204 })
      if (method === 'GET' && pathname in answers) return route.fulfill({ json: answers[pathname] })
    } else if (origin === app && (method === 'GET' || pathname.startsWith('/__nextjs'))) {
      return route.continue()
    }
    unexpected.push(`${method} ${origin}${pathname}`)
    return route.abort('blockedbyclient')
  })
  // A routed socket never reaches its server. Next's own reload socket is left alone.
  await page.context().routeWebSocket(
    url => !(url.host === new URL(app).host && url.pathname.startsWith('/_next/')),
    socket => {
      const { origin, pathname } = new URL(socket.url())
      unexpected.push(`WebSocket ${origin}${pathname}`)
      return socket.close()
    }
  )
  await page.goto('/calendar')
  return writes
}

const editor = (page: Page) => page.getByRole('dialog', { name: /^(New|Edit) event$/ })
const title = (page: Page) => editor(page).getByRole('textbox', { name: 'Event title' })
const prompt = (page: Page) => page.getByRole('alertdialog', { name: 'Discard your changes?' })

for (const kind of ['new', 'existing'] as const) {
  test.describe(`a changed ${kind} event`, () => {
    let writes: string[]
    test.beforeEach(async ({ page, baseURL }) => {
      writes = await openCalendar(page, baseURL)
      if (kind === 'new') await page.getByRole('button', { name: 'New event' }).click()
      else {
        await page.getByRole('main').getByRole('button', { name: new RegExp(TITLE) }).first().click()
        await page.getByRole('button', { name: 'Edit event' }).click()
      }
      await title(page).fill(DRAFT)
    })

    for (const way of ['Cancel', 'Close', 'Escape'] as const) {
      const leave = (page: Page) =>
        way === 'Escape'
          ? page.keyboard.press('Escape')
          : editor(page).getByRole('button', { name: way, exact: true }).click()

      test(`is still being edited, unsaved, when kept after ${way}`, async ({ page }) => {
        await leave(page)
        const keep = prompt(page).getByRole('button', { name: 'Keep editing' })
        await expect(keep).toBeFocused()
        await keep.click()
        await expect(prompt(page)).toHaveCount(0)
        await expect(title(page)).toBeFocused()
        await expect(title(page)).toHaveValue(DRAFT)
        await page.keyboard.press('End')
        await page.keyboard.type(' goes on')
        // Long enough for a stray save to have been sent and closed the editor.
        await page.waitForTimeout(500)
        await expect(title(page)).toHaveValue(`${DRAFT} goes on`)
        expect(writes).toEqual([])

        await editor(page).getByRole('button', { name: 'Save' }).click()
        await expect(editor(page)).toHaveCount(0)
        expect(writes).toHaveLength(1)
        expect(writes[0]).toContain(kind === 'new' ? 'POST ' : 'PATCH ')
        expect(writes[0]).toContain(`${DRAFT} goes on`)
      })

      test(`is dropped, unsaved, when discarded after ${way}`, async ({ page }) => {
        await leave(page)
        await prompt(page).getByRole('button', { name: 'Discard', exact: true }).click()
        await expect(editor(page)).toHaveCount(0)
        await page.waitForTimeout(500)
        expect(writes).toEqual([])
      })
    }

    test('is not saved by holding Enter on Cancel, but is by pressing it in the title', async ({
      page,
    }) => {
      await editor(page).getByRole('button', { name: 'Cancel' }).focus()
      // Pressing a key that is already down repeats it, as a held key does.
      for (let i = 0; i < 6; i += 1) await page.keyboard.down('Enter')
      await page.keyboard.up('Enter')
      await page.waitForTimeout(500)
      await expect(title(page)).toHaveValue(DRAFT)
      expect(writes).toEqual([])

      if (await prompt(page).count())
        await prompt(page).getByRole('button', { name: 'Keep editing' }).click()
      await title(page).press('Enter')
      await expect(editor(page)).toHaveCount(0)
      expect(writes).toHaveLength(1)
    })
  })
}
