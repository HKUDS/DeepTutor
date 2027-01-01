import { expect, test, type Locator, type Page } from '@playwright/test'
import { sourceModuleInventory } from './fixtures/modules'
import { emptyLearningIndex } from './fixtures/learning-index'
import { emptyTaskBoard } from './fixtures/task-board'

const SESSION = 'ask-user-math-overflow'
const TURN = 'turn-math'
const FORMULA = String.raw`$$a_1 x_1 + a_2 x_2 + a_3 x_3 + a_4 x_4 + a_5 x_5 + a_6 x_6 + a_7 x_7 + a_8 x_8 = b$$`
const payload = {
  intro: 'Choose the expression that fits.',
  questions: [
    {
      id: 'equation',
      header: 'Equation',
      prompt: 'Which expression is linear in all eight variables?',
      multi_select: false,
      allow_free_text: true,
      placeholder: null,
      options: [
        { label: FORMULA, description: 'An eight-variable linear equation.' },
        { label: '$x_1 x_2 = b$', description: 'A product of two variables.' },
        { label: 'Only the constant term $b$', description: 'This does not constrain a variable.' },
      ],
    },
  ],
}

async function openChat(page: Page, answered: boolean) {
  // The real chat route and message renderer consume the same tool_result
  // envelope as the persisted ordinary Chat conversation.
  const timestamp = Math.floor(Date.now() / 1000)
  const event = (type: string, seq: number, metadata: Record<string, unknown>) => ({
    type,
    source: 'chat',
    stage: 'responding',
    content: '',
    metadata,
    session_id: SESSION,
    turn_id: TURN,
    seq,
    timestamp: timestamp + seq,
  })
  const events = [
    event('tool_result', 1, {
      tool_call_id: 'call-math',
      tool_metadata: { ask_user: payload },
    }),
  ]
  if (answered) {
    events.push(
      event('progress', 2, {
        ask_user_resolved: true,
        ask_user_tool_call_id: 'call-math',
        answers: [{ questionId: 'equation', text: FORMULA }],
      })
    )
    events.push(event('done', 3, { status: 'completed' }))
  }
  const session = {
    id: SESSION,
    session_id: SESSION,
    title: 'Ordinary Chat choices',
    status: answered ? 'idle' : 'waiting_input',
    active_turns: answered ? [] : [{ turn_id: TURN, id: TURN }],
    created_at: timestamp,
    updated_at: timestamp,
    preferences: { capability: 'chat', language: 'en', workspace_mode: '' },
    leaf_message_id: 2,
    selected_leaf_message_id: 2,
    messages: [
      {
        id: 1,
        session_id: SESSION,
        role: 'user',
        content: 'Ask me a multiple-choice math question.',
        capability: 'chat',
        events: [],
        attachments: [],
        metadata: {},
        created_at: timestamp,
        parent_message_id: null,
      },
      {
        id: 2,
        session_id: SESSION,
        role: 'assistant',
        content: 'Here is a linear algebra question.',
        capability: 'chat',
        events,
        attachments: [],
        metadata: {},
        trace: { turn_id: TURN, total: events.length, last_seq: events.length },
        created_at: timestamp,
        parent_message_id: 1,
      },
    ],
  }
  await page.addInitScript(() => {
    localStorage.setItem('deeptutor.ui-layout', 'modern')
    localStorage.setItem('deeptutor-language', 'en')
    localStorage.setItem('deeptutor-theme', 'light')
    localStorage.setItem('deeptutor.modelgo_sidebar_promo_dismissed_v1', '1')
  })
  await page.routeWebSocket(/\/ws(?:[/?]|$)/, socket => socket.onMessage(() => {}))
  await page.route('**/api/**', route => {
    const pathname = new URL(route.request().url()).pathname
    const json = (data: unknown) => route.fulfill({ json: data })
    if (pathname === '/api/modules') return json(sourceModuleInventory)
    if (pathname === '/api/auth/status')
      return json({ enabled: false, authenticated: true, is_admin: true, role: 'admin' })
    if (pathname === '/api/settings' || pathname === '/api/settings/ui') {
      return json({
        ui: { theme: 'light', language: 'en', response_language: 'en' },
        providers: { llm: [] },
        catalog: { version: 1, connections: [], services: {} },
      })
    }
    if (pathname === '/api/settings/page-customization') {
      return json({
        chat: {
          hidden_modes: [],
          controls: { skills: true, mcp: true, partners: true, preferences: true, voice: true },
          starters: {},
        },
        learning: { hidden_features: [] },
      })
    }
    if (pathname === '/api/settings/llm-options') return json({ options: [], active: null })
    if (pathname === '/api/capabilities/registered')
      return json({ capabilities: ['chat', 'ask_questions'] })
    if (pathname === `/api/sessions/${SESSION}`) return json(session)
    if (pathname === '/api/sessions')
      return json({ sessions: [{ ...session, messages: undefined, message_count: 2 }] })
    if (pathname === '/api/dashboard/learning-index') return json(emptyLearningIndex)
    if (pathname === '/api/task-board') return json(emptyTaskBoard)
    if (pathname.endsWith('/stream') || pathname === '/api/task-board/events') {
      return route.fulfill({
        status: 200,
        contentType: 'text/event-stream',
        body: ': fixture idle\n\n',
      })
    }
    if (pathname.includes('organization'))
      return json({ workspace_id: '', folder_id: null, tags: [], pinned: false })
    if (
      pathname.includes('partners') ||
      pathname.includes('partner-groups') ||
      pathname.includes('personas')
    )
      return json([])
    if (pathname.includes('tools')) return json({ tools: [] })
    if (pathname.includes('knowledge')) return json({ knowledge_bases: [] })
    if (pathname.includes('folders')) return json({ folders: [] })
    if (pathname.includes('tags')) return json({ tags: [] })
    if (pathname.includes('workspaces') || pathname.includes('registrations'))
      return json({ workspaces: [], active_workspace_id: '' })
    if (pathname.includes('threads')) return json({ threads: [] })
    return json({})
  })
  await page.goto(`/chat/${SESSION}`, { waitUntil: 'domcontentloaded' })
  const assistant = page.locator('[data-chat-message-id="2"]')
  await expect(assistant).toBeVisible({ timeout: 90_000 })
  if (answered) {
    await assistant.getByText('Done', { exact: true }).click()
    await expect(page.getByTestId('ask-user-answers')).toBeVisible()
    return page.getByTestId('ask-user-answers')
  }
  const firstOption = assistant.locator('button[aria-pressed]').first()
  await expect(firstOption).toBeVisible()
  return firstOption.locator(
    'xpath=ancestor::div[contains(@class,"rounded-xl") and contains(@class,"border")][1]'
  )
}

async function waitForMath(card: Locator) {
  const display = card.locator('.katex-display')
  await expect(display).toHaveCount(1)
  await expect(display.locator('.katex-html')).toBeVisible()
  await card.page().evaluate(() => document.fonts.ready)
  return display
}

async function checkContainedDisplay(card: Locator, display: Locator, narrow: boolean) {
  const measure = () =>
    display.evaluate(element => {
      const html = element.querySelector('.katex-html')!
      const bounds = element.getBoundingClientRect()
      const inner = html.getBoundingClientRect()
      return {
        overflowX: getComputedStyle(element).overflowX,
        available: element.clientWidth,
        content: element.scrollWidth,
        outer: bounds.width,
        mathWidth: inner.width,
      }
    })
  // The outer card itself must not scroll or bleed: only the formula does.
  const cardOverflow = await card.evaluate(element => element.scrollWidth - element.clientWidth)
  expect(cardOverflow).toBeLessThanOrEqual(1)
  const before = await measure()
  if (narrow) {
    expect(before.overflowX).toBe('auto')
    expect(before.content).toBeGreaterThan(before.available)
    await display.hover()
    await card.page().mouse.wheel(before.content, 0)
    await expect
      .poll(() =>
        display.evaluate(element =>
          Math.abs(element.scrollWidth - element.clientWidth - element.scrollLeft)
        )
      )
      .toBeLessThanOrEqual(1)
    // The terminal term must actually be painted within the scrollport and
    // hittable, not simply hidden behind the clipped panel edge.
    const finalTerm = display.locator('.katex-html .mord.mathnormal').last()
    await expect(finalTerm).toBeInViewport()
    expect(
      await finalTerm.evaluate(element => {
        const box = element.getBoundingClientRect()
        const hit = document.elementFromPoint(box.x + box.width / 2, box.y + box.height / 2)
        return element.contains(hit)
      })
    ).toBe(true)
  } else {
    expect(before.content - before.available).toBeLessThanOrEqual(1)
    expect(before.mathWidth).toBeGreaterThanOrEqual(before.outer - 1)
  }
}

for (const width of [390, 810, 1440]) {
  for (const answered of [false, true]) {
    test(`ordinary Chat ${answered ? 'answered' : 'active'} display math stays contained at ${width}px`, async ({
      page,
    }, testInfo) => {
      await page.setViewportSize({
        width,
        height: width === 810 ? 1080 : width === 1440 ? 900 : 844,
      })
      await page.emulateMedia({ reducedMotion: 'reduce' })
      const card = await openChat(page, answered)
      const display = await waitForMath(card)
      await card.scrollIntoViewIfNeeded()
      // Hide the unrelated Next development badge in screenshots only.
      await page.addStyleTag({ content: 'nextjs-portal { display: none !important; }' })
      await page.screenshot({ path: testInfo.outputPath('initial.png'), animations: 'disabled' })
      await checkContainedDisplay(card, display, width < 1440)
      await page.screenshot({ path: testInfo.outputPath('end.png'), animations: 'disabled' })
      // A short inline formula/normal option remains visible and pickable.
      if (!answered) {
        const option = card.locator('button[aria-pressed]').nth(1)
        await expect(option.locator('.katex')).toBeVisible()
        await option.click()
        await expect(option).toHaveAttribute('aria-pressed', 'true')
      }
    })
  }
}
