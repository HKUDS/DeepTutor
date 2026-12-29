import { expect, test, type Page } from '@playwright/test'
import { emptyLearningIndex } from './fixtures/learning-index'
import { sourceModuleInventory } from './fixtures/modules'

const SESSION_ID = 'chat-new-conversation-layout'

const failedSession = {
  id: SESSION_ID,
  session_id: SESSION_ID,
  title: 'A turn the provider refused',
  created_at: 1,
  updated_at: 2,
  status: 'failed',
  preferences: { capability: 'chat', language: 'en' },
  active_turns: [],
  messages: [
    { id: 1, role: 'user', content: 'hi', parent_message_id: null },
    { id: 2, role: 'assistant', content: '', parent_message_id: 1 },
  ].map(row => ({
    ...row,
    session_id: SESSION_ID,
    capability: 'chat',
    events: [],
    attachments: [],
    metadata: {},
    created_at: 1,
  })),
  leaf_message_id: 2,
  selected_leaf_message_id: 2,
}

const learningIndex = {
  ...emptyLearningIndex,
  sources: {
    ...emptyLearningIndex.sources,
    mastery: [
      {
        path_id: 'm1',
        name: 'Conditional probability',
        updated_at: 2,
        metadata: { goal: '', status: 'active' },
        map: { counts: { total: 4, mastered: 1 } },
      },
    ],
  },
}

const wait = (ms: number) => new Promise(resolve => setTimeout(resolve, ms))

/** Both cards arrive well after the first paint, the review first. */
async function mockHome(page: Page) {
  await page.addInitScript(() => {
    localStorage.setItem('deeptutor-language', 'en')
    localStorage.setItem('deeptutor.ui-layout', 'focus')
  })
  await page.route('**/api/**', async route => {
    const path = new URL(route.request().url()).pathname
    const json = (payload: unknown) => route.fulfill({ status: 200, json: payload })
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
    if (path === `/api/sessions/${SESSION_ID}`) return json(failedSession)
    if (path === '/api/sessions')
      return json({ sessions: [{ ...failedSession, messages: undefined, message_count: 2 }] })
    if (path === '/api/settings/llm-options') return json({ options: [], active: null })
    if (path === '/api/system/status') return json({ backend: { status: 'online' } })
    if (path.endsWith('/learning-index')) {
      await wait(900)
      return json(learningIndex)
    }
    if (path.includes('/practice') && path.endsWith('/summary')) {
      await wait(400)
      return json({
        total: 5, mistakes: 1, due: 3, overdue: 0, reviewed_today: 0,
        next_due_at: null, day_end: 0, timezone: 'UTC',
      })
    }
    if (path.endsWith('/suggestions')) {
      await wait(600)
      return json({ suggestions: [{ label: 'Try Bayes', prompt: 'Try Bayes' }], stale: false })
    }
    if (path.includes('workspaces')) return json({ workspaces: [], active_workspace_id: '' })
    if (path.includes('capabilities')) return json({ capabilities: [] })
    if (path.includes('knowledge')) return json({ knowledge_bases: [] })
    if (path.includes('partners') || path.includes('partner-groups')) return json([])
    if (path === '/api/settings/chat-consult')
      return json({
        settings: { knowledge_bases: [], consult_partner_id: null, subagent_consult_budget: null },
        agents: {},
        partners: {},
        bounds: [1, 10],
        system_budget: 3,
      })
    if (path.includes('settings')) return json({})
    return route.fulfill({ status: 404, json: {} })
  })
}

interface Frame {
  path: string
  top: number
  bottom: number
  review: number | null
}

/** Every painted frame of the empty home, from now until sampling is read. */
async function sampleFrames(page: Page) {
  await page.evaluate(() => {
    const frames: unknown[] = []
    ;(window as unknown as { __frames: unknown[] }).__frames = frames
    const sample = () => {
      const box = document.querySelector('.dt-composer-surface')?.getBoundingClientRect()
      const review = document.querySelector('.dt-focus-resume a[href*="practice"]')
      if (box && document.querySelector('[data-chat-empty-state]'))
        frames.push({
          path: location.pathname,
          top: box.top,
          bottom: box.bottom,
          review: review ? review.getBoundingClientRect().top : null,
        })
      requestAnimationFrame(sample)
    }
    requestAnimationFrame(sample)
  })
}

const readFrames = (page: Page) =>
  page.evaluate(() => (window as unknown as { __frames: Frame[] }).__frames)

for (const viewport of [
  { width: 1022, height: 664 },
  { width: 1440, height: 900 },
]) {
  test(`new conversation keeps the composer still at ${viewport.width}x${viewport.height}`, async ({
    page,
  }) => {
    await mockHome(page)
    await page.setViewportSize(viewport)
    await page.goto(`/chat/${SESSION_ID}`)
    await expect(page.locator('[data-chat-message-role="user"]')).toBeVisible()

    await sampleFrames(page)
    await page.locator('a[href="/chat"]').filter({ hasText: 'New conversation' }).first().click()
    await expect(page).toHaveURL(/\/chat(\?|$)/, { timeout: 15_000 })
    await expect(page.locator('.dt-focus-resume a')).toHaveCount(2)
    await page.waitForTimeout(300)

    const frames = await readFrames(page)
    expect(frames.length).toBeGreaterThan(10)
    // The frames painted before the route has left the old session count too.
    expect(frames[0].path).toBe(`/chat/${SESSION_ID}`)
    // The box itself eases a few pixels taller; one late card used to move it 18px.
    const spread = (values: number[]) => Math.max(...values) - Math.min(...values)
    expect(spread(frames.map(frame => frame.top))).toBeLessThanOrEqual(6)

    // Aim where the box first appeared: that point stays the box in every frame.
    const aim = (frames[0].top + frames[0].bottom) / 2
    expect(frames.every(frame => frame.top < aim && aim < frame.bottom)).toBe(true)
    const reviews = frames.flatMap(frame => (frame.review === null ? [] : [frame.review]))
    expect(spread(reviews)).toBeLessThanOrEqual(1)
    expect(Math.min(...reviews)).toBeGreaterThan(frames[0].bottom)
  })
}
