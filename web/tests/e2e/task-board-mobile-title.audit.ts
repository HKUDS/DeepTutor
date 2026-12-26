import { writeFileSync } from 'node:fs'
import { expect, test, type Locator, type Page } from '@playwright/test'
import type { TaskBoard, TaskCard } from '../../lib/task-board-api'
import { emptyLearningIndex } from './fixtures/learning-index'
import { sourceModuleInventory } from './fixtures/modules'
import { emptyTaskBoard } from './fixtures/task-board'

const TITLE = 'Review the transaction isolation diagrams before tomorrow’s database seminar'
const STAMP = '2026-12-25T00:00:00Z'
const PHASE = process.env.TASK_BOARD_EVIDENCE_PHASE ?? 'run'

function card(id: string, title: string, status: TaskCard['status'], note: string): TaskCard {
  return {
    id,
    title,
    status,
    note,
    archived: false,
    workspace_id: null,
    due_date: null,
    created_at: STAMP,
    updated_at: STAMP,
  }
}

async function mockBoard(page: Page) {
  let board: TaskBoard = {
    ...emptyTaskBoard,
    cards: [
      card('card-a', 'Read database chapters 1 and 2', 'todo', 'Read the reference examples.'),
      {
        ...card('card-b', TITLE, 'doing', 'Check the notes against the example queries.'),
        due_date: '2026-12-26',
      },
    ],
    revision: 1,
  }
  const updates: unknown[] = []
  await page.addInitScript(() => {
    localStorage.setItem('deeptutor-theme', 'light')
    localStorage.setItem('deeptutor-language', 'en')
    localStorage.setItem('deeptutor.modelgo_sidebar_promo_dismissed_v1', '1')
  })
  await page.route(url => url.pathname.startsWith('/api/'), async route => {
    const request = route.request()
    const path = new URL(request.url()).pathname
    const json = (value: unknown) => route.fulfill({ json: value })
    // This scenario tests the PATCH response, not the board's full-state SSE updates.
    if (path === '/api/task-board/events' || path.endsWith('/stream')) {
      return route.fulfill({ status: 204, body: '' })
    }
    if (path === '/api/task-board') return json(board)
    if (path === '/api/task-board/cards/card-b' && request.method() === 'PATCH') {
      const changes = request.postDataJSON() as Partial<TaskCard>
      updates.push(changes)
      board = {
        ...board,
        revision: board.revision + 1,
        cards: board.cards.map(row => (row.id === 'card-b' ? { ...row, ...changes } : row)),
      }
      return json(board)
    }
    if (path === '/api/modules') return json(sourceModuleInventory)
    if (path === '/api/auth/status')
      return json({ enabled: false, authenticated: true, is_admin: true, role: 'admin' })
    if (path === '/api/settings/ui') return json({ language: 'en', theme: 'light' })
    if (path === '/api/settings')
      return json({ ui: { language: 'en', theme: 'light', response_language: 'en' } })
    if (path === '/api/settings/llm-options') return json({ active: null, options: [] })
    if (path === '/api/settings/workspace/registrations') return json({ workspaces: [] })
    if (path === '/api/dashboard/learning-index') return json(emptyLearningIndex)
    if (path === '/api/imports/chat-history' || path === '/api/sessions')
      return json({ sessions: [] })
    if (path === '/api/mastery-paths/topics/index') return json({ topics: [] })
    if (path === '/api/reading/workspaces/index') return json({ collections: [] })
    if (path === '/api/knowledge-bases/list') return json({ knowledge_bases: [] })
    if (path === '/api/partners' || path === '/api/partner-groups') return json([])
    if (path === '/api/partners/navigation')
      return json({ partners: [], groups: [], sessions: [], unavailable: [] })
    return json({})
  })
  await page.routeWebSocket('**/ws/**', socket => socket.close())
  return updates
}

async function inspectCard(button: Locator) {
  return button.evaluate(node => {
    const edit = node as HTMLButtonElement
    const strong = edit.querySelector('strong')!
    const toolbar = edit.nextElementSibling as HTMLElement
    const text = strong.firstChild!
    const rect = (value: Element) => {
      const { x, y, width, height, top, bottom } = value.getBoundingClientRect()
      return { x, y, width, height, top, bottom }
    }
    const points = Array.from({ length: text.textContent?.length ?? 0 }, (_, index) => {
      const range = document.createRange()
      range.setStart(text, index)
      range.setEnd(text, index + 1)
      const { x, y, width, height } = range.getBoundingClientRect()
      if (width <= 0 || height <= 0) return null
      const cx = x + width / 2
      const cy = y + height / 2
      const hit = document.elementFromPoint(cx, cy)
      return {
        char: text.textContent![index],
        index,
        x,
        y,
        width,
        height,
        cx,
        cy,
        intercepted: !edit.contains(hit),
      }
    }).filter(point => point !== null)
    return {
      title: rect(strong),
      edit: rect(edit),
      toolbar: rect(toolbar),
      opacity: getComputedStyle(toolbar).opacity,
      pointerEvents: getComputedStyle(toolbar).pointerEvents,
      points,
    }
  })
}

test.describe('Task Board touch layout', () => {
  test.use({
    viewport: { width: 390, height: 844 },
    isMobile: true,
    hasTouch: true,
    deviceScaleFactor: 1,
  })

  test('long title is unobstructed while touch actions stay visible and usable', async ({
    page,
  }, info) => {
    const updates = await mockBoard(page)
    await page.goto('/kanban?dt_workspace=', { waitUntil: 'domcontentloaded' })
    const edit = page.getByRole('button', { name: TITLE, exact: true })
    await expect(edit).toBeVisible()
    const article = page.getByRole('article').filter({ has: edit })
    await article.evaluate(el => el.scrollIntoView({ block: 'center', inline: 'nearest' }))
    await page.evaluate(() => document.fonts.ready)
    await expect.poll(() => page.evaluate(() => matchMedia('(hover: none)').matches)).toBe(true)
    await expect.poll(async () => (await inspectCard(edit)).opacity).toBe('1')

    const result = await inspectCard(edit)
    await page.screenshot({ path: info.outputPath(`${PHASE}-task-board-390.png`) })
    writeFileSync(
      info.outputPath(`${PHASE}-task-board-geometry.json`),
      JSON.stringify(result, null, 2)
    )
    expect(result.points.length).toBeGreaterThan(50)
    expect(
      result.points.filter(point => point.intercepted),
      'title character centers must hit the edit button rather than the toolbar'
    ).toEqual([])
    expect(
      result.toolbar.top,
      'touch toolbar must stay outside the editable content'
    ).toBeGreaterThanOrEqual(result.edit.bottom)
    expect(result.pointerEvents).toBe('auto')

    const point = result.points.find(point => point.char.trim())!
    await page.touchscreen.tap(point.cx, point.cy)
    await expect(page.getByRole('textbox', { name: 'Task title' })).toHaveValue(TITLE)
    await page.getByRole('button', { name: 'Cancel', exact: true }).tap()
    await article.getByRole('button', { name: `${TITLE}: Move to Done` }).tap()
    await expect(
      page
        .getByRole('region', { name: 'Done', exact: true })
        .getByRole('button', { name: TITLE, exact: true })
    ).toBeVisible()
    expect(updates).toEqual([{ status: 'done' }])
  })
})

test('pointer desktop keeps the action overlay hidden until hover', async ({ page }) => {
  await mockBoard(page)
  await page.goto('/kanban?dt_workspace=', { waitUntil: 'domcontentloaded' })
  const edit = page.getByRole('button', { name: TITLE, exact: true })
  await expect(edit).toBeVisible()
  const article = page.getByRole('article').filter({ has: edit })
  await article.scrollIntoViewIfNeeded()
  await expect.poll(() => page.evaluate(() => matchMedia('(hover: hover)').matches)).toBe(true)
  await expect.poll(async () => (await inspectCard(edit)).opacity).toBe('0')
  expect((await inspectCard(edit)).pointerEvents).toBe('none')
  await article.hover()
  await expect.poll(async () => (await inspectCard(edit)).opacity).toBe('1')
  expect((await inspectCard(edit)).pointerEvents).toBe('auto')
  await expect(article.getByRole('button', { name: `${TITLE}: Archive` })).toBeEnabled()
})
