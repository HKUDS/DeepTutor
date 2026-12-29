import { expect, test, type Page } from '@playwright/test'
import { sourceModuleInventory } from './fixtures/modules'

const SESSION = 'composer-kb-chip'
const KB = { id: 'kb-chemistry', name: 'Chemistry', status: 'ready', is_default: true, available: true }

async function openConversation(page: Page) {
  await page.addInitScript(() => {
    localStorage.setItem('deeptutor.ui-layout', 'modern')
    localStorage.setItem('deeptutor-language', 'en')
    localStorage.setItem('deeptutor-theme', 'light')
  })
  await page.route('**/api/**', route => {
    const path = new URL(route.request().url()).pathname
    const json = (payload: unknown) => route.fulfill({ json: payload })
    if (path === '/api/modules') return json(sourceModuleInventory)
    if (path === '/api/auth/status') return json({ enabled: false, authenticated: true })
    if (path === '/api/knowledge-bases/list') return json({ knowledge_bases: [KB] })
    if (path === `/api/sessions/${SESSION}`)
      return json({
        id: SESSION,
        session_id: SESSION,
        title: 'Composer',
        status: 'idle',
        created_at: 1,
        updated_at: 2,
        preferences: { capability: 'chat', language: 'en', knowledge_bases: [KB.name] },
        active_turns: [],
        leaf_message_id: 1,
        selected_leaf_message_id: 1,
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
        ],
      })
    if (path === '/api/sessions') return json({ sessions: [] })
    if (path === '/api/settings/workspace/resources')
      return json({ skills: [], mcp: [], knowledge_bases: [KB] })
    if (path === '/api/settings/workspace/registrations') return json({ workspaces: [] })
    if (path === '/api/settings/page-customization')
      return json({
        chat: {
          hidden_modes: [],
          controls: { skills: true, mcp: true, partners: true, preferences: true, voice: true },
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
    if (path === '/api/settings/llm-options')
      return json({
        options: [
          {
            profile_id: 'p-oa',
            profile_name: 'OpenAI',
            model_id: 'm-oa',
            model_name: 'gpt-5.1',
            model: 'gpt-5.1',
            provider: 'openai',
            provider_label: 'OpenAI',
            is_active_default: true,
            supported_reasoning_efforts: ['low', 'medium', 'high'],
          },
        ],
        active: { profile_id: 'p-oa', model_id: 'm-oa' },
      })
    if (path.includes('partners') || path.includes('personas')) return json([])
    if (path.includes('tools')) return json({ tools: [] })
    if (path === '/api/capabilities/registered') return json({ capabilities: ['chat'] })
    if (path.includes('knowledge')) return json({ knowledge_bases: [KB] })
    if (path.includes('folders')) return json({ folders: [] })
    if (path.includes('tags')) return json({ tags: [] })
    if (path.includes('activities')) return json({ activities: [] })
    if (path.includes('settings')) return json({})
    return route.fulfill({ status: 404, json: {} })
  })
  await page.goto(`/chat/${SESSION}`, { waitUntil: 'domcontentloaded' })
}

test('the selected knowledge base rests beside Resources and unfolds on hover', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await openConversation(page)

  const surface = page.locator('.dt-composer-surface')
  const chip = surface.getByRole('button', { name: 'Chemistry', exact: true })
  await expect(chip).toBeVisible()

  // One chip in the toolbar, not a second row above the textarea.
  await expect(page.getByText('Chemistry', { exact: true })).toHaveCount(1)

  const label = chip.locator('[data-toolbar-label]')
  expect((await label.boundingBox())?.width ?? -1).toBeLessThan(2)
  await page.screenshot({ path: test.info().outputPath('composer-kb-rest.png') })
  await chip.hover()
  await expect.poll(async () => (await label.boundingBox())?.width ?? 0).toBeGreaterThan(20)
  await page.screenshot({ path: test.info().outputPath('composer-kb-hover.png') })

  // The model selector lives inside the composer surface (with reasoning in its hover flyout).
  const tray = page.locator('.dt-composer-tray')
  await expect(surface.getByRole('button', { name: 'Select model' })).toBeVisible()
  await expect(tray.getByRole('button', { name: 'Select model' })).toHaveCount(0)
})

test('the model menu stays inside a phone viewport', async ({ page }) => {
  await page.setViewportSize({ width: 360, height: 780 })
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await openConversation(page)

  await page.getByRole('button', { name: 'Select model' }).click()
  const menu = page.getByTestId('model-selector-menu')
  await expect(menu).toBeVisible()
  const fits = async (locator: typeof menu) => {
    const box = await locator.boundingBox()
    return box ? [box.x >= 0, box.x + box.width <= 360] : null
  }
  await expect.poll(() => fits(menu)).toEqual([true, true])

  // The reasoning flyout must stay reachable even when the menu was shifted
  // and neither side has a 200px gutter.
  await page.getByRole('button', { name: 'gpt-5.1 | OpenAI' }).hover()
  const flyout = page.getByRole('region', { name: 'Reasoning effort' })
  await expect(flyout).toBeVisible()
  await expect.poll(() => fits(flyout)).toEqual([true, true])
  await page.screenshot({ path: test.info().outputPath('model-menu-mobile.png') })
})
