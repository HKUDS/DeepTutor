import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { createRef } from 'react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import SessionViewerPanel, {
  type SessionViewerPanelHandle,
} from '@/components/chat/home/SessionViewerPanel'
import { QuizFollowupProvider } from '@/context/QuizFollowupContext'
import { initI18n } from '@/i18n/init'
import { buildSessionActivity } from '@/lib/session-activity'
import { readAnswerAttachment } from '@/features/chat/inline-answers/answer-attachment'
import type { SessionSummary } from '@/lib/session-api'

vi.mock('@/components/tasks/TaskPanelSection', () => ({ default: () => null }))
vi.mock('@/hooks/usePartnerRoster', () => ({
  usePartnerRoster: () => ({ partners: [], loading: false, error: false }),
}))
vi.mock('@/hooks/usePartnerGroups', () => ({
  usePartnerGroups: () => ({ groups: [], loading: false, error: false }),
}))
vi.mock('@/lib/workspace-drafts', () => ({
  currentWorkspaceDraftLocation: () => ({ workspaceId: '', pathname: '/chat' }),
  readWorkspaceDraft: vi.fn().mockResolvedValue(null),
  saveWorkspaceDraft: vi.fn().mockResolvedValue(undefined),
}))
const api = vi.hoisted(() => ({
  listSessionThreads: vi.fn(async () => [] as unknown[]),
  getSession: vi.fn(async () => ({ messages: [] as unknown[] })),
}))
vi.mock('@/lib/session-api', async importOriginal => ({
  ...(await importOriginal<typeof import('@/lib/session-api')>()),
  listSessionThreads: api.listSessionThreads,
  getSession: api.getSession,
}))
vi.mock('@/lib/resource-reuse', async importOriginal => {
  const actual = await importOriginal<typeof import('@/lib/resource-reuse')>()
  return {
    ...actual,
    DEFAULT_RESOURCE_REUSE: { ...actual.DEFAULT_RESOURCE_REUSE, attachments: true },
  }
})
const clients = vi.hoisted(
  () =>
    [] as Array<{
      onEvent: (event: Record<string, unknown>) => void
      send: ReturnType<typeof vi.fn>
    }>
)
vi.mock('@/features/chat/transport/UnifiedTurnClient', () => {
  class MockUnifiedTurnClient {
    connected = false
    send = vi.fn()
    sendAwaitingAck = vi.fn().mockResolvedValue(true)
    disconnect = vi.fn()
    constructor(public onEvent: (event: Record<string, unknown>) => void) {
      clients.push(this)
    }
    connect() {
      this.connected = true
    }
  }
  return { UnifiedTurnClient: MockUnifiedTurnClient }
})
initI18n('en')
beforeEach(() => {
  clients.length = 0
  vi.stubGlobal(
    'fetch',
    vi.fn(
      async () =>
        new Response('{}', { status: 200, headers: { 'Content-Type': 'application/json' } })
    )
  )
})
afterEach(() => {
  vi.unstubAllGlobals()
})
async function openPanel() {
  const ref = createRef<SessionViewerPanelHandle>()
  render(
    <QuizFollowupProvider>
      <SessionViewerPanel
        ref={ref}
        open
        sessionId="session-a"
        sessionKey="session-a"
        conversation={{ title: 'My lesson', leafMessageId: 12, language: 'en' }}
        activity={buildSessionActivity([])}
        onClose={() => {}}
        onAutoOpen={() => {}}
      />
    </QuizFollowupProvider>
  )
  // The viewer stays aria-hidden for two animation frames after mounting.
  await screen.findByRole('dialog')
  return ref
}
async function send(text?: string) {
  if (text) {
    const input = document.querySelector("textarea:not([aria-label='Your answer'])")!
    fireEvent.change(input, { target: { value: text } })
  }
  const button = screen.getByRole('button', { name: 'Send' })
  expect(button).toBeEnabled()
  await act(async () => {
    fireEvent.click(button)
  })
  return clients[clients.length - 1].send.mock.calls[0][0]
}
async function complete(id: string | number, question = '为何这样？') {
  const client = clients[clients.length - 1]
  await act(async () => {
    client.onEvent({ type: 'session', metadata: { session_id: 'session-b', turn_id: 't-' + id } })
    client.onEvent({ type: 'content', content: question + '\n\n[[ans' })
    client.onEvent({ type: 'content', content: 'wer:sq]]' })
  })
  await act(async () => {
    client.onEvent({
      type: 'done',
      metadata: { assistant_message_id: id, user_message_id: 'u-' + id },
    })
  })
  expect(document.body.textContent).not.toContain('[[answer:sq]]')
  const box = await screen.findByLabelText('Your answer')
  expect(box).toBeEnabled()
  return box
}
async function attach(box: HTMLElement, text: string) {
  fireEvent.change(box, { target: { value: text } })
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Attach' }))
  })
  expect(screen.queryByLabelText('Your answer')).toBeNull()
  expect(screen.getByRole('button', { name: 'Send' })).toBeEnabled()
}
it.each(['quiz', 'Dito'])(
  'attaches each %s follow-up answer once, even with file reuse enabled',
  async surface => {
    const ref = await openPanel()
    await act(async () => {
      if (surface === 'quiz')
        ref.current!.openQuizFollowupTab({
          questionKey: 'quiz-x',
          question: {
            question_id: 'q',
            question: 'Why?',
            question_type: 'concept',
            correct_answer: '',
            explanation: '',
          },
          userAnswer: 'Practice',
          isCorrect: true,
          answerImages: [],
          aiJudgment: 'Good',
          parentQuizSessionId: 'quiz-session',
          notebookEntryId: null,
          followupSessionId: null,
          language: 'en',
          tabLabel: 'Quiz',
        })
      else ref.current!.openSideChatTab({ responder: { kind: 'dito' } })
    })
    await waitFor(() => expect(document.querySelector('textarea')).toBeTruthy())
    const first = await send('quiz me')
    expect(first.type).toBe('start_turn')
    await attach(await complete('opaque-one'), '练习甲')
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Remove' }))
    })
    expect(screen.getByLabelText('Your answer')).toBeEnabled()
    await attach(screen.getByLabelText('Your answer'), '练习乙')
    const second = await send()
    expect(second.content).toBe('')
    expect(second.session_id).toBe('session-b')
    expect(second.attachments).toHaveLength(1)
    expect(readAnswerAttachment(second.attachments[0])).toMatchObject({
      question_id: 'sq',
      question: '为何这样？',
      answer: '练习乙',
      source_message_id: 'opaque-one',
    })
    expect(document.body.textContent).toContain('练习乙')
    expect(screen.queryByRole('button', { name: 'Remove' })).toBeNull()
    await attach(await complete(46, '还有吗？'), '练习丙')
    const third = await send('第三次')
    expect(third.attachments).toHaveLength(1)
    expect(readAnswerAttachment(third.attachments[0])).toMatchObject({
      question_id: 'sq',
      question: '还有吗？',
      answer: '练习丙',
      source_message_id: 46,
    })
    await act(async () => {
      clients[2].onEvent({
        type: 'done',
        metadata: { assistant_message_id: 50, user_message_id: 49 },
      })
    })
    const fourth = await send('第四次')
    expect(fourth.attachments).toHaveLength(0)
  },
  20000
)
function threadRow(id = 'session-b'): SessionSummary {
  return {
    id,
    session_id: id,
    title: 'Review',
    created_at: 1,
    updated_at: 2,
    message_count: 4,
    last_message: 'Review',
    preferences: { parent_session_id: 'session-a', session_kind: 'selection_tutor' },
  }
}
it('hydrates saved answers, separates duplicate IDs and retains pending drafts per side thread', async () => {
  const ref = await openPanel()
  api.getSession.mockResolvedValueOnce({
    messages: [
      { id: 'u1', role: 'user', content: 'Question' },
      { id: 'a1', role: 'assistant', content: 'Already sent?\n\n[[answer:sq]]' },
      {
        id: 'u2',
        role: 'user',
        content: '',
        attachments: [
          {
            type: 'answer',
            extracted_text: JSON.stringify({
              question_id: 'sq',
              question: 'Already sent?',
              answer: 'sent reply',
              source_message_id: 'a1',
            }),
          },
        ],
      },
      { id: 'a2', role: 'assistant', content: 'Another?\n\n[[answer:sq]]' },
    ],
  })
  await act(async () => {
    ref.current!.openSideChatThread(threadRow())
  })
  const box = await screen.findByLabelText('Your answer')
  expect(document.body.textContent).toContain('sent reply')
  expect(document.body.textContent).not.toContain('[[answer:')
  await attach(box, 'pending reply')
  await act(async () => {
    ref.current!.openSideChatTab({ responder: { kind: 'dito' } })
  })
  expect(document.body.textContent).not.toContain('pending reply')
  expect(screen.getByRole('button', { name: 'Send' })).toBeDisabled()
  await act(async () => {
    ref.current!.openSideChatThread(threadRow())
  })
  expect(document.body.textContent).toContain('pending reply')
  const sent = await send()
  expect(sent.attachments).toHaveLength(1)
  expect(readAnswerAttachment(sent.attachments[0])).toMatchObject({
    question_id: 'sq',
    answer: 'pending reply',
    source_message_id: 'a2',
  })
}, 20000)
it('supports an answer in a message with resolved ask_user and selection quote', async () => {
  const ref = await openPanel()
  await act(async () => {
    ref.current!.openSideChatTab({ responder: { kind: 'dito' } })
  })
  await send('Test')
  const client = clients[0]
  await act(async () => {
    client.onEvent({ type: 'session', metadata: { session_id: 'session-b', turn_id: 't-1' } })
    client.onEvent({
      type: 'tool_result',
      metadata: {
        tool_call_id: 't-ask',
        tool_metadata: {
          ask_user: {
            questions: [
              { id: 'qa', prompt: 'Pick one?', options: [{ label: 'Red' }, { label: 'Blue' }] },
            ],
          },
        },
      },
    })
    client.onEvent({
      type: 'progress',
      metadata: {
        ask_user_resolved: true,
        ask_user_tool_call_id: 't-ask',
        answers: [{ questionId: 'qa', text: 'Red' }],
      },
    })
    client.onEvent({ type: 'content', content: 'Now explain?\n\n[[answer:sq]]' })
    client.onEvent({
      type: 'done',
      metadata: { assistant_message_id: 'a1', user_message_id: 'u1' },
    })
  })
  expect(document.body.textContent).not.toContain('[[answer:')
  expect(document.body.textContent).toContain('Red')
  await attach(await screen.findByLabelText('Your answer'), 'Red apples')
  await act(async () => {
    ref.current!.openSideChatTab({ quote: 'Quote text', sourceMessageId: 9 })
  })
  const sent = await send()
  expect(sent.attachments.map((a: { type: string }) => a.type)).toEqual(['quote', 'answer'])
  expect(readAnswerAttachment(sent.attachments[1])).toMatchObject({
    question_id: 'sq',
    answer: 'Red apples',
    source_message_id: 'a1',
  })
}, 20000)

it('keeps a cancelled card read-only until its persisted ID is available and reopens its answer', async () => {
  const ref = await openPanel()
  await act(async () => {
    ref.current!.openSideChatTab({ responder: { kind: 'dito' } })
  })
  await send('Test')
  const client = clients[0]
  const content = 'Explain?\n\n[[answer:sq]]'
  await act(async () => {
    client.onEvent({ type: 'session', metadata: { session_id: 'session-b', turn_id: 't-1' } })
    client.onEvent({ type: 'content', content })
  })
  fireEvent.click(screen.getByRole('button', { name: 'Stop generating' }))
  expect(client.send).toHaveBeenCalledWith({ type: 'cancel_turn', turn_id: 't-1' })
  expect(await screen.findByLabelText('Your answer')).toBeDisabled()
  expect(screen.getByRole('button', { name: 'Attach' })).toBeDisabled()

  const history = [
    { id: 'u1', role: 'user', content: 'Test' },
    { id: 'a1', role: 'assistant', content },
  ]
  async function reopen(messages: unknown[]) {
    cleanup()
    api.getSession.mockResolvedValueOnce({ messages })
    const next = await openPanel()
    await act(async () => {
      next.current!.openSideChatThread(threadRow())
    })
  }
  await reopen(history)
  await attach(await screen.findByLabelText('Your answer'), 'saved reply')
  const sent = await send()
  expect(readAnswerAttachment(sent.attachments[0])).toMatchObject({
    source_message_id: 'a1',
    answer: 'saved reply',
  })
  await reopen([...history, { id: 'u2', role: 'user', content: '', attachments: sent.attachments }])
  await waitFor(() => expect(screen.getAllByText('saved reply')).toHaveLength(2))
  expect(screen.queryByLabelText('Your answer')).toBeNull()
}, 20000)

it.each([undefined, '', -1])(
  'does not enable a finished card with an unpersisted ID %s',
  async id => {
    const ref = await openPanel()
    await act(async () => {
      ref.current!.openSideChatTab({ responder: { kind: 'dito' } })
    })
    await send('Test')
    await act(async () => {
      clients[0].onEvent({ type: 'content', content: 'Explain?\n\n[[answer:sq]]' })
      clients[0].onEvent({ type: 'done', metadata: { assistant_message_id: id } })
    })
    expect(await screen.findByLabelText('Your answer')).toBeDisabled()
  }
)
