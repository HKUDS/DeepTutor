import { act, fireEvent, render, renderHook, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import type { StreamEvent } from '@/features/chat/model/protocol'
import type { MessageItem } from '@/features/chat/ChatStateAdapter'
import { finalAnswer } from '@/features/notes/components/final-answer'
import NoteCompanion from '@/features/notes/components/NoteCompanion'
import type { NoteCompanionProps } from '@/features/notes/components/note-companion-props'
import { useNoteThreads } from '@/features/notes/components/useNoteThreads'
import {
  leftSuggestions,
  redactCredentials,
  replyFailureText,
} from '@/features/notes/model/reply-failure'
import { noteRequest } from '@/lib/notes-api'

const chat = vi.hoisted(() => ({ current: {} as Record<string, unknown> }))
vi.mock('next/navigation', () => ({
  usePathname: () => '/co-writer/page-1',
  useRouter: () => ({ push: vi.fn() }),
}))
vi.mock('react-i18next', async importOriginal => ({
  ...(await importOriginal<object>()),
  useTranslation: () => ({
    t: (key: string, values: Record<string, unknown> = {}) =>
      key.replace(/{{(\w+)}}/g, (_, name) => String(values[name])),
    i18n: { language: 'en' },
  }),
}))
vi.mock('@/features/chat/ChatStateAdapter', () => ({ useChatStateAdapter: () => chat.current }))
vi.mock('@/hooks/useResearchOutlineContinuation', () => ({
  useResearchOutlineContinuation: () => vi.fn(),
}))
vi.mock('@/components/chat/home/SessionViewerPanel', () => ({ default: () => null }))
vi.mock('@/components/chat/home/ChatViewerBridges', () => ({ ChatViewerBridges: () => null }))
// The transcript is the chat's own; these tests are about what Dito gives it.
vi.mock('@/features/chat/messages', () => ({
  RoughActionButton: ({ label, onClick }: { label: string; onClick: () => void }) => (
    <button onClick={onClick}>{label}</button>
  ),
  ChatMessageList: (props: {
    messages: MessageItem[]
    canResendLastTurn: boolean
    onResendLastTurn: () => void
    assistantActions: (message: MessageItem) => React.ReactNode
  }) => (
    <div>
      {props.messages.map((message, i) => (
        <div key={i}>
          <p>{message.content}</p>
          {message.events
            ?.filter(e => e.type === 'error')
            .map((e, n) => (
              <p role="alert" key={n}>
                {e.content}
              </p>
            ))}
          {message.role === 'assistant' && props.assistantActions(message)}
        </div>
      ))}
      {props.canResendLastTurn && <button onClick={props.onResendLastTurn}>Resend</button>}
    </div>
  ),
}))
vi.mock('@/lib/llm-options', async importOriginal => ({
  ...(await importOriginal<object>()),
  listLLMOptions: vi.fn(async () => ({
    active: { profile_id: 'p1', model_id: 'm1' },
    options: [
      { profile_id: 'p1', model_id: 'm1', profile_name: 'A', model: 'model-a', model_name: 'a', provider: 'x', provider_label: 'Cloud', is_active_default: true },
      { profile_id: 'p2', model_id: 'm2', profile_name: 'B', model: 'model-b', model_name: 'b', provider: 'y', provider_label: 'Direct', is_active_default: false },
    ],
  })),
}))
vi.mock('@/lib/notes-api', () => ({
  noteRequest: vi.fn(async () => ({})),
  createNote: vi.fn(),
  saveNote: vi.fn(),
  listThreads: vi.fn(async () => ({ threads: [] })),
  anchorThread: vi.fn(async () => ({})),
  deleteThread: vi.fn(),
}))

let seq = 0
const event = (
  type: StreamEvent['type'],
  content = '',
  metadata: Record<string, unknown> = {}
): StreamEvent => ({
  type, content, metadata, source: 'chat', stage: 'responding',
  session_id: 's', turn_id: 't', seq: ++seq, timestamp: seq,
})
const round = (id: string, content: string) =>
  event('content', content, { call_id: id, call_kind: 'agent_loop_round' })
const status = (id: string, role: string) =>
  event('progress', '', {
    call_id: id, call_kind: 'agent_loop_round', trace_kind: 'call_status',
    call_state: 'complete', call_role: role,
  })
const NARRATION = '我先读取整页。'
const ANSWER = '## 小结\n\n- 分数 $\\frac{2}{4}$\n- 等于 $\\frac{1}{2}$\n\n要我出题吗？'
const RAW_401 =
  "Error code: 401 - {'error': {'message': 'Authentication Fails, Your api key: ****9f3c is invalid'}}"

/* ── Which part of a reply goes on the page ─────────────────────────── */
it('takes only what was written after the last tool call, format intact', () => {
  const live = [
    round('r1', '我先'), round('r1', '读取整页。'), status('r1', 'narration'),
    event('tool_call', 'note_read', { call_id: 'c1' }),
    event('tool_result', 'five blocks', { call_id: 'c1' }),
    event('thinking', 'private reasoning', { call_id: 'r2', call_kind: 'agent_loop_round' }),
    round('r2', ANSWER.slice(0, 9)), round('r2', ANSWER.slice(9)), status('r2', 'finish'),
  ]
  expect(finalAnswer({ content: NARRATION + ANSWER, events: live })).toBe(ANSWER)
  // Reloaded: the preview has no text, only where in the answer the call sat.
  const reloaded = [
    event('tool_call', 'note_read', { call_id: 'c1', assistant_content_offset: NARRATION.length }),
    event('tool_result', 'five blocks', { call_id: 'c1' }),
    event('done'),
  ]
  expect(finalAnswer({ content: NARRATION + ANSWER, events: reloaded })).toBe(ANSWER)
})
it('cuts a reloaded reply where the tool ran, counting characters as the server does', () => {
  const at = (offset: number) => [
    event('tool_call', 'note_read', { call_id: 'c1', assistant_content_offset: offset }),
  ]
  expect(finalAnswer({ content: '📘先读。# 标题', events: at(4) })).toBe('# 标题')
  // Saving added a space beside each emphasis mark before the cut.
  expect(finalAnswer({ content: '先 **读** 。\n\n答案', events: at(7) })).toBe('答案')
})
it('skips the narration of every tool round', () => {
  const events = [
    round('r1', 'First.'), event('tool_call', 'note_read', { call_id: 'c1' }),
    event('tool_result', 'ok', { call_id: 'c1' }),
    round('r2', 'Then.'), event('tool_call', 'rag', { call_id: 'c2' }),
    event('tool_result', 'ok', { call_id: 'c2' }),
    round('r3', 'Answer.'),
  ]
  expect(finalAnswer({ content: 'First.Then.Answer.', events })).toBe('Answer.')
})
it('keeps a whole answer when no tool divided it', () => {
  expect(finalAnswer({ content: ' Plain ', events: [] })).toBe('Plain')
  const truncated = [
    round('r1', 'Half an '),
    event('thinking', 'go on', { call_id: 'r2', call_kind: 'agent_loop_round' }),
    round('r2', 'answer.'),
  ]
  expect(finalAnswer({ content: 'Half an answer.', events: truncated })).toBe('Half an answer.')
})
it('has nothing to add when the reply ended in tool work', () => {
  const events = [
    round('r1', NARRATION), event('tool_call', 'note_read', { call_id: 'c1' }),
    event('tool_result', 'ok', { call_id: 'c1' }),
  ]
  expect(finalAnswer({ content: NARRATION, events })).toBe('')
})

/* ── What a failure may say ─────────────────────────────────────────── */
it('never shows a credential, whole or masked', () => {
  for (const [text, secret] of [
    [RAW_401, '9f3c'],
    ['Incorrect API key provided: sk-ab***xyz1. See docs', 'xyz1'],
    ['Authorization: Bearer abc.def-123456', 'abc.def'],
    ['Rejected key ab12****cd34', 'cd34'],
  ]) {
    expect(redactCredentials(text)).not.toContain(secret)
    expect(replyFailureText(text)).not.toContain(secret)
  }
  expect(redactCredentials('The page is empty.')).toBe('The page is empty.')
})
it('turns raw payloads into advice and leaves readable sentences alone', () => {
  expect(replyFailureText(RAW_401)).toMatch(/did not accept the saved credentials/)
  expect(replyFailureText("Error code: 400 - {'error': 'bad'}")).toMatch(/refused this request/)
  expect(replyFailureText('HTTP 429: slow down')).toMatch(/rate-limiting/)
  expect(replyFailureText('HTTP 503 {"error":"x"}')).toMatch(/on its side/)
  expect(replyFailureText('HTTP 402: {"error":"x"}')).toMatch(/insufficient credits/)
  const readable = 'm refused this request (Cloud, HTTP 400): Invalid body. Switch to another model.'
  expect(replyFailureText(readable)).toBe(readable)
})
it('knows when a failed attempt had already proposed edits', () => {
  expect(leftSuggestions([event('tool_call', 'note_read')])).toBe(false)
  expect(leftSuggestions([event('tool_call', 'note_suggest')])).toBe(true)
})

/* ── The panel ──────────────────────────────────────────────────────── */
const user = { id: 1, role: 'user', content: 'Summarize this page.', events: [] }
function setChat(messages: unknown[], state: Record<string, unknown> = {}) {
  const fns = Object.fromEntries(
    ['submitUserReply', 'cancelStreamingTurn', 'setLLMSelection', 'deleteTurn', 'editMessage',
     'switchBranch', 'loadMessageTrace', 'releaseMessageTrace', 'discardFailedSubmission',
     'retryFailedSubmission', 'loadSession', 'showCachedSession', 'configureSession',
     'sendMessage', 'regenerateLastMessage', 'resendLastMessage', 'setKBs',
    ].map(name => [name, vi.fn()])
  )
  chat.current = {
    ...fns,
    newSession: vi.fn(() => 'draft'),
    sessionStatuses: {},
    state: {
      messages, isStreaming: false, lastTurnFailed: false, sessionId: 's', sessionKey: 'draft',
      boundFromKey: null, selectedBranches: {}, language: 'en', llmSelection: null, ...state,
    },
  }
  return fns
}
const props = (over: Partial<NoteCompanionProps> = {}): NoteCompanionProps => ({
  pageId: 'page-1',
  thread: { key: 's', sessionId: 's', blockId: 'b', quote: '', origin: 'ask' },
  bound: true, threads: [], blockText: () => 'A line', blockKind: () => 'paragraph', focus: null,
  onAskFocus: vi.fn(), onDismissFocus: vi.fn(), prefill: null, onSend: vi.fn(), onMake: vi.fn(),
  onRegenerate: vi.fn(), onResend: vi.fn(), onSelect: vi.fn(), onNewHere: vi.fn(),
  onJump: vi.fn(), onSuggestions: vi.fn(), onClose: vi.fn(), ...over,
})
async function show(over: Partial<NoteCompanionProps> = {}) {
  const value = props(over)
  const view = render(<NoteCompanion {...value} />)
  await waitFor(() => expect(screen.getByRole('button', { name: 'Select model' })).toBeEnabled())
  return { value, ...view }
}
beforeEach(() => {
  vi.mocked(noteRequest).mockResolvedValue({})
})

it('files only the final answer for review', async () => {
  const events = [
    round('r1', NARRATION), event('tool_call', 'note_read', { call_id: 'c1' }),
    event('tool_result', 'ok', { call_id: 'c1' }), round('r2', ANSWER),
  ]
  setChat([user, { id: 2, role: 'assistant', content: NARRATION + ANSWER, events }])
  const { value } = await show()
  await act(async () => fireEvent.click(screen.getByText('Insert below the line')))
  expect(noteRequest).toHaveBeenCalledWith(
    '/page-1/suggestions',
    expect.objectContaining({ operation: 'insert', block_id: 'b', markdown: ANSWER })
  )
  expect(value.onSuggestions).toHaveBeenCalled()
})
it('says a failed reply failed, hides the key, and resends only on a click', async () => {
  const fns = setChat(
    [user, { id: 2, role: 'assistant', content: '', events: [event('error', RAW_401, { turn_terminal: true })] }],
    { lastTurnFailed: true }
  )
  const { value, container } = await show()
  expect(screen.getByText('This reply did not finish.')).toBeInTheDocument()
  expect(container).not.toHaveTextContent('9f3c')
  expect(screen.getByRole('alert')).toHaveTextContent('did not accept the saved credentials')
  expect(screen.getByText('Summarize this page.')).toBeInTheDocument()
  const recovery = screen.getByRole('group', { name: 'Resend' })
  expect(recovery).toHaveTextContent('Resend will use model-a from Cloud.')
  expect(recovery).not.toHaveTextContent('left suggestions')
  fireEvent.click(within(recovery).getByRole('button', { name: 'Change model' }))
  fireEvent.click(within(screen.getByTestId('model-selector-menu')).getByText('model-b'))
  expect(fns.setLLMSelection).toHaveBeenCalledWith({ profile_id: 'p2', model_id: 'm2' })
  expect(value.onResend).not.toHaveBeenCalled()
  fireEvent.click(screen.getByRole('button', { name: 'Resend' }))
  expect(value.onResend).toHaveBeenCalledTimes(1)
})
it('warns before repeating an attempt that already left suggestions', async () => {
  const events = [
    event('tool_call', 'note_suggest', { call_id: 'c1' }),
    event('error', 'The model provider interrupted this response.', { turn_terminal: true }),
  ]
  setChat([user, { id: 2, role: 'assistant', content: '', events }], { lastTurnFailed: true })
  await show()
  expect(screen.getByRole('group', { name: 'Resend' })).toHaveTextContent('left suggestions')
})
it('offers no recovery for a stopped or a running reply', async () => {
  const events = [event('error', 'Turn cancelled', { turn_terminal: true, status: 'cancelled' })]
  setChat([user, { id: 2, role: 'assistant', content: '', events }])
  const { rerender, value } = await show()
  expect(screen.queryByRole('group', { name: 'Resend' })).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Resend' })).not.toBeInTheDocument()
  setChat([user, { id: 2, role: 'assistant', content: '', events: [] }], { isStreaming: true })
  rerender(<NoteCompanion {...value} />)
  expect(screen.getByRole('button', { name: 'Stop' })).toBeInTheDocument()
  expect(screen.queryByRole('group', { name: 'Resend' })).not.toBeInTheDocument()
})
it('puts an unsent request back without replacing newer typing', async () => {
  setChat([])
  const { rerender, value } = await show()
  const box = () => screen.getByRole('textbox', { name: 'Message Dito' })
  rerender(<NoteCompanion {...value} prefill={{ id: 1, text: 'Unsent', keepDraft: true }} />)
  expect(box()).toHaveValue('Unsent')
  fireEvent.change(box(), { target: { value: 'Newer' } })
  rerender(<NoteCompanion {...value} prefill={{ id: 2, text: 'Unsent', keepDraft: true }} />)
  expect(box()).toHaveValue('Newer')
})

/* ── Sending from the page ──────────────────────────────────────────── */
function hook(flush: () => Promise<void>) {
  const onError = vi.fn()
  const view = renderHook(() =>
    useNoteThreads({
      pageId: 'page-1', owner: 'local', embedded: false, flush, onSuggestions: vi.fn(), onError,
    })
  )
  act(() => view.result.current.startThread({ blockId: 'b', quote: 'Chosen words' }))
  return { ...view, onError }
}
it('saves the page, then resends once; a failed save resends nothing', async () => {
  const fns = setChat([user], { lastTurnFailed: true })
  const flush = vi.fn(async () => {})
  const { result } = hook(flush)
  await act(() => result.current.resend())
  expect(flush).toHaveBeenCalledTimes(1)
  expect(fns.resendLastMessage).toHaveBeenCalledTimes(1)
  expect(fns.sendMessage).not.toHaveBeenCalled()
  expect(result.current.open?.quote).toBe('Chosen words')

  flush.mockRejectedValueOnce(new Error('offline'))
  await act(() => result.current.resend())
  expect(fns.resendLastMessage).toHaveBeenCalledTimes(1)
})
it('does not resend a turn that did not fail', async () => {
  const fns = setChat([user])
  const { result } = hook(async () => {})
  await act(() => result.current.resend())
  expect(fns.resendLastMessage).not.toHaveBeenCalled()
})
it('hands the request back when the page could not be saved first', async () => {
  const fns = setChat([])
  const { result, onError } = hook(async () => {
    throw new Error('offline')
  })
  await act(async () => result.current.send('Explain this'))
  expect(fns.sendMessage).not.toHaveBeenCalled()
  expect(onError).toHaveBeenCalledWith('offline')
  expect(result.current.prefill).toMatchObject({ text: 'Explain this', keepDraft: true })
  expect(result.current.open?.quote).toBe('Chosen words')
})
