import { expect, test, type Page } from '@playwright/test'
import { sourceModuleInventory } from './fixtures/modules'
import { emptyLearningIndex } from './fixtures/learning-index'

const taskId = 'layout-task'
const attemptId = 'layout-attempt'
const initialDraft = 'Dear friend,\nWould you like to visit on Sunday?'
const date = '2026-12-07T17:24:00Z'

async function openWriting(page: Page) {
  await page.addInitScript(() => {
    localStorage.setItem('deeptutor-language', 'en')
    localStorage.setItem('deeptutor-theme', 'light')
  })
  const materials = Array.from({ length: 14 }, (_, index) => ({
    id: `reference-${index + 1}`, title: `Reference ${index + 1}`, text: `Reference body ${index + 1}`,
    source_kind: 'pasted', created_at: date,
  }))
  const task = { id: taskId, title: 'Writing layout', instructions: 'Invite a friend.', target_language: 'English' }
  const attempt = { id: attemptId, task_id: taskId, draft_text: initialDraft, draft_version: 1 }
  const versions = [
    { id: 'version-2', attempt_id: attemptId, revision_no: 2, text: initialDraft, draft_version: 1, submitted_at: date, note: '' },
    { id: 'version-1', attempt_id: attemptId, revision_no: 1, text: 'Dear friend,', draft_version: 0, submitted_at: date, note: '' },
  ]
  await page.route('**/api/**', route => {
    const path = new URL(route.request().url()).pathname
    const json = (payload: unknown) => route.fulfill({ json: payload })
    if (path === '/api/modules') return json(sourceModuleInventory)
    if (path === '/api/dashboard/learning-index') return json(emptyLearningIndex)
    if (path === '/api/auth/status') return json({ enabled: false, authenticated: true })
    if (path === '/api/settings' || path === '/api/settings/ui') return json({
      ui: { theme: 'light', language: 'en', response_language: 'en' },
      providers: { llm: [] }, catalog: { version: 1, connections: [], services: {} },
    })
    if (path === '/api/sessions') return json({ sessions: [] })
    if (path.endsWith('/language-learning/materials')) return json(materials)
    if (path.endsWith('/writing/tasks')) return json([task])
    if (path.endsWith(`/writing/tasks/${taskId}/material`)) {
      const { material_id } = route.request().postDataJSON()
      return json({ ...task, material_id, material_snapshot: materials.find(item => item.id === material_id) ?? null })
    }
    if (path.endsWith(`/writing/tasks/${taskId}/attempts`)) return json(attempt)
    if (path.endsWith(`/writing/attempts/${attemptId}/submissions`)) return json(versions)
    if (path.endsWith(`/writing/attempts/${attemptId}/draft`)) {
      return json({ ...attempt, draft_text: route.request().postDataJSON().text, draft_version: 2 })
    }
    if (path.endsWith('/writing/submissions/version-2/comparison')) return json([
      { kind: 'equal', text: 'Dear friend,' },
      { kind: 'added', text: '\nWould you like to visit on Sunday?' },
    ])
    if (path.includes('/language-learning/')) return json([])
    return json({})
  })
  await page.goto(`/learning/language/writing?task=${taskId}&dt_workspace=`)
  await expect(page.getByRole('heading', { name: 'Writing layout' })).toBeVisible()
}

// The geometry assertions run against a real browser with mock writing data.
test.use({ channel: process.env.PW_CHANNEL || undefined })

test('writing support and ruled history stay aligned, and reference menus are not clipped', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 })
  await openWriting(page)
  const sheet = page.locator('[data-writing-sheet]')
  const support = page.locator('#writing-support')
  const editor = page.getByRole('textbox', { name: 'Draft', exact: true })
  const alignmentError = async () => {
    const paper = await sheet.boundingBox()
    const rail = await support.boundingBox()
    const panel = await support.locator(':scope > div').boundingBox()
    if (!paper || !rail || !panel) return Infinity
    return Math.max(Math.abs(paper.y - rail.y), Math.abs(paper.y + paper.height - rail.y - rail.height),
      Math.abs(rail.y + rail.height - panel.y - panel.height))
  }
  await expect.poll(alignmentError).toBeLessThanOrEqual(2)
  const originalHeight = (await sheet.boundingBox())!.height

  await page.getByRole('tab', { name: 'Reference shelf' }).click()
  const picker = page.getByRole('button', { name: 'Choose a reference' })
  await picker.click()
  const menu = page.getByRole('menu', { name: 'Choose a reference' })
  await expect(menu).toBeVisible()
  const anchor = (await picker.boundingBox())!
  const popup = (await menu.boundingBox())!
  expect(popup.y).toBeGreaterThanOrEqual(anchor.y + anchor.height)
  expect(popup.height).toBeLessThanOrEqual(288)
  const option = menu.getByRole('menuitem', { name: 'Reference 2', exact: true })
  expect(await option.evaluate(element => {
    const rect = element.getBoundingClientRect()
    return element.contains(document.elementFromPoint(rect.x + rect.width / 2, rect.y + rect.height / 2))
  })).toBe(true)
  await option.click()
  await expect(page.getByText('Reference body 2', { exact: true })).toBeVisible()

  await editor.focus()
  const editorFocus = await editor.evaluate(element => ({
    caret: getComputedStyle(element).caretColor,
    outline: getComputedStyle(element).outlineStyle,
    shadow: getComputedStyle(element).boxShadow,
    selection: getComputedStyle(element, '::selection').backgroundColor,
  }))
  expect(editorFocus.outline).toBe('none')
  expect(editorFocus.shadow).toBe('none')
  await page.getByRole('button', { name: 'Add a reference' }).click()
  for (const name of ['Reference title (optional)', 'Paste reference text']) {
    const field = page.getByRole('textbox', { name, exact: true })
    await field.focus()
    expect(await field.evaluate(element => ({
      caret: getComputedStyle(element).caretColor,
      outline: getComputedStyle(element).outlineStyle,
      shadow: getComputedStyle(element).boxShadow,
      selection: getComputedStyle(element, '::selection').backgroundColor,
    }))).toEqual(editorFocus)
  }
  await page.getByRole('button', { name: 'Cancel', exact: true }).click()

  await editor.fill(Array.from({ length: 32 }, (_, index) => `Paragraph ${index + 1}.`).join('\n'))
  await expect.poll(async () => (await sheet.boundingBox())!.height).toBeGreaterThan(originalHeight + 100)
  await expect.poll(alignmentError).toBeLessThanOrEqual(2)

  const views = page.getByRole('group', { name: 'Writing view' })
  await views.getByRole('button', { name: 'Version history' }).click()
  const history = page.getByRole('region', { name: 'Version history' })
  const versionText = history.getByText(initialDraft.replace('\n', ' '), { exact: true })
  await expect(versionText).toBeVisible()
  expect(await versionText.evaluate(element => ({
    lines: getComputedStyle(element).backgroundImage.includes('repeating-linear-gradient'),
    height: element.getBoundingClientRect().height,
  }))).toEqual({ lines: true, height: expect.any(Number) })
  expect((await versionText.boundingBox())!.height).toBeGreaterThan(450)
  await expect.poll(alignmentError).toBeLessThanOrEqual(2)
  await history.getByRole('button', { name: 'Compare', exact: true }).click()
  const comparison = history.locator('ins').filter({ hasText: 'Would you like to visit' }).locator('..')
  await expect(comparison).toBeVisible()
  expect((await comparison.boundingBox())!.height).toBeGreaterThan(450)
})

test('the reference dropdown remains usable in the narrow support drawer', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await openWriting(page)
  await page.getByRole('button', { name: 'Writing support', exact: true }).click()
  await page.getByRole('tab', { name: 'Reference shelf' }).click()
  await page.getByRole('button', { name: 'Choose a reference' }).click()
  const menu = page.getByRole('menu', { name: 'Choose a reference' })
  const lastOption = menu.getByRole('menuitem', { name: 'Reference 14', exact: true })
  await lastOption.scrollIntoViewIfNeeded()
  await expect(lastOption).toBeVisible()
  await lastOption.click()
  await expect(page.getByText('Reference body 14', { exact: true })).toBeVisible()
})
