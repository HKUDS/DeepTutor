import { expect, test, type Page } from '@playwright/test'

import { sourceModuleInventory } from './fixtures/modules'

const SESSION = 'image-consent'
const EXTERNAL_IMAGE = 'https://cdn.example.test/consent.png'

async function mockApi(page: Page, rich: boolean) {
  await page.addInitScript(() => {
    localStorage.setItem('deeptutor.ui-layout', 'modern')
    localStorage.setItem('deeptutor-language', 'en')
    localStorage.setItem('deeptutor-response-language', 'en')
    localStorage.setItem('deeptutor-theme', 'light')
  })

  await page.route('**/api/**', async route => {
    const path = new URL(route.request().url()).pathname
    const json = (payload: unknown) => route.fulfill({ json: payload })

    if (path === '/api/modules') return json(sourceModuleInventory)
    if (path === '/api/auth/status')
      return json({ enabled: false, authenticated: true, is_admin: true })
    if (path === '/api/settings/page-customization')
      return json({
        chat: {
          hidden_modes: [],
          controls: { skills: true, mcp: true, partners: true, preferences: true, voice: true },
          starters: {},
        },
        learning: { hidden_features: [] },
      })
    if (path === '/api/settings/ui' || path === '/api/settings')
      return json({
        ui: { theme: 'light', language: 'en', response_language: 'en' },
        providers: { llm: [] },
        catalog: { version: 1, connections: [], services: {} },
      })
    if (path === '/api/settings/llm-options') return json({ options: [], active: null })
    if (path === '/api/settings/workspace/resources')
      return json({ skills: [], mcp: [], knowledge_bases: [] })
    if (path === '/api/settings/workspace/registrations') return json({ workspaces: [] })
    if (path === '/api/dashboard/suggestions')
      return json({ suggestions: [], stale: false, status: 'no-material' })
    if (path === '/api/capabilities/registered') return json({ capabilities: ['chat'] })
    if (path === '/api/sessions') return json({ sessions: [] })
    if (path === `/api/sessions/${SESSION}`) {
      return json({
        id: SESSION,
        session_id: SESSION,
        title: 'Image consent',
        status: 'idle',
        created_at: 1,
        updated_at: 2,
        preferences: { capability: 'chat', language: 'en' },
        active_turns: [],
        leaf_message_id: 2,
        selected_leaf_message_id: 2,
        message_count: 2,
        messages: [
          {
            id: 1,
            session_id: SESSION,
            role: 'user',
            content: 'Show the diagram.',
            capability: 'chat',
            events: [],
            attachments: [],
            metadata: {},
            created_at: 1,
            parent_message_id: null,
          },
          {
            id: 2,
            session_id: SESSION,
            role: 'assistant',
            content: `![External diagram](${EXTERNAL_IMAGE})\n\n![Local mark](/brand/black-logo.png)${
              rich ? '\n\n```python\nprint(1)\n```' : ''
            }`,
            capability: 'chat',
            events: [],
            attachments: [],
            metadata: {},
            created_at: 2,
            parent_message_id: 1,
          },
        ],
      })
    }
    if (path === '/api/task-board')
      return json({
        cards: [],
        session_links: [],
        colors: { todo: '#2563eb', doing: '#a16207', done: '#15803d' },
        revision: 0,
      })
    if (path === '/api/calendar/events') return json({ occurrences: [], revision: 0 })
    if (path === '/api/task-board/events' || path === '/api/calendar/stream')
      return route.fulfill({ status: 204, body: '' })
    if (path.includes('partners') || path.includes('partner-groups')) return json([])
    if (path.includes('knowledge')) return json({ knowledge_bases: [] })
    return route.fulfill({ status: 404, json: {} })
  })
}

for (const rich of [false, true]) {
  test(`external images wait for consent in ${rich ? 'rich' : 'simple'} markdown`, async ({
    page,
  }) => {
    await page.setViewportSize({ width: 1440, height: 900 })
    await mockApi(page, rich)
    const externalRequests: string[] = []
    await page.route('https://cdn.example.test/**', route => {
      externalRequests.push(route.request().url())
      return route.fulfill({
        status: 200,
        contentType: 'image/png',
        body: Buffer.from(
          'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=',
          'base64'
        ),
      })
    })

    await page.goto(`/chat/${SESSION}`, { waitUntil: 'domcontentloaded' })
    await page.locator('.md-renderer').first().waitFor({ state: 'visible' })
    await page.waitForTimeout(400)

    expect(externalRequests).toHaveLength(0)
    const consent = page.getByRole('button', {
      name: 'Load external image: External diagram',
    })
    await expect(consent).toBeVisible()
    await expect(consent).toHaveCSS('aspect-ratio', '16 / 9')

    await consent.click()
    await expect(page.locator(`img[src="${EXTERNAL_IMAGE}"]`)).toBeVisible()
    await expect(page.locator(`img[src="${EXTERNAL_IMAGE}"]`)).toHaveAttribute(
      'referrerpolicy',
      'no-referrer'
    )
    expect(externalRequests).toHaveLength(1)

    const local = page.locator('img[src="/brand/black-logo.png"]')
    await expect(local).toHaveAttribute('loading', 'lazy')
    await expect(local).toHaveAttribute('referrerpolicy', 'no-referrer')
  })
}
