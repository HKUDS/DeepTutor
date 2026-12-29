import { expect, test, type Page } from '@playwright/test'
import { sourceModuleInventory } from './fixtures/modules'

/* The notebook with every API answered here: no backend, no model provider. */
const PAGE_ID = 'abcdef123456'
const SESSION_ID = 'notebook-dito-failed'
const TITLE = '【产品测试】概率学习笔记'
const KEY_FRAGMENT = '****9f3c'
const selection = { profile_id: 'p1', model_id: 'm1' }

const doc = {
  id: PAGE_ID,
  title: TITLE,
  content: '',
  blocks: [
    { id: 'intro', type: 'paragraph', props: {}, content: [{ type: 'text', text: 'Fractions', styles: {} }], children: [] },
    { id: 'item', type: 'bulletListItem', props: {}, content: [{ type: 'text', text: 'Half', styles: {} }], children: [] },
    { id: 'empty', type: 'paragraph', props: {}, content: [], children: [] },
  ],
  parent_id: null,
  icon: '',
  cover: '',
  pinned: false,
  revision: 1,
  created_at: 1,
  updated_at: 1,
}

const session = {
  id: SESSION_ID,
  session_id: SESSION_ID,
  title: 'Summary',
  created_at: 1,
  updated_at: 2,
  status: 'failed',
  preferences: { capability: 'chat', language: 'en', llm_selection: selection, note_document_id: PAGE_ID },
  active_turns: [],
  messages: [
    {
      id: 1,
      role: 'user',
      content: 'Summarize this page.',
      parent_message_id: null,
      events: [],
      metadata: { request_snapshot: { content: 'Summarize this page.', enabledTools: [], knowledgeBases: [] } },
    },
    {
      id: 2,
      role: 'assistant',
      content: '',
      parent_message_id: 1,
      metadata: {},
      events: [
        {
          type: 'error',
          source: 'chat',
          stage: 'responding',
          content: `Error code: 401 - {'error': {'message': 'Authentication Fails, Your api key: ${KEY_FRAGMENT} is invalid'}}`,
          metadata: { turn_terminal: true, status: 'failed' },
          seq: 1,
          timestamp: 1,
        },
      ],
    },
  ].map(row => ({ ...row, session_id: SESSION_ID, capability: 'chat', attachments: [], created_at: 1 })),
  leaf_message_id: 2,
  selected_leaf_message_id: 2,
}

async function mockNotebook(page: Page, options: { holdPage?: Promise<void> } = {}) {
  await page.addInitScript(() => localStorage.setItem('deeptutor-language', 'en'))
  await page.routeWebSocket(/\/ws/, () => {})
  await page.route('**/api/**', async route => {
    const path = new URL(route.request().url()).pathname
    const json = (payload: unknown) => route.fulfill({ status: 200, json: payload })
    if (path === '/api/modules') return json(sourceModuleInventory)
    if (path === '/api/auth/status')
      return json({ enabled: false, authenticated: true, is_admin: true })
    if (path === '/api/settings/ui' || path === '/api/settings')
      return json({
        ui: { theme: 'light', language: 'en', response_language: 'en' },
        providers: { llm: [] },
        catalog: { version: 1, connections: [], services: {} },
      })
    if (path === '/api/settings/llm-options')
      return json({
        active: selection,
        options: [
          { ...selection, profile_name: 'Direct', model: 'model-a', model_name: 'model-a', provider: 'deepseek', provider_label: 'DeepSeek', is_active_default: true },
          { profile_id: 'p2', model_id: 'm2', profile_name: 'Cloud', model: 'model-b', model_name: 'model-b', provider: 'deeptutor', provider_label: 'DeepTutor', is_active_default: false },
        ],
      })
    if (path === '/api/system/status') return json({ backend: { status: 'online' } })
    if (path === '/api/documents') return json({ documents: [{ ...doc, blocks: undefined, preview: '' }] })
    if (path === `/api/documents/${PAGE_ID}`) {
      if (route.request().method() === 'PUT')
        return json({ ...doc, ...route.request().postDataJSON(), revision: 2 })
      await options.holdPage
      return json(doc)
    }
    if (path.endsWith('/suggestions')) return json({ suggestions: [] })
    if (path.endsWith('/backlinks')) return json({ pages: [] })
    if (path.endsWith('/threads'))
      return json({
        threads: [
          { session_id: SESSION_ID, block_id: 'intro', quote: '', origin: 'ask', title: 'Summary', status: 'failed', created_at: 1, updated_at: 2, last_message: '' },
        ],
      })
    if (path === `/api/sessions/${SESSION_ID}`) return json(session)
    if (path === '/api/sessions') return json({ sessions: [] })
    // The viewer panel reads a task board; everything else tolerates {}.
    return json({ cards: [], columns: [] })
  })
}

const editor = (page: Page) => page.locator('.dt-note-editor .bn-editor')
const menu = (page: Page) => page.locator('.dt-note-insert-menu')
const block = (page: Page, id: string) =>
  page.locator(`.dt-note-editor .bn-block-outer[data-id="${id}"] .bn-inline-content`)

test('the bar says loading, not saved, until the page is on screen', async ({ page }) => {
  let release!: () => void
  await mockNotebook(page, { holdPage: new Promise<void>(resolve => { release = resolve }) })
  await page.goto(`/co-writer/${PAGE_ID}`)
  const status = page.locator('.dt-note-status')
  await expect(status).toHaveText('Loading…')
  release()
  await expect(editor(page)).toBeVisible()
  await expect(status).toHaveText('Saved')
})

test('a slash inside text is text; at the start of a line it opens the menu', async ({ page }) => {
  await mockNotebook(page)
  await page.goto(`/co-writer/${PAGE_ID}`)
  await block(page, 'empty').click()
  await page.keyboard.type('2/4=1/2')
  await expect(block(page, 'empty')).toHaveText('2/4=1/2')
  await expect(menu(page)).toHaveCount(0)

  await block(page, 'item').click()
  await page.keyboard.press('End')
  await page.keyboard.type('/')
  await expect(block(page, 'item')).toHaveText('Half/')
  await expect(menu(page)).toHaveCount(0)

  await block(page, 'empty').click()
  await page.keyboard.press('End')
  await page.keyboard.press('Enter')
  await page.keyboard.type('/')
  await expect(menu(page)).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(menu(page)).toHaveCount(0)
  await page.keyboard.press('Backspace')
  await page.keyboard.type('/quote')
  await expect(menu(page).getByRole('option').first()).toContainText('Quote')
  await page.keyboard.press('Enter')
  await expect(editor(page).locator('[data-content-type="quote"]')).toHaveCount(1)
  await expect(menu(page)).toHaveCount(0)
})

test('a failed reply hides the key and offers another model without resending', async ({ page }) => {
  await mockNotebook(page)
  await page.goto(`/co-writer/${PAGE_ID}?chat=${SESSION_ID}`)
  const dito = page.getByRole('complementary', { name: 'Dito' })
  await expect(dito.getByRole('alert')).toContainText('did not accept the saved credentials')
  await expect(dito).not.toContainText(KEY_FRAGMENT)
  await expect(dito).toContainText('Summarize this page.')
  await expect(dito).toContainText('Resend will use model-a from DeepSeek.')
  await dito.getByRole('button', { name: 'Change model' }).press('Enter')
  await dito.getByRole('button', { name: /model-b/ }).click()
  await expect(dito).toContainText('Resend will use model-b from DeepTutor.')
  await expect(dito.getByRole('alert')).toBeVisible()
})

for (const viewport of [{ width: 770, height: 640 }, { width: 570, height: 640 }]) {
  test(`the title stays whole and editable beside Dito at ${viewport.width}px`, async ({ page }) => {
    await page.setViewportSize(viewport)
    await mockNotebook(page)
    await page.goto(`/co-writer/${PAGE_ID}?chat=${SESSION_ID}`)
    const slot = page.locator('.dt-note-companion-slot')
    const title = page.getByRole('textbox', { name: 'Page title' })
    await expect(slot).toBeVisible()
    await expect(title).toHaveValue(TITLE)
    const uncovered = async () => {
      const [a, b] = [await title.boundingBox(), await slot.boundingBox()]
      const apart = a!.x + a!.width <= b!.x + 1 || a!.y + a!.height <= b!.y + 1
      return apart && (await title.evaluate(el => el.scrollHeight <= el.clientHeight + 1))
    }
    await expect.poll(uncovered).toBe(true)
    await title.click()
    // The title may wrap, where End stops at the end of the visual line.
    await title.evaluate((el: HTMLTextAreaElement) => el.setSelectionRange(el.value.length, el.value.length))
    await page.keyboard.type('（二）')
    await expect(title).toHaveValue(`${TITLE}（二）`)
    await expect.poll(uncovered).toBe(true)
  })
}

test('the title grows when the page column narrows', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 800 })
  await mockNotebook(page)
  await page.goto(`/co-writer/${PAGE_ID}`)
  const title = page.getByRole('textbox', { name: 'Page title' })
  await expect(title).toHaveValue(TITLE)
  await page.setViewportSize({ width: 400, height: 800 })
  await expect.poll(() => title.evaluate(el => el.scrollHeight - el.clientHeight)).toBeLessThan(2)
})
