import { expect, test, type Page } from '@playwright/test'
import { sourceModuleInventory } from './fixtures/modules'

const SESSION = 'tray-overlap'

async function openConversation(
  page: Page,
  layout: 'classic' | 'modern' = 'modern',
  reply = 'What is the pH of the solution?\n\n[[answer:q1]]\n\nExplain why it is buffered.\n\n[[answer:q2]]'
) {
  await page.addInitScript(layout => {
    localStorage.setItem('deeptutor.ui-layout', layout)
    localStorage.setItem('deeptutor-language', 'en')
    localStorage.setItem('deeptutor-theme', 'light')
  }, layout)
  await page.route('**/api/**', route => {
    const path = new URL(route.request().url()).pathname
    const json = (payload: unknown) => route.fulfill({ json: payload })
    if (path === '/api/modules') return json(sourceModuleInventory)
    if (path === '/api/auth/status') return json({ enabled: false, authenticated: true })
    if (path === `/api/sessions/${SESSION}`)
      return json({
        id: SESSION,
        session_id: SESSION,
        title: 'Tray layout',
        status: 'idle',
        created_at: 1,
        updated_at: 2,
        preferences: { capability: 'chat', language: 'en' },
        active_turns: [],
        leaf_message_id: 2,
        selected_leaf_message_id: 2,
        messages: [
          {
            id: 1,
            session_id: SESSION,
            role: 'user',
            content: 'Hello',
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
            content: reply,
            capability: 'chat',
            events: [],
            attachments: [],
            metadata: {},
            created_at: 2,
            parent_message_id: 1,
          },
        ],
      })
    if (path === '/api/sessions') return json({ sessions: [] })
    if (path === '/api/settings/workspace/resources')
      return json({
        skills: Array.from({ length: 12 }, (_, i) => ({
          id: `skill-${i}`,
          name: `Study skill ${i}`,
          description: 'Study aid',
        })),
        mcp: [],
        knowledge_bases: [],
      })
    if (path === '/api/settings/workspace/registrations') return json({ workspaces: [] })
    if (path === '/api/settings/page-customization')
      return json({
        chat: {
          hidden_modes: [],
          controls: {
            skills: true,
            mcp: true,
            partners: true,
            preferences: true,
            voice: true,
          },
          starters: {},
        },
        learning: { hidden_features: [] },
      })
    if (path === '/api/settings' || path === '/api/settings/ui')
      return json({
        ui: { theme: 'light', language: 'en', response_language: 'en' },
        providers: { llm: [] },
        catalog: { version: 1, connections: [], services: {} },
      })
    if (path === '/api/settings/llm-options') return json({ options: [], active: null })
    if (path.includes('partners') || path.includes('personas')) return json([])
    if (path.includes('tools')) return json({ tools: [] })
    if (path === '/api/capabilities/registered')
      return json({
        capabilities: [
          'chat',
          'deep_solve',
          'ask_questions',
          'deep_question',
          'deep_research',
          'visualize',
          'video_lesson',
        ],
      })
    if (path.includes('knowledge')) return json({ knowledge_bases: [] })
    if (path.includes('folders')) return json({ folders: [] })
    if (path.includes('tags')) return json({ tags: [] })
    if (path.includes('activities')) return json({ activities: [] })
    if (path.includes('settings')) return json({})
    return route.fulfill({ status: 404, json: {} })
  })
  await page.goto(`/chat/${SESSION}`, { waitUntil: 'domcontentloaded' })
}

for (const layout of ['classic', 'modern'] as const) {
  test(`${layout}: the tray does not intercept the bottom of composer buttons`, async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 })
    await page.emulateMedia({ reducedMotion: 'reduce' })
    // Use a browser that has already dismissed the promotion to isolate the tray.
    await page.addInitScript(() => {
      localStorage.setItem('deeptutor.modelgo_sidebar_promo_dismissed_v1', '1')
    })
    await openConversation(page, layout)
    await expect(page.locator('html')).toHaveAttribute('data-ui-layout', layout)

    const tray = page.locator('.dt-composer-tray')
    await expect(tray).toBeVisible()
    const surface = page.locator('.dt-composer-surface')
    await surface.locator('textarea').fill('A draft')
    const names = layout === 'classic' ? ['Resources', 'Chat', 'Send'] : ['Resources', 'Send']
    for (const name of names) {
      const button = surface.getByRole('button', { name, exact: true })
      // A centre click can miss a tray covering only the lower part of a button.
      await expect.poll(() => button.evaluate(element => {
        const { left, width, bottom } = element.getBoundingClientRect()
        return element.contains(document.elementFromPoint(left + width / 2, bottom - 3))
      }), { message: `${name} is obstructed at its lower edge` }).toBe(true)
    }
  })
}

test('dismissing the ModelGo promotion keeps the composer in place', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await openConversation(page)

  const surface = page.locator('.dt-composer-surface')
  await surface.locator('textarea').fill('A draft')
  await expect(surface.getByRole('button', { name: 'Send', exact: true })).toBeEnabled()
  const card = page.getByRole('region', { name: 'ModelGo is ready!' })
  await expect(card).toBeVisible()
  const top = await surface.evaluate(element => element.getBoundingClientRect().top)

  await card.getByRole('button', { name: 'Dismiss' }).click()
  await expect(card).toBeHidden()
  expect(await surface.evaluate(element => element.getBoundingClientRect().top)).toBe(top)
})

test('an inline answer card attaches to the next message', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await openConversation(page)

  const card = page.locator('[data-answer-question="q1"]')
  await expect(card).toBeVisible()
  await page.screenshot({ path: test.info().outputPath('inline-answer-before.png') })
  await card.getByRole('textbox', { name: 'Your answer' }).fill('pH 12.26')
  await page.screenshot({ path: test.info().outputPath('inline-answer-armed.png') })
  await card.getByRole('button', { name: 'Attach', exact: true }).click()

  // The card folds to a link to the answer, and the answer joins the draft.
  await expect(
    page.locator('[data-answer-question="q1"]').getByRole('button', { name: /pH 12\.26/ }),
  ).toBeVisible()
  await expect(page.locator('.dt-composer-surface').getByText('pH 12.26')).toBeVisible()
  await page.screenshot({ path: test.info().outputPath('inline-answer-after.png') })
})

test('following and removing a draft answer keeps the composer docked in a long math chat', async ({ page }) => {
  await page.setViewportSize({ width: 635, height: 707 })
  await openConversation(
    page,
    'modern',
    'Find the roots.\n\n[[answer:q1]]' + '\n\n$$x^2 + 3x + 2 = 0$$'.repeat(24)
  )
  const card = page.locator('[data-answer-question="q1"]')
  const composer = page.locator('.dt-composer-surface')
  const bottom = () => composer.evaluate(el => el.getBoundingClientRect().bottom)
  await expect(page.locator('[data-chat-scroll-root] .katex-mathml')).toHaveCount(24)
  await card.getByRole('textbox', { name: 'Your answer' }).fill('-1 and -2')
  await card.getByRole('button', { name: 'Attach', exact: true }).click()
  const draft = composer.locator('[id^="answer-draft-"]')
  await expect(draft).toBeVisible()
  const before = await bottom()

  await card.getByRole('button', { name: /-1 and -2/ }).click()
  await expect(draft).toHaveClass(/inline-answer-flash/)
  await expect(draft).not.toHaveClass(/inline-answer-flash/)
  await draft.getByRole('button', { name: 'Remove' }).click()
  await expect(draft).toHaveCount(0)
  await page.screenshot({ path: test.info().outputPath('inline-answer-removed.png') })
  expect(await bottom()).toBeCloseTo(before, 0)
})

test('upward tray menus keep their final option reachable above the composer', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await openConversation(page)
  // Older container-query implementations impose layout containment, which
  // creates a stacking context. Exercise it on current CI browsers too.
  await page.locator('.dt-composer-tray').evaluate(tray => {
    ;(tray as HTMLElement).style.contain = 'layout'
  })
  const trigger = page.locator('.dt-tray-button').filter({ hasText: 'Mode' })
  await trigger.click()
  const panel = page.getByRole('dialog', { name: 'Mode', exact: true })
  await expect(panel.getByRole('option')).toHaveCount(6)
  const last = panel.getByRole('option').last()
  await last.scrollIntoViewIfNeeded()
  // A visible box alone does not prove it is above the composer: hit testing does.
  await expect(last).toBeInViewport()
  await last.click({ trial: true, timeout: 3000 })
  await page.screenshot({ path: test.info().outputPath('tray-mode.png') })
})
