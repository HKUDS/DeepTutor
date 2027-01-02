import { act, createEvent, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import type { ComponentProps, ReactNode } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { PRACTICE_SOLVE_PARAM, stagePracticeSolve } from '@/lib/practice-solve-handoff'
import { notify } from '@/lib/notifications'
import { MAX_QUOTE_LENGTH, quoteText } from '@/lib/quote-attachments'
import { updateRecoveryPrincipal } from '@/lib/recovery-principal'
import { initI18n } from '@/i18n/init'
import type { ChatState, MessageItem } from '@/features/chat/ChatStateAdapter'
import type { StreamEvent } from '@/features/chat/model/protocol'
import { deleteSession, updateSessionOrganization } from '@/lib/session-api'
import { downloadChatMarkdown } from '@/lib/chat-export'
import type { SessionSummary } from '@/lib/session-api'

initI18n('en')

/**
 * Smoke coverage for the chat home surface (DT-21 top-15 gap #2).
 *
 * The page has never been imported by any vitest file, so its streaming
 * state machine and the submission-failure banner had no regression
 * protection. These tests mount the real ChatWorkspace with the
 * ChatStateAdapter mocked at its boundary: state transitions are injected
 * the way the adapter's provider would deliver them (rerender with the
 * next state), while heavy leaf surfaces (composer, message list,
 * pickers via next/dynamic) stay as capturing stubs so the file under
 * test is ChatWorkspace's own wiring.
 */

const fixture = vi.hoisted(() => ({
  adapter: {
    state: null as unknown as ChatState,
    setTools: vi.fn(),
    setCapability: vi.fn(),
    configureSession: vi.fn(),
    setKBs: vi.fn(),
    initializeKBs: vi.fn(),
    setLLMSelection: vi.fn(),
    setPersonaSelection: vi.fn(),
    setAnswerBy: vi.fn(),
    setResourceSelection: vi.fn(),
    setCreateTarget: vi.fn(),
    setReplyLanguageOverride: vi.fn(() => Promise.resolve()),
    sendMessage: vi.fn(),
    queueMessage: vi.fn(),
    withdrawQueuedMessage: vi.fn(),
    cancelStreamingTurn: vi.fn(),
    cancelSessionTurn: vi.fn(),
    submitUserReply: vi.fn(async () => true),
    regenerateLastMessage: vi.fn(),
    resendLastMessage: vi.fn(),
    deleteTurn: vi.fn(async () => ({
      detachedThreadIds: [] as string[],
      deletedMessageIds: [] as number[],
    })),
    editMessage: vi.fn(),
    switchBranch: vi.fn(),
    setNavigationBranches: vi.fn(),
    newSession: vi.fn(() => 'draft:general'),
    loadSession: vi.fn(async (_id: string, _options?: { signal?: AbortSignal }): Promise<MessageItem[]> => []),
    showCachedSession: vi.fn(() => false),
    loadMessageTrace: vi.fn(async () => undefined),
    releaseMessageTrace: vi.fn(),
    renameSessionTitle: vi.fn(async () => undefined),
  },
  getChatConsult: vi.fn(),
  routeSessionId: null as string | null,
  query: '',
  listKnowledgeBases: vi.fn(async (): Promise<Array<Record<string, unknown>>> => []),
  composerProps: null as Record<string, unknown> | null,
  focusComposer: vi.fn(),
  listProps: null as {
    messages: MessageItem[]
    isStreaming: boolean
    canResendLastTurn: boolean
    onRetryTurn?: (message: MessageItem) => void
    onDetachThread?: (thread: SessionSummary) => Promise<void>
    onDeleteTurn?: (messageId: number) => void | Promise<void>
  } | null,
  setActiveSessionId: vi.fn(),
  extraCapabilities: [] as Array<Record<string, unknown>>,
  /** Draw the real settings card and quiz form where the viewer would be. */
  drawSettings: false,
  /** Called with the viewer panel's props on every render. */
  viewerRender: vi.fn((_props: { open?: boolean; configSection?: unknown }) => {}),
  viewer: {
    openFileTab: vi.fn(),
    openWebTab: vi.fn(),
    openMarkdownNoteTab: vi.fn(),
    openQuizFollowupTab: vi.fn(),
    openSideChatTab: vi.fn(),
    openSideChatThread: vi.fn(),
    closeSideChatThread: vi.fn(),
    clearSideChatSource: vi.fn(),
    openGeogebraTab: vi.fn(),
    openSubagentTab: vi.fn(),
    focusActivityHome: vi.fn(),
  },
}))

vi.mock('@/features/chat/ChatStateAdapter', () => ({
  useChatStateAdapter: () => fixture.adapter,
}))

vi.mock('@/features/chat/controllers/useChatRouteSession', () => ({
  useChatRouteSession: () => ({
    sessionId: fixture.routeSessionId,
    router: { push: vi.fn(), replace: vi.fn() },
  }),
}))

vi.mock('next/navigation', async importOriginal => {
  const actual = await importOriginal<typeof import('next/navigation')>()
  return {
    ...actual,
    useSearchParams: () => new URLSearchParams(fixture.query),
  }
})

vi.mock('next/dynamic', () => ({
  // ChatWorkspace mounts pickers/modals off-screen via next/dynamic; a null
  // stub keeps their trees out of the smoke run without touching the shell.
  default: () => () => null,
}))

// The viewer is a separate surface with its own suite; here its imperative
// handle is a spy so ChatWorkspace's calls into it stay observable.
vi.mock('@/components/chat/home/LazySessionViewerPanel', async () => {
  const { forwardRef, useImperativeHandle } = await import('react')
  const { default: Card } = await import('@/components/chat/home/CapabilityConfigCard')
  const { default: QuizForm } = await import('@/components/quiz/QuizConfigPanel')
  type CardProps = ComponentProps<typeof Card>
  type FormProps = ComponentProps<typeof QuizForm>
  return {
    default: forwardRef(function StubViewer(
      props: { open?: boolean; configSection?: unknown },
      ref
    ) {
      fixture.viewerRender(props)
      useImperativeHandle(ref, () => fixture.viewer as never, [])
      if (!fixture.drawSettings || !props.configSection) return null
      // next/dynamic is stubbed above, so take what ChatWorkspace passes to
      // the lazy card and form, and give it to the real ones.
      const { children, ...card } = (props.configSection as { props: CardProps }).props
      return (
        <div data-testid="settings">
          <Card {...card}>
            <QuizForm {...(children as unknown as { props: FormProps }).props} />
          </Card>
        </div>
      )
    }),
  }
})

vi.mock('@/features/capabilities/useCapabilityCatalog', () => ({
  useCapabilityCatalog: () => ({
    capabilities: [
      {
        value: '',
        label: 'Chat',
        description: '',
        allowedTools: ['web_search', 'reason'],
        defaultTools: [],
      },
      ...fixture.extraCapabilities,
    ],
    visibleCapabilities: [{ value: '', label: 'Chat', description: '', allowedTools: [] }],
    isLoading: false,
  }),
}))

vi.mock('@/context/AppShellContext', () => ({
  useAppShell: () => ({
    setActiveSessionId: fixture.setActiveSessionId,
    language: 'en',
  }),
}))

vi.mock('@/hooks/useChatWorkspaces', () => ({
  useChatWorkspaces: () => ({ workspaces: [], error: '' }),
}))

vi.mock('@/hooks/useWorkspaceBinding', () => ({
  useWorkspaceBinding: () => ({
    selectWorkspace: vi.fn(),
    error: '',
    pending: false,
  }),
}))

vi.mock('@/hooks/useComposerResources', () => ({
  useComposerResources: () => ({ skills: [], mcp: [] }),
}))

vi.mock('@/hooks/useLLMOptions', () => ({
  useLLMOptions: () => ({
    options: [],
    activeDefault: null,
    loading: false,
    error: '',
    refresh: vi.fn(),
  }),
}))

vi.mock('@/hooks/useContextBudget', () => ({
  useContextBudget: () => null,
}))


vi.mock('@/lib/session-api', () => ({
  fetchSessionAskHint: vi.fn(async () => ''),
  updateSessionOrganization: vi.fn(async () => ({})),
  getSessionOrganization: vi.fn(async (sessionId: string) => ({
    session_id: sessionId,
    title: '',
    preferences: {},
  })),
  deleteSession: vi.fn(async () => undefined),
  listSessionThreads: vi.fn(async () => []),
}))

vi.mock('@/features/knowledge/api/catalog', () => ({
  listKnowledgeBases: fixture.listKnowledgeBases,
}))

vi.mock('@/lib/chat-consult', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/chat-consult')>()),
  getChatConsult: fixture.getChatConsult,
}))

vi.mock('@/lib/auth', () => ({
  fetchAuthStatus: vi.fn(async () => null),
}))

vi.mock('@/lib/tools-settings', () => ({
  getEnabledOptionalTools: vi.fn(async () => []),
  invalidateEnabledOptionalToolsCache: vi.fn(),
}))

vi.mock('@/lib/notifications', () => ({
  notify: vi.fn(),
}))

vi.mock('@/lib/chat-export', () => ({
  downloadChatMarkdown: vi.fn(),
}))

vi.mock('@/components/chat/home/ChatComposer', () => ({
  default: (
    props: Record<string, unknown> & {
      isStreaming?: boolean
      onSend?: (content: string) => void
      inputHeader?: ReactNode
      focusInputRef?: { current: (() => void) | null }
    }
  ) => {
    fixture.composerProps = props
    if (props.focusInputRef) props.focusInputRef.current = fixture.focusComposer
    return (
      <div data-testid="composer" data-streaming={props.isStreaming ? 'true' : 'false'}>
        {props.inputHeader}
        <button type="button" onClick={() => props.onSend?.('Explain photosynthesis')}>
          Send
        </button>
      </div>
    )
  },
}))

vi.mock('@/features/chat/messages', () => ({
  RoughActionButton: ({ label, onClick }: { label: string; onClick: () => void }) => (
    <button type="button" onClick={onClick}>{label}</button>
  ),
  ChatMessageList: (props: {
    messages: MessageItem[]
    isStreaming: boolean
    canResendLastTurn: boolean
    assistantActions?: (message: MessageItem) => ReactNode
    onDeleteTurn?: (messageId: number) => void | Promise<void>
  }) => {
    fixture.listProps = props
    return (
      <div data-testid="message-list" data-streaming={props.isStreaming ? 'true' : 'false'}>
        {props.messages.map((message, index) => (
          <div key={message.id ?? index} data-role={message.role} data-chat-message-id={message.id}>
            {message.content}
            {message.role === 'assistant' && props.assistantActions?.(message)}
          </div>
        ))}
      </div>
    )
  },
}))

vi.mock('@/components/chat/home/StarterSuggestions', () => ({
  default: () => <div data-testid="starter-suggestions" />,
}))

vi.mock('@/components/chat/home/TurnNavigator', () => ({
  TurnNavigator: () => null,
}))

vi.mock('@/components/chat/preview/FilePreviewDrawer', () => ({
  default: () => null,
}))

vi.mock('@/components/watching/WatchingWorkspace', () => ({
  WatchingSessionBridge: () => null,
  WatchingSurface: () => null,
}))

vi.mock('@/components/watching/WatchingPane', () => ({
  WatchingPane: () => null,
  WATCHING_ASK_EVENT: 'dt:watching-ask',
}))

const { default: ChatWorkspace } = await import('@/features/chat/components/ChatWorkspace')
const { default: SessionPage } = await import('@/app/(shell)/(workspace)/chat/[sessionId]/page')

function emptyChatState(): ChatState {
  return {
    sessionKey: 'draft:general',
    sessionId: null,
    sessionTitle: '',
    enabledTools: [],
    activeCapability: '',
    workspaceMode: null,
    knowledgeBases: [],
    knowledgeBasesInitialized: true,
    llmSelection: null,
    masteryPathId: null,
    masterySessionMode: null,
    noteDocumentId: null,
    createTarget: null,
    workspaceId: null,
    personaSelection: '',
    answerBy: null,
    resourceSelection: { skills: [], mcp: [] },
    messages: [],
    isStreaming: false,
    currentStage: '',
    language: 'en',
    replyLanguageOverride: null,
    selectedBranches: {},
    lastTurnFailed: false,
    submissionFailed: false,
    submissionErrorMessage: '',
    submissionNoLlmAccess: false,
    submissionNeedsReview: false,
    submissionNotSaved: false,
    submissionUnconfirmed: false,
    queuedMessages: [],
  }
}

function streamEvent(
  type: StreamEvent['type'],
  content: string,
  extra: Partial<StreamEvent> = {}
): StreamEvent {
  return {
    type,
    source: 'chat',
    stage: 'responding',
    content,
    timestamp: Date.now() / 1000,
    ...extra,
  } as StreamEvent
}

function renderWorkspace() {
  return render(<ChatWorkspace />)
}

/** Move the mocked adapter to its next state the way its provider would. */
function applyState(patch: Partial<ChatState>) {
  fixture.adapter.state = { ...fixture.adapter.state, ...patch }
}

describe('ChatWorkspace smoke', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    fixture.routeSessionId = null
    fixture.getChatConsult.mockResolvedValue({
      settings: { knowledge_bases: [], consult_partner_id: null, subagent_consult_budget: null },
      agents: {}, partners: { 'tutor-a': 'Tutor' }, system_budget: 3,
    })
    fixture.query = ''
    fixture.listKnowledgeBases.mockResolvedValue([])
    fixture.composerProps = null
    fixture.listProps = null
    fixture.extraCapabilities = []
    fixture.drawSettings = false
    fixture.adapter.state = emptyChatState()
    window.localStorage.clear()
  })

  it('uses the first transcript user as the Markdown download title', async () => {
    const messages: MessageItem[] = [
      { id: 1, role: 'user', content: '', hiddenFromTranscript: true, parentMessageId: null },
      { id: 2, role: 'assistant', content: 'Opening reply', parentMessageId: 1 },
      { id: 3, role: 'user', content: 'Visible question', parentMessageId: 2 },
    ]
    fixture.routeSessionId = 'A'
    applyState({ sessionId: 'A', sessionKey: 'A', sessionTitle: 'Renamed conversation', messages })
    renderWorkspace()

    fireEvent.click(await screen.findByRole('button', { name: 'Conversation actions' }))
    fireEvent.click(screen.getByRole('menuitem', { name: 'Download Markdown' }))
    expect(downloadChatMarkdown).toHaveBeenCalledWith(messages.slice(1), { title: 'Visible question' })
  })

  it('waits for the URL session load before reporting a missing resource message', async () => {
    fixture.routeSessionId = 'linked-session'
    fixture.query = 'message_id=missing'
    applyState({ sessionId: 'linked-session', sessionKey: 'linked-session' })
    let finish!: (messages: MessageItem[]) => void
    fixture.adapter.loadSession.mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
    const view = renderWorkspace()
    expect(notify).not.toHaveBeenCalledWith('The original message could not be found.', expect.anything())
    await act(async () => { finish([]) })
    await waitFor(() => expect(notify).toHaveBeenCalledWith('The original message could not be found.', { tone: 'error' }))
    view.unmount()
  })

  it('waits for cached session revalidation before reporting a missing linked message', async () => {
    fixture.routeSessionId = 'linked-session'
    fixture.query = 'message_id=missing'
    applyState({ sessionId: 'linked-session', sessionKey: 'linked-session' })
    fixture.adapter.showCachedSession.mockReturnValueOnce(true)
    let finish!: (messages: MessageItem[]) => void
    fixture.adapter.loadSession.mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
    const view = renderWorkspace()
    await act(async () => {})
    expect(notify).not.toHaveBeenCalledWith('The original message could not be found.', expect.anything())
    await act(async () => { finish([]) })
    await waitFor(() => expect(notify).toHaveBeenCalledWith('The original message could not be found.', { tone: 'error' }))
    view.unmount()
  })

  it('handles a link to an already-selected session without reloading', async () => {
    const view = renderWorkspace()
    applyState({ sessionId: 'linked-session', sessionKey: 'linked-session' })
    fixture.routeSessionId = 'linked-session'
    fixture.query = 'message_id=missing'
    view.rerender(<ChatWorkspace />)
    await waitFor(() => expect(notify).toHaveBeenCalledWith('The original message could not be found.', { tone: 'error' }))
    expect(fixture.adapter.loadSession).not.toHaveBeenCalled()
    view.unmount()
  })

  it('uses the URL message id to reveal and scroll the loaded branch', async () => {
    fixture.routeSessionId = 'linked-session'
    fixture.query = 'message_id=pb_answer'
    const messages: MessageItem[] = [
      { id: 'pb_question', role: 'user', content: 'Question', parentMessageId: null },
      { id: 'pb_answer', role: 'assistant', content: 'Answer', parentMessageId: 'pb_question' },
      { id: 'other', role: 'user', content: 'Other', parentMessageId: null },
    ]
    applyState({ sessionId: 'linked-session', sessionKey: 'linked-session', messages, selectedBranches: { null: 'other' } })
    let finish!: (messages: MessageItem[]) => void
    fixture.adapter.loadSession.mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
    const previousScroll = HTMLElement.prototype.scrollTo
    const scroll = vi.fn()
    HTMLElement.prototype.scrollTo = scroll
    const view = renderWorkspace()
    try {
      expect(fixture.adapter.setNavigationBranches).not.toHaveBeenCalled()
      await act(async () => { finish(messages) })
      await waitFor(() => expect(fixture.adapter.setNavigationBranches).toHaveBeenCalledWith('linked-session', expect.any(String), { null: 'pb_question', pb_question: 'pb_answer' }))
      await waitFor(() => expect(scroll).toHaveBeenCalled())
      expect(view.container.querySelector('[data-chat-message-id="pb_answer"]')).toHaveClass('turn-flash')
    } finally {
      view.unmount()
      HTMLElement.prototype.scrollTo = previousScroll
    }
  })

  it('downloads the older version of an edited question when it is the one on screen', async () => {
    const messages: MessageItem[] = [
      { id: 1, parentMessageId: null, role: 'user', content: 'First wording' },
      { id: 2, parentMessageId: 1, role: 'assistant', content: 'First answer' },
      { id: 3, parentMessageId: null, role: 'user', content: 'Edited wording' },
      { id: 4, parentMessageId: 3, role: 'assistant', content: 'Edited answer' },
    ]
    applyState({ sessionId: 'A', sessionKey: 'A', messages, selectedBranches: { null: 1 } })
    renderWorkspace()
    fireEvent.click(await screen.findByRole('button', { name: 'Conversation actions' }))
    fireEvent.click(screen.getByRole('menuitem', { name: 'Download Markdown' }))
    expect(downloadChatMarkdown).toHaveBeenLastCalledWith(messages.slice(0, 2), { title: 'First wording' })
  })

  it('aborts the old cold load when the route remounts for another session', async () => {
    fixture.routeSessionId = 'A'
    fixture.adapter.loadSession.mockImplementationOnce(() => new Promise(() => {}))
    const first = await SessionPage({ params: Promise.resolve({ sessionId: 'A' }) })
    const next = await SessionPage({ params: Promise.resolve({ sessionId: 'B' }) })
    const view = render(first)
    await act(async () => {})
    const signal = fixture.adapter.loadSession.mock.calls[0][1]?.signal
    expect(signal?.aborted).toBe(false)
    fixture.routeSessionId = 'B'
    await act(async () => { view.rerender(next) })
    expect(fixture.adapter.loadSession.mock.calls[1][0]).toBe('B')
    expect(signal?.aborted).toBe(true)
  })

  it('keeps the reader in control between the two cold-load positioning frames', async () => {
    const messages: MessageItem[] = [{ id: 1, role: 'assistant', content: 'Long answer' }]
    fixture.routeSessionId = 'cold-chat'
    applyState({ sessionId: 'cold-chat', sessionKey: 'cold-chat', messages })
    let finishLoad!: (messages: never[]) => void
    fixture.adapter.loadSession.mockImplementationOnce(() => new Promise(resolve => { finishLoad = resolve }))
    vi.useFakeTimers({ toFake: ['requestAnimationFrame', 'cancelAnimationFrame'] })
    const frame = () => act(async () => { vi.advanceTimersToNextFrame() })
    const view = renderWorkspace()
    try {
      await act(async () => { await vi.dynamicImportSettled() })
      await frame()
      await frame()
      expect(screen.queryByTestId('message-list')).not.toBeInTheDocument()
      await act(async () => { finishLoad([]) })
      const transcript = (await screen.findByTestId('message-list'))
        .closest<HTMLDivElement>('[data-chat-scroll-root]')!
      let top = 800
      Object.defineProperties(transcript, {
        clientHeight: { get: () => 200 },
        scrollHeight: { get: () => 1000 },
        scrollTop: {
          get: () => top,
          set: (value: number) => { top = Math.min(value, 800) },
        },
      })
      applyState({ messages: [{ ...messages[0], content: 'Measured long answer' }] })
      view.rerender(<ChatWorkspace />)
      await frame()
      top = 799
      fireEvent.scroll(transcript)
      const jump = screen.getByRole('button', { name: 'Jump to latest' })
      expect(jump).toBeVisible()
      await frame()
      expect(top).toBe(799)
      expect(jump).toBeVisible()
    } finally {
      view.unmount()
      vi.useRealTimers()
    }
  })

  it('ignores a header delete that resolves after its page unmounted', async () => {
    let finish!: () => void
    vi.mocked(deleteSession).mockReturnValueOnce(new Promise<void>(resolve => { finish = resolve }))
    vi.spyOn(window, 'confirm').mockReturnValueOnce(true)
    fixture.routeSessionId = 'A'
    applyState({ sessionId: 'A', sessionKey: 'A' })
    const first = await SessionPage({ params: Promise.resolve({ sessionId: 'A' }) })
    const next = await SessionPage({ params: Promise.resolve({ sessionId: 'B' }) })
    const view = render(first)
    await act(async () => {})
    fireEvent.click(await screen.findByRole('button', { name: 'Conversation actions' }))
    fireEvent.click(screen.getByRole('menuitem', { name: 'Delete chat' }))
    expect(deleteSession).toHaveBeenCalledTimes(1)

    fixture.routeSessionId = 'B'
    applyState({ sessionId: 'B', sessionKey: 'B' })
    await act(async () => { view.rerender(next) })
    await act(async () => { finish() })
    expect(fixture.adapter.newSession).not.toHaveBeenCalled()
    expect(fixture.adapter.cancelSessionTurn).not.toHaveBeenCalled()
  })

  it.each([
    ['isComposing', { isComposing: true }],
    ['key code 229', { keyCode: 229 }],
  ])('leaves a half-typed title to the input method (%s)', async (_, composing) => {
    fixture.routeSessionId = 'A'
    applyState({ sessionId: 'A', sessionKey: 'A', sessionTitle: 'Old title' })
    renderWorkspace()
    const edit = () => {
      fireEvent.click(screen.getByRole('button', { name: 'Old title' }))
      return screen.getByRole('textbox', { name: 'Session title' })
    }
    await act(async () => {})
    let input = edit()
    fireEvent.change(input, { target: { value: 'Old title zhong' } })
    for (const key of ['Enter', 'Escape']) {
      const event = createEvent.keyDown(input, { key, ...composing })
      // In the app React listens on the document, beside the viewer panel.
      const stop = vi.spyOn(event, 'stopImmediatePropagation')
      expect(fireEvent(input, event)).toBe(true)
      expect(stop).toHaveBeenCalledOnce()
      expect(input).toBeInTheDocument()
      expect(input).toHaveValue('Old title zhong')
    }
    expect(fixture.adapter.renameSessionTitle).not.toHaveBeenCalled()

    fireEvent.keyDown(input, { key: 'Escape' })
    expect(input).not.toBeInTheDocument()
    expect(fixture.adapter.renameSessionTitle).not.toHaveBeenCalled()

    input = edit()
    fireEvent.change(input, { target: { value: 'Old title 中' } })
    await act(async () => { fireEvent.keyDown(input, { key: 'Enter' }) })
    expect(fixture.adapter.renameSessionTitle).toHaveBeenCalledExactlyOnceWith('Old title 中')
  })

  it('remembers a consult partner on reopening only its own conversation, including deselection', async () => {
    updateRecoveryPrincipal({ enabled: false, authenticated: false })
    try {
      applyState({ sessionId: 'partner-chat', sessionKey: 'partner-chat' })
      const first = renderWorkspace()
      await act(async () => {})
      act(() => (fixture.composerProps!.onSelectPartner as (id: string | null) => void)('tutor-a'))
      first.unmount()

      const reopened = renderWorkspace()
      await act(async () => {})
      expect(fixture.composerProps!.selectedPartner).toBe('tutor-a')
      applyState({ sessionId: 'another-chat', sessionKey: 'another-chat' })
      reopened.rerender(<ChatWorkspace />)
      expect(fixture.composerProps!.selectedPartner).toBeNull()
      applyState({ sessionId: 'partner-chat', sessionKey: 'partner-chat' })
      reopened.rerender(<ChatWorkspace />)
      expect(fixture.composerProps!.selectedPartner).toBe('tutor-a')
      act(() => (fixture.composerProps!.onSelectPartner as (id: string | null) => void)(null))
      reopened.unmount()
      const cleared = renderWorkspace()
      await act(async () => {})
      expect(fixture.composerProps!.selectedPartner).toBeNull()
      cleared.unmount()
    } finally {
      updateRecoveryPrincipal(null)
    }
  })

  it('loads the current workspace voice for new chats only', async () => {
    fixture.getChatConsult.mockResolvedValue({
      persona: 'teacher', persona_available: true,
      settings: { knowledge_bases: [], consult_partner_id: null },
      agents: {}, partners: {}, system_budget: 3,
    })
    const view = renderWorkspace()
    await waitFor(() => expect(fixture.adapter.setPersonaSelection).toHaveBeenCalledWith('teacher'))
    expect(fixture.getChatConsult).toHaveBeenCalledWith('')
    applyState({ sessionId: 'saved', sessionKey: 'saved', workspaceId: 'ws_a' })
    view.rerender(<ChatWorkspace />)
    await waitFor(() => expect(fixture.getChatConsult).toHaveBeenCalledWith('ws_a'))
    expect(fixture.adapter.setPersonaSelection).toHaveBeenCalledTimes(1)
  })

  it('never overwrites a manual persona clear with a late workspace response', async () => {
    let resolve!: (options: object) => void
    fixture.getChatConsult.mockReturnValue(new Promise(done => { resolve = done }))
    renderWorkspace()
    act(() => (fixture.composerProps!.onPersonaSelectionChange as (name: string) => void)(''))
    await act(async () => resolve({ persona: 'teacher', settings: { knowledge_bases: [] }, agents: {}, partners: {} }))
    expect(fixture.adapter.setPersonaSelection).toHaveBeenCalledWith('')
    expect(fixture.adapter.setPersonaSelection).not.toHaveBeenCalledWith('teacher')
  })

  it('preselects the account Partner and sends an explicit clear before the first turn', async () => {
    fixture.getChatConsult.mockResolvedValue({
      settings: { knowledge_bases: [], consult_partner_id: 'tutor-a', subagent_consult_budget: 7 },
      agents: {}, partners: { 'tutor-a': 'Tutor' }, system_budget: 3,
    })
    renderWorkspace()
    await waitFor(() => expect(fixture.composerProps!.selectedPartner).toBe('tutor-a'))
    expect(fixture.composerProps!.subagentBudget).toBe(7)
    act(() => (fixture.composerProps!.onSelectPartner as (id: string | null) => void)(null))
    fireEvent.click(screen.getByText('Send'))
    await waitFor(() => expect(fixture.adapter.sendMessage).toHaveBeenCalled())
    expect(fixture.adapter.sendMessage.mock.calls[0][2].consult_partner_id).toBe('')
  })

  it('preselects the connected agent alongside a document and respects the session budget', async () => {
    applyState({ knowledgeBases: ['docs'] })
    fixture.listKnowledgeBases.mockResolvedValue([
      { name: 'docs' }, { id: 'account:kb:max', name: 'max', metadata: { type: 'subagent', agent_kind: 'opencode' } },
    ])
    fixture.getChatConsult.mockResolvedValue({
      settings: { knowledge_bases: ['account:kb:max'], subagent_consult_budget: 8 },
      agents: { 'account:kb:max': 'max' }, partners: {}, system_budget: 3,
    })
    const view = renderWorkspace()
    await waitFor(() => expect(fixture.adapter.setKBs).toHaveBeenCalledWith(['docs', 'account:kb:max']))
    applyState({ sessionId: 'existing', sessionKey: 'existing', subagentConsultBudget: 2 })
    view.rerender(<ChatWorkspace />)
    await waitFor(() => expect(fixture.composerProps!.subagentBudget).toBe(2))
    expect(fixture.adapter.setKBs).toHaveBeenCalledTimes(1)
  })

  it('warns about a revoked default without selecting a different Partner', async () => {
    fixture.getChatConsult.mockResolvedValue({
      settings: { knowledge_bases: [], consult_partner_id: 'gone' },
      agents: {}, partners: { other: 'Other' }, system_budget: 3,
    })
    renderWorkspace()
    await screen.findByRole('alert')
    expect(fixture.composerProps!.selectedPartner).toBeNull()
  })

  it('initializes an untouched draft from its only ready default KB', async () => {
    applyState({ knowledgeBasesInitialized: false })
    fixture.listKnowledgeBases.mockResolvedValue([
      { id: 'workspace:kb:physics', name: 'physics', is_default: true, status: 'ready' },
    ])
    renderWorkspace()
    await waitFor(() => expect(fixture.adapter.initializeKBs).toHaveBeenCalledWith(
      'draft:general', null, ['workspace:kb:physics'],
    ))
  })

  it('does not replace an explicit empty selection', async () => {
    fixture.listKnowledgeBases.mockResolvedValue([
      { id: 'workspace:kb:physics', name: 'physics', is_default: true, status: 'ready' },
    ])
    renderWorkspace()
    await waitFor(() => expect(fixture.listKnowledgeBases).toHaveBeenCalled())
    expect(fixture.adapter.initializeKBs).not.toHaveBeenCalled()
  })

  it('does not invent a selection for multiple KBs', async () => {
    applyState({ knowledgeBasesInitialized: false })
    fixture.listKnowledgeBases.mockResolvedValue([
      { name: 'physics', is_default: true, status: 'ready' },
      { name: 'chemistry', is_default: false, status: 'ready' },
    ])
    renderWorkspace()
    await waitFor(() => expect(fixture.adapter.initializeKBs).toHaveBeenCalledWith(
      'draft:general', null, [],
    ))
  })

  it('does not select an unavailable default', async () => {
    applyState({ knowledgeBasesInitialized: false })
    fixture.listKnowledgeBases.mockResolvedValue([
      { name: 'physics', is_default: true, status: 'unavailable', available: false },
    ])
    renderWorkspace()
    await waitFor(() => expect(fixture.adapter.initializeKBs).toHaveBeenCalledWith(
      'draft:general', null, [],
    ))
  })

  it('keeps a connected agent selected when a workspace lists it by account ref', async () => {
    // Inside a workspace, account-level agents come back as `account:kb:<name>`.
    fixture.listKnowledgeBases.mockResolvedValue([
      { id: 'account:kb:max', name: 'max', metadata: { type: 'subagent', agent_kind: 'opencode' } },
    ])
    const view = renderWorkspace()
    await waitFor(() => expect(fixture.composerProps!.connectedAgents).toEqual([
      { name: 'max', kind: 'opencode' },
    ]))

    act(() => (fixture.composerProps!.onSelectAgent as (name: string | null) => void)('max'))
    expect(fixture.adapter.setKBs).toHaveBeenLastCalledWith(['account:kb:max'])

    fixture.adapter.setKBs.mockClear()
    applyState({ knowledgeBases: ['account:kb:max'] })
    view.rerender(<ChatWorkspace />)
    await act(async () => {})
    expect(fixture.composerProps!.selectedAgent).toBe('max')
    // The stale-KB prune must not drop the agent it just selected.
    expect(fixture.adapter.setKBs).not.toHaveBeenCalled()
  })

  it('keeps a restored selection when the library spells the base differently', async () => {
    fixture.listKnowledgeBases.mockResolvedValue([
      { id: 'user:kb:Math', name: 'Math' },
    ])
    const view = renderWorkspace()
    await waitFor(() => expect(fixture.listKnowledgeBases).toHaveBeenCalled())
    await act(async () => {})
    fixture.adapter.setKBs.mockClear()
    applyState({ knowledgeBases: ['user:kb:Math'] })
    view.rerender(<ChatWorkspace />)
    await act(async () => {})
    expect(fixture.adapter.setKBs).not.toHaveBeenCalled()
  })

  it('treats a restored agent saved under another KB spelling as an agent', async () => {
    fixture.listKnowledgeBases.mockResolvedValue([
      { id: 'account:kb:max', name: 'max', metadata: { type: 'subagent', agent_kind: 'opencode' } },
    ])
    const view = renderWorkspace()
    await waitFor(() => expect(fixture.composerProps!.connectedAgents).toEqual([
      { name: 'max', kind: 'opencode' },
    ]))
    fixture.adapter.setKBs.mockClear()
    applyState({ knowledgeBases: ['user:kb:max'] })
    view.rerender(<ChatWorkspace />)
    await act(async () => {})
    expect(fixture.composerProps!.selectedAgent).toBe('max')
    expect(fixture.composerProps!.selectedKnowledgeBases).toEqual([])
    expect(fixture.adapter.setKBs).not.toHaveBeenCalled()
  })

  it('does not send an unresolved untouched draft', async () => {
    applyState({ knowledgeBasesInitialized: false })
    fixture.listKnowledgeBases.mockImplementation(() => new Promise(() => {}))
    renderWorkspace()
    fireEvent.click(screen.getByText('Send'))
    await waitFor(() => expect(fixture.listKnowledgeBases).toHaveBeenCalled())
    expect(fixture.adapter.sendMessage).not.toHaveBeenCalled()
  })

  it('resumes a saved conversation whose capability is no longer registered as chat', async () => {
    fixture.routeSessionId = 'old-chat'
    applyState({ sessionId: 'old-chat', activeCapability: 'removed-capability', isStreaming: true })
    const view = renderWorkspace()
    expect(fixture.adapter.setCapability).not.toHaveBeenCalled()

    applyState({ isStreaming: false })
    view.rerender(<ChatWorkspace />)
    await waitFor(() => expect(fixture.adapter.setCapability).toHaveBeenCalledWith(null))
  })

  it('renders the empty draft home and bootstraps a new session', async () => {
    const view = renderWorkspace()

    // The draft session is created once on mount (no session id in the URL).
    await waitFor(() => expect(fixture.adapter.newSession).toHaveBeenCalledTimes(1))
    expect(fixture.adapter.newSession).toHaveBeenCalledWith({
      workspaceId: null,
    })

    // Empty home: greeting heading, starter suggestions, idle composer.
    const heading = screen.getByRole('heading', { level: 1 })
    expect(heading.textContent).toMatch(
      /What would you like to learn|Good morning|Good afternoon|Good evening|It's late|Morning —|Afternoon —|Evening —|Burning the midnight/
    )
    expect(screen.getByTestId('starter-suggestions')).toBeInTheDocument()
    expect(screen.getByTestId('composer')).toHaveAttribute('data-streaming', 'false')
    expect(screen.queryByTestId('message-list')).toBeNull()

    // Header affordances exist; the conversation's own menu (save, export,
    // organize) waits for there to be a conversation.
    expect(screen.getByRole('button', { name: 'Conversation actions' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Activity' })).toBeEnabled()

    // The active session is published to the app shell for the sidebar.
    expect(fixture.setActiveSessionId).toHaveBeenCalledWith(null)

    // A first send goes through the adapter's sendMessage.
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    })
    expect(fixture.adapter.sendMessage).toHaveBeenCalledWith(
      'Explain photosynthesis',
      [],
      expect.objectContaining({ _resource_reuse: expect.any(Object) }),
      [],
      [],
      expect.anything(),
      [],
      undefined,
      []
    )
    view.unmount()
  })

  it('sends a staged practice question once in solve mode when the fresh draft is ready', async () => {
    const prompt = 'Explain which word has a different pronunciation.'
    const handoffId = stagePracticeSolve({ prompt, workspaceId: '' })
    expect(handoffId).toBeTruthy()
    const storageKey = `deeptutor:practice-solve:${handoffId}`
    expect(JSON.parse(window.localStorage.getItem(storageKey)!).workspaceId).toBeNull()
    // Accept an existing ticket created from dt_workspace= before normalization.
    window.localStorage.setItem(storageKey, JSON.stringify({ prompt, workspaceId: '' }))

    const originalUrl = window.location.href
    window.history.replaceState(null, '', `/chat?${PRACTICE_SOLVE_PARAM}=${handoffId}&dt_workspace=`)

    fixture.extraCapabilities = [{
      value: 'deep_solve',
      label: 'Deep Solve',
      allowedTools: [],
      defaultTools: [],
    }]
    applyState({ sessionKey: 'stale-draft', knowledgeBasesInitialized: false })
    const view = renderWorkspace()

    try {
      await waitFor(() => expect(fixture.adapter.newSession).toHaveBeenCalledTimes(1))
      expect(fixture.adapter.sendMessage).not.toHaveBeenCalled()

      applyState({ sessionKey: 'draft:general', knowledgeBasesInitialized: true })
      view.rerender(<ChatWorkspace />)
      await waitFor(() => expect(fixture.adapter.sendMessage).toHaveBeenCalledWith(
        prompt, undefined, undefined, undefined, undefined, { capability: 'deep_solve' },
      ))
      expect(fixture.adapter.setCapability).toHaveBeenCalledWith('deep_solve')

      view.rerender(<ChatWorkspace />)
      expect(fixture.adapter.sendMessage).toHaveBeenCalledTimes(1)
    } finally {
      view.unmount()
      window.history.replaceState(null, '', originalUrl)
    }
  })

  // The conversation empties before the route leaves the old session. The home
  // layout has to follow the conversation, or the composer paints at the
  // bottom of the page first and jumps once the route catches up.
  it('lays out the empty home at once while the route still names the old session', async () => {
    fixture.routeSessionId = 'old-session'
    applyState({ sessionId: 'old-session', sessionKey: 'old-session', messages: [
      { id: 1, role: 'user', content: 'hi' },
    ] })
    const view = renderWorkspace()
    await act(async () => {})
    expect(fixture.composerProps?.conversationShell).toBe(true)
    expect(screen.queryByTestId('starter-suggestions')).toBeNull()

    applyState({ sessionId: null, sessionKey: 'draft:new', messages: [] })
    view.rerender(<ChatWorkspace />)

    expect(fixture.composerProps?.conversationShell).toBe(false)
    const ways = screen.getByTestId('starter-suggestions').parentElement
    // Basis 0: what arrives inside never changes the composer's position.
    expect(ways).toHaveStyle({ flexGrow: '2.2', flexShrink: '0', flexBasis: '0px' })
    expect(screen.getByTestId('composer').nextElementSibling).toBe(ways)
    await act(async () => {})
  })

  it('quotes only the chosen answer on the next send without starting a retry', async () => {
    const first = '面积为 $2\\pi + 4/3$。'
    applyState({
      sessionKey: 's-1',
      sessionId: 's-1',
      messages: [
        { id: 1, role: 'assistant', content: first },
        { id: 2, role: 'assistant', content: 'A later answer' },
      ],
    })
    renderWorkspace()
    await screen.findByTestId('message-list')
    const composer = within(screen.getByTestId('composer'))
    const [earlier, later] = screen.getAllByRole('button', { name: 'Reply to this answer' })
    act(() => {
      fixture.listProps!.onRetryTurn!({ role: 'user', content: 'Previous question', parentMessageId: 1 })
    })
    expect(composer.getByText('Retrying this turn')).toBeVisible()
    fireEvent.click(later)
    expect(composer.queryByText('Retrying this turn')).toBeNull()
    expect(composer.getByText('A later answer')).toBeVisible()
    fireEvent.click(earlier)
    fireEvent.click(earlier)
    expect(composer.queryByText('A later answer')).toBeNull()
    expect(composer.getByText(first)).toBeVisible()
    expect(fixture.focusComposer).toHaveBeenCalled()
    expect(fixture.adapter.sendMessage).not.toHaveBeenCalled()

    await act(async () => {
      fireEvent.click(composer.getByRole('button', { name: 'Send' }))
    })
    expect(fixture.adapter.sendMessage).toHaveBeenCalledOnce()
    const [text, attachments, , , , options] = fixture.adapter.sendMessage.mock.calls[0]
    expect(text).toBe('Explain photosynthesis')
    expect(attachments).toEqual([expect.objectContaining({ type: 'quote' })])
    expect(quoteText(attachments[0])).toBe(first)
    expect(options).not.toHaveProperty('parentMessageId')
    expect(composer.queryByText(first)).toBeNull()
  })

  it('keeps the quote after a refused send and queues it as a separate follow-up', async () => {
    const answer: MessageItem = { id: 'earlier', role: 'assistant', content: 'First answer' }
    applyState({ sessionKey: 's-1', sessionId: 's-1', messages: [answer] })
    const view = renderWorkspace()
    await screen.findByTestId('message-list')
    const composer = within(screen.getByTestId('composer'))
    const send = composer.getByRole('button', { name: 'Send' })
    fireEvent.click(screen.getByRole('button', { name: 'Reply to this answer' }))
    fixture.adapter.sendMessage.mockResolvedValueOnce(false)
    await act(async () => { fireEvent.click(send) })
    expect(fixture.adapter.sendMessage).toHaveBeenCalledOnce()
    expect(composer.getByText(answer.content)).toBeVisible()

    applyState({ isStreaming: true, messages: [answer, { role: 'assistant', content: 'Writing…' }] })
    view.rerender(<ChatWorkspace />)
    await act(async () => { fireEvent.click(send) })
    expect(fixture.adapter.queueMessage).toHaveBeenCalledOnce()
    const [, queued, canSteer, sessionKey] = fixture.adapter.queueMessage.mock.calls[0]
    expect(quoteText(queued[1][0])).toBe(answer.content)
    expect(canSteer).toBe(false)
    expect(sessionKey).toBe('s-1')
    expect(composer.queryByText(answer.content)).toBeNull()
  })

  it('allows cancelling a long reply and never carries it to another session', async () => {
    applyState({
      sessionKey: 's-1',
      sessionId: 's-1',
      messages: [{ id: 1, role: 'assistant', content: 'a'.repeat(MAX_QUOTE_LENGTH + 1) }],
    })
    const view = renderWorkspace()
    await screen.findByTestId('message-list')
    const reply = screen.getByRole('button', { name: 'Reply to this answer' })
    fireEvent.click(reply)
    expect(notify).toHaveBeenCalledWith(
      `Only the first ${MAX_QUOTE_LENGTH} characters of this answer are quoted.`
    )
    const remove = () => screen.queryByRole('button', { name: 'Remove quoted passage' })
    fireEvent.click(remove()!)
    expect(remove()).toBeNull()
    fireEvent.click(reply)
    expect(remove()).toBeVisible()
    applyState({ sessionKey: 's-2', sessionId: 's-2' })
    view.rerender(<ChatWorkspace />)
    expect(remove()).toBeNull()
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    })
    expect(fixture.adapter.sendMessage).toHaveBeenCalledOnce()
    expect(fixture.adapter.sendMessage.mock.calls[0][1]).toEqual([])
  })

  it('returns focus to the transcript on jump and still follows a new pending card', async () => {
    const messages: MessageItem[] = [
      { id: 1, role: 'user', content: 'Explain photosynthesis' },
      { id: 2, role: 'assistant', content: 'Plants convert light into energy' },
    ]
    applyState({ messages })
    const view = renderWorkspace()
    const list = await screen.findByTestId('message-list')
    const transcript = list.closest<HTMLDivElement>('[data-chat-scroll-root]')!
    let height = 1000
    let top = 800
    Object.defineProperties(transcript, {
      clientHeight: { get: () => 200 },
      scrollHeight: { get: () => height },
      scrollTop: {
        get: () => top,
        set: (value: number) => { top = Math.min(value, height - 200) },
      },
    })
    applyState({ isStreaming: true })
    view.rerender(<ChatWorkspace />)
    const jump = () => screen.queryByRole('button', { name: 'Jump to latest' })
    top = 796
    fireEvent.scroll(transcript)
    expect(jump()).toBeVisible()
    fireEvent.click(jump()!)
    expect(jump()).not.toBeInTheDocument()
    expect(transcript).toHaveFocus()
    expect(top).toBe(800)

    top = 400
    fireEvent.scroll(transcript)
    expect(jump()).toBeVisible()
    height = 1200
    const card = streamEvent('tool_result', '', {
      metadata: { tool_metadata: { ask_user: { questions: [
        { id: 'scope', prompt: 'Which part should we explore?' },
      ] } } },
    })
    applyState({ messages: [messages[0], { ...messages[1], events: [card] }] })
    view.rerender(<ChatWorkspace />)
    await waitFor(() => expect(top).toBe(1000))
    expect(jump()).not.toBeInTheDocument()
  })

  it('walks the streaming turn: sent → streaming → done', async () => {
    const view = renderWorkspace()
    await waitFor(() => expect(fixture.adapter.newSession).toHaveBeenCalled())

    // The adapter applies the optimistic user row once the turn starts.
    applyState({
      sessionId: 's-1',
      isStreaming: true,
      messages: [
        { id: 1, role: 'user', content: 'Explain photosynthesis' },
        { id: 2, role: 'assistant', content: '', events: [] },
      ],
    })
    view.rerender(<ChatWorkspace />)
    await screen.findByTestId('message-list')

    expect(screen.getByTestId('message-list')).toHaveAttribute('data-streaming', 'true')
    expect(
      within(screen.getByTestId('message-list')).getByText('Explain photosynthesis')
    ).toBeInTheDocument()
    expect(screen.getByTestId('composer')).toHaveAttribute('data-streaming', 'true')

    // Stream deltas land on the assistant row's event log.
    applyState({
      messages: [
        { id: 1, role: 'user', content: 'Explain photosynthesis' },
        {
          id: 2,
          role: 'assistant',
          content: 'Plants convert',
          events: [streamEvent('content', 'Plants convert')],
        },
      ],
    })
    view.rerender(<ChatWorkspace />)
    expect(
      within(screen.getByTestId('message-list')).getByText('Plants convert')
    ).toBeInTheDocument()
    expect(fixture.listProps?.messages[1].events).toHaveLength(1)

    // The turn settles: streaming flags drop on both surfaces.
    applyState({
      isStreaming: false,
      messages: [
        { id: 1, role: 'user', content: 'Explain photosynthesis' },
        {
          id: 2,
          role: 'assistant',
          content: 'Plants convert sunlight into sugar.',
          events: [
            streamEvent('content', 'Plants convert'),
            streamEvent('done', '', { metadata: { status: 'completed' } }),
          ],
        },
      ],
    })
    view.rerender(<ChatWorkspace />)
    expect(screen.getByTestId('message-list')).toHaveAttribute('data-streaming', 'false')
    expect(screen.getByTestId('composer')).toHaveAttribute('data-streaming', 'false')
    // No error banner while the turn is healthy.
    expect(screen.queryByRole('alert')).toBeNull()
    view.unmount()
  })

  it('shows the submission-failure banner and resends from it', async () => {
    const view = renderWorkspace()
    await waitFor(() => expect(fixture.adapter.newSession).toHaveBeenCalled())

    applyState({
      sessionId: 's-1',
      submissionFailed: true,
      lastTurnFailed: true,
      messages: [
        { id: 1, role: 'user', content: 'Explain photosynthesis' },
        {
          id: 2,
          role: 'user',
          content: 'Hello offline',
          failedSubmission: true,
        },
      ],
    })
    view.rerender(<ChatWorkspace />)
    await screen.findByTestId('message-list')

    const banner = screen.getByRole('alert')
    expect(banner).toHaveAttribute('data-submission-error', 'true')
    expect(banner).toHaveTextContent(
      "Couldn't reach the server. Please check your connection and retry."
    )
    // The unsent row renders as part of the transcript, marked by its flag.
    expect(fixture.listProps?.messages.at(-1)?.failedSubmission).toBe(true)

    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Resend' }))
    })
    expect(fixture.adapter.resendLastMessage).toHaveBeenCalledTimes(1)

    applyState({ submissionUnconfirmed: true })
    view.rerender(<ChatWorkspace />)
    expect(screen.getByRole('alert')).toHaveTextContent(
      /isn't known whether the server received.*may still be working.*may repeat the message or be billed again/
    )
    // Nothing this page knows rules out a repeat on every server.
    expect(screen.getByRole('alert')).not.toHaveTextContent(/twice|won't|connection dropped/)
    expect(screen.getByRole('alert')).not.toHaveTextContent("Couldn't reach the server")
    expect(screen.getByRole('button', { name: 'Resend' })).toBeEnabled()

    applyState({ submissionUnconfirmed: false, submissionNoLlmAccess: true })
    view.rerender(<ChatWorkspace />)
    expect(screen.getByRole('alert')).toHaveTextContent('Please contact your administrator')
    expect(screen.getByRole('button', { name: 'Resend' })).toBeEnabled()

    // The degraded variant (recovered text, lost context) explains itself
    // and offers no resend that would drop the missing context.
    applyState({ submissionNoLlmAccess: false, submissionNeedsReview: true })
    view.rerender(<ChatWorkspace />)
    expect(screen.getByRole('alert')).toHaveTextContent(
      'Message text was saved, but its attachments or settings could not be restored. Copy it and send again.'
    )
    expect(screen.queryByRole('button', { name: 'Resend' })).toBeNull()
    view.unmount()
  })

  it("never offers another draft's Resend under a session that has not loaded", async () => {
    // After a reload the adapter still selects a draft, with its unsent rows
    // restored, until the session in the URL arrives.
    fixture.routeSessionId = 's-1'
    applyState({
      sessionId: null,
      submissionFailed: true,
      lastTurnFailed: true,
      messages: [{ id: -1, role: 'user', content: 'Hello offline', failedSubmission: true }],
    })
    let settle!: (rows: never[]) => void
    fixture.adapter.loadSession.mockImplementation(
      () => new Promise(resolve => { settle = resolve })
    )
    const view = renderWorkspace()
    await waitFor(() => expect(fixture.adapter.loadSession).toHaveBeenCalled())
    expect(screen.queryByRole('alert')).toBeNull()
    expect(screen.queryByRole('button', { name: 'Resend' })).toBeNull()

    // Loaded, the banner is about the session on screen again.
    applyState({ sessionId: 's-1' })
    await act(async () => settle([]))
    expect(await screen.findByRole('button', { name: 'Resend' })).toBeEnabled()
    view.unmount()
  })

  it('surfaces a retryable failure when the URL session cannot be loaded', async () => {
    fixture.routeSessionId = 's-404'
    fixture.adapter.loadSession.mockRejectedValue(new Error('gone'))
    const view = renderWorkspace()

    // Loading overlay first, then the terminal, retryable failure state.
    expect(await screen.findByRole('button', { name: 'Retry' })).toBeInTheDocument()
    expect(fixture.adapter.loadSession).toHaveBeenCalledWith(
      's-404',
      expect.objectContaining({ revalidate: false })
    )

    fixture.adapter.loadSession.mockResolvedValue([])
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
    })
    await waitFor(() => expect(fixture.adapter.loadSession).toHaveBeenCalledTimes(2))
    view.unmount()
  })

  it('clears an open side chat when its thread is detached from a message', async () => {
    const view = renderWorkspace()
    await waitFor(() => expect(fixture.adapter.newSession).toHaveBeenCalled())

    applyState({
      sessionId: 's-1',
      messages: [{ id: 1, role: 'user', content: 'Explain photosynthesis' }],
    })
    view.rerender(<ChatWorkspace />)
    await screen.findByTestId('message-list')
    await waitFor(() => expect(fixture.listProps?.onDetachThread).toBeTypeOf('function'))

    const thread = {
      id: 'thread-1',
      session_id: 'thread-1',
      title: 'Why fork returns twice',
      created_at: 1,
      updated_at: 1,
      message_count: 2,
      last_message: '',
      preferences: { tutor_source_message_id: 7 },
    } satisfies SessionSummary

    await act(async () => {
      await fixture.listProps!.onDetachThread!(thread)
    })

    expect(updateSessionOrganization).toHaveBeenCalledWith(
      'thread-1',
      { tutor_source_message_id: null },
      undefined
    )
    // The tab must forget the anchor too, or its next send would file the
    // thread back under the message the learner just detached.
    expect(fixture.viewer.clearSideChatSource).toHaveBeenCalledWith('thread-1', 7)
    view.unmount()
  })

  it('clears deleted-source tabs after deleting a turn', async () => {
    const view = renderWorkspace()
    await waitFor(() => expect(fixture.adapter.newSession).toHaveBeenCalled())

    fixture.adapter.deleteTurn.mockResolvedValue({
      detachedThreadIds: ['thread-1'],
      deletedMessageIds: [1],
    })
    applyState({
      sessionId: 's-1',
      messages: [{ id: 1, role: 'user', content: 'Explain photosynthesis' }],
    })
    view.rerender(<ChatWorkspace />)
    await screen.findByTestId('message-list')
    await waitFor(() => expect(fixture.listProps?.onDeleteTurn).toBeTypeOf('function'))

    await act(async () => {
      await fixture.listProps!.onDeleteTurn!(1)
    })

    expect(fixture.adapter.deleteTurn).toHaveBeenCalledWith(1)
    // The open tab only forgets the deleted message's anchor; a newer pending
    // selection is preserved by the id comparison inside the panel.
    expect(fixture.viewer.clearSideChatSource).toHaveBeenCalledWith('thread-1', 1)
    view.unmount()
  })
})

describe('ChatWorkspace quiz settings sheet', () => {
  const quizCapability = {
    value: 'deep_question',
    label: 'Quiz',
    description: '',
    allowedTools: [],
    defaultTools: [],
  }
  const storedQuizTurn: MessageItem[] = [
    {
      id: 1,
      role: 'user',
      content: 'Practice exam',
      capability: 'deep_question',
    } as MessageItem,
    {
      id: 2,
      role: 'assistant',
      content: 'Quiz ready',
      capability: 'deep_question',
      events: [],
    } as MessageItem,
  ]

  beforeEach(() => {
    vi.clearAllMocks()
    window.localStorage.clear()
    fixture.listKnowledgeBases.mockResolvedValue([])
    fixture.composerProps = null
    fixture.listProps = null
    fixture.extraCapabilities = [quizCapability]
    fixture.adapter.state = emptyChatState()
  })

  /** Mount on /chat/<id> and deliver the stored quiz session the way
   *  LOAD_SESSION does: the capability arrives with the hydrated session. */
  function openStoredQuizSession(sessionId: string) {
    fixture.routeSessionId = sessionId
    const view = renderWorkspace()
    act(() => {
      applyState({
        sessionKey: sessionId,
        sessionId,
        activeCapability: 'deep_question',
        messages: storedQuizTurn,
      })
      view.rerender(<ChatWorkspace />)
    })
    return view
  }

  function viewerProps() {
    return fixture.viewerRender.mock.lastCall?.[0]
  }

  function configuredQuizMode(): string | undefined {
    const card = viewerProps()?.configSection as
      | { props: { children: { props: { value: { mode: string } } } } }
      | null
      | undefined
    return card?.props.children.props.value.mode
  }

  it('does not open the settings sheet when a stored quiz session loads', async () => {
    const view = openStoredQuizSession('quiz-1')
    await screen.findByTestId('message-list')
    await waitFor(() => expect(fixture.listProps?.messages).toHaveLength(2))
    expect(fixture.viewer.focusActivityHome).not.toHaveBeenCalled()
    expect(viewerProps()?.open).toBe(false)
    expect(window.localStorage.getItem('dt:chat:viewer-panel')).not.toBe('1')
    view.unmount()
  })

  it('keeps the restored quiz settings of a reloaded session', async () => {
    window.localStorage.setItem(
      'dt:chat:capability-config:quiz-2',
      JSON.stringify({
        quizConfig: {
          mode: 'mimic',
          topic: '',
          num_questions: 3,
          difficulty: 'auto',
          question_types: [],
          per_type_counts: {},
          paper_path: 'parsed-exam',
          max_questions: 12,
        },
        capabilityConfigConfirmed: true,
      })
    )
    const view = openStoredQuizSession('quiz-2')
    await waitFor(() => expect(configuredQuizMode()).toBe('mimic'))
    expect(fixture.viewer.focusActivityHome).not.toHaveBeenCalled()
    expect(viewerProps()?.open).toBe(false)
    expect(
      JSON.parse(window.localStorage.getItem('dt:chat:capability-config:quiz-2') || '{}')
        .quizConfig.mode
    ).toBe('mimic')
    view.unmount()
  })

  it('opens the settings sheet when the learner picks Quiz in the composer', async () => {
    const view = renderWorkspace()
    const onSelectCapability = fixture.composerProps?.onSelectCapability as (value: string) => void
    act(() => {
      onSelectCapability('deep_question')
      applyState({ activeCapability: 'deep_question' })
      view.rerender(<ChatWorkspace />)
    })
    expect(fixture.adapter.setCapability).toHaveBeenCalledWith('deep_question')
    expect(fixture.viewer.focusActivityHome).toHaveBeenCalledTimes(1)
    expect(viewerProps()?.open).toBe(true)
    view.unmount()
  })

  it('does not reopen the sheet when Quiz is picked again while already selected', async () => {
    fixture.routeSessionId = null
    applyState({ activeCapability: 'deep_question' })
    const view = renderWorkspace()
    fixture.viewer.focusActivityHome.mockClear()
    const onSelectCapability = fixture.composerProps?.onSelectCapability as (value: string) => void
    act(() => {
      onSelectCapability('deep_question')
      view.rerender(<ChatWorkspace />)
    })
    expect(fixture.viewer.focusActivityHome).not.toHaveBeenCalled()
    view.unmount()
  })

  describe('mimic paper source', () => {
    type QuizForm = {
      value: { mode: string; paper_path: string; max_questions: number }
      onChange: (next: unknown) => void
      onUploadPdf: (file: File | null) => void
      paperAttached?: boolean
      attachedPdfName?: string | null
    }
    type QuizCard = { confirmed: boolean; canConfirm: boolean; onConfirm: () => void }

    const card = () =>
      (viewerProps()?.configSection as { props: QuizCard & { children: { props: QuizForm } } }).props
    const form = () => card().children.props
    const canSend = () => fixture.composerProps!.capabilityConfigConfirmed
    const edit = (patch: Record<string, unknown>) =>
      act(() => form().onChange({ ...form().value, ...patch }))
    const upload = (file: File | null) => act(() => form().onUploadPdf(file))
    const confirm = () => act(() => card().onConfirm())
    const pdf = (name: string, content = 'paper') =>
      new File([content], name, { type: 'application/pdf' })
    const attach = async (file: File) => {
      const before = (fixture.composerProps!.attachments as unknown[]).length
      act(() => {
        void (fixture.composerProps!.onAddFiles as (files: File[]) => void)([file])
      })
      await waitFor(() => expect(fixture.composerProps!.attachments).toHaveLength(before + 1))
    }
    const detach = (index: number) =>
      act(() => (fixture.composerProps!.onRemoveAttachment as (index: number) => void)(index))
    const docx = (content: string) => new File([content], 'exam.docx')
    const stored = (sessionId: string) =>
      JSON.parse(window.localStorage.getItem(`dt:chat:capability-config:${sessionId}`) || '{}')
    const store = (sessionId: string, patch: Record<string, unknown>) =>
      window.localStorage.setItem(
        `dt:chat:capability-config:${sessionId}`,
        JSON.stringify({
          quizConfig: {
            mode: 'mimic',
            topic: '',
            num_questions: 3,
            difficulty: 'auto',
            question_types: [],
            per_type_counts: {},
            paper_path: '',
            max_questions: 10,
            ...patch,
          },
          capabilityConfigConfirmed: true,
        })
      )
    const send = async (content = 'More like these') => {
      let sent: unknown
      await act(async () => {
        sent = await (fixture.composerProps!.onSend as (text: string) => unknown)(content)
      })
      return sent
    }
    const lastSend = () => {
      const [, attachments, config] = fixture.adapter.sendMessage.mock.lastCall as [
        string,
        Array<{ filename: string; base64?: string; type: string }>,
        Record<string, unknown>,
      ]
      return { attachments, config }
    }

    async function openMimic(sessionId: string) {
      const view = openStoredQuizSession(sessionId)
      await waitFor(() => expect(fixture.composerProps?.inputDisabled).toBe(false))
      edit({ mode: 'mimic' })
      return view
    }

    it('cannot be confirmed or sent without a source', async () => {
      const view = await openMimic('mimic-empty')
      expect(form().paperAttached).toBe(false)
      expect(card().canConfirm).toBe(false)

      edit({ paper_path: '   ' })
      confirm()
      expect(card().confirmed).toBe(false)
      expect(canSend()).toBe(false)

      fixture.viewer.focusActivityHome.mockClear()
      expect(await send()).toBe(false)
      expect(fixture.adapter.sendMessage).not.toHaveBeenCalled()
      expect(fixture.viewer.focusActivityHome).toHaveBeenCalledTimes(1)
      view.unmount()
    })

    it('sends a parsed folder as the only source', async () => {
      const view = await openMimic('mimic-path')
      edit({ paper_path: ' 2211asm1 ', max_questions: 12 })
      expect(canSend()).toBe(false)
      confirm()
      expect(canSend()).toBe(true)

      await send()
      expect(lastSend().attachments).toEqual([])
      expect(lastSend().config).toMatchObject({
        mode: 'mimic',
        paper_path: '2211asm1',
        max_questions: 12,
      })
      view.unmount()
    })

    it('puts the uploaded paper ahead of a PDF attached to the message', async () => {
      const view = await openMimic('mimic-upload')
      await attach(pdf('notes.pdf', 'notes'))
      upload(pdf('exam.pdf', 'exam'))
      confirm()
      expect(canSend()).toBe(true)

      await send()
      expect(lastSend().attachments).toMatchObject([
        { type: 'pdf', filename: 'exam.pdf', base64: btoa('exam') },
        { filename: 'notes.pdf', base64: btoa('notes') },
      ])
      expect(lastSend().config).toMatchObject({ mode: 'mimic', paper_path: '' })
      view.unmount()
    })

    it('takes the confirmation back on every edit', async () => {
      const view = await openMimic('mimic-edit')
      upload(pdf('exam.pdf'))
      confirm()
      expect(canSend()).toBe(true)

      edit({ max_questions: 5 })
      expect(canSend()).toBe(false)
      confirm()
      upload(pdf('other.pdf'))
      expect(canSend()).toBe(false)
      confirm()
      expect(canSend()).toBe(true)

      upload(null)
      expect(canSend()).toBe(false)
      expect(card()).toMatchObject({ confirmed: false, canConfirm: false })
      view.unmount()
    })

    it('refuses a question limit the server would reject', async () => {
      const view = await openMimic('mimic-max')
      edit({ paper_path: '2211asm1', max_questions: 101 })
      confirm()
      expect(card().canConfirm).toBe(false)
      expect(canSend()).toBe(false)
      view.unmount()
    })

    it('accepts an attached document until it leaves the message', async () => {
      const view = await openMimic('mimic-attached')
      await attach(new File(['pixels'], 'page.png', { type: 'image/png' }))
      expect(form().paperAttached).toBe(false)
      await attach(new File(['exam'], 'exam.docx'))
      expect(form().paperAttached).toBe(true)
      confirm()
      expect(canSend()).toBe(true)

      act(() => (fixture.composerProps!.onRemoveAttachment as (index: number) => void)(1))
      expect(form().paperAttached).toBe(false)
      expect(card().confirmed).toBe(false)
      expect(canSend()).toBe(false)
      view.unmount()
    })

    it('tells the panel which attached PDF the server would use', async () => {
      const view = await openMimic('mimic-named')
      edit({ paper_path: '2211asm1' })
      // Null, not left out: the panel may then say the folder is used.
      expect(form().attachedPdfName).toBeNull()
      await attach(docx('exam'))
      expect(form()).toMatchObject({ paperAttached: true, attachedPdfName: null })

      // A PDF by its type alone counts, and the first one wins.
      await attach(pdf('scan'))
      expect(form().attachedPdfName).toBe('scan')
      await attach(pdf('notes.pdf'))
      expect(form().attachedPdfName).toBe('scan')
      // The panel's own PDF does not hide what is on the message.
      upload(pdf('exam.pdf'))
      expect(form().attachedPdfName).toBe('scan')

      detach(1)
      expect(form().attachedPdfName).toBe('notes.pdf')
      detach(1)
      expect(form()).toMatchObject({ paperAttached: true, attachedPdfName: null })
      view.unmount()
    })

    it('does not trust a restored confirmation whose uploaded paper is gone', async () => {
      store('mimic-reload', {})
      const view = openStoredQuizSession('mimic-reload')
      await waitFor(() => expect(configuredQuizMode()).toBe('mimic'))
      expect(card()).toMatchObject({ confirmed: false, canConfirm: false })
      expect(canSend()).toBe(false)
      view.unmount()
    })

    it('keeps the paper and the confirmation when the send is refused', async () => {
      const view = await openMimic('mimic-refused')
      upload(pdf('exam.pdf'))
      confirm()
      fixture.adapter.sendMessage.mockResolvedValueOnce(false)
      expect(await send()).toBe(false)
      expect(canSend()).toBe(true)

      expect(await send()).toBe(true)
      expect(lastSend().attachments).toMatchObject([{ filename: 'exam.pdf' }])
      view.unmount()
    })

    it('asks again when the attached paper is replaced, even by the same name', async () => {
      const view = await openMimic('mimic-replace')
      await attach(docx('first'))
      confirm()
      expect(canSend()).toBe(true)

      detach(0)
      await attach(docx('other'))
      expect(card()).toMatchObject({ confirmed: false, canConfirm: true })
      expect(canSend()).toBe(false)
      expect(await send()).toBe(false)
      expect(fixture.adapter.sendMessage).not.toHaveBeenCalled()

      confirm()
      expect(canSend()).toBe(true)
      view.unmount()
    })

    it('follows the source the server would read, not every attachment', async () => {
      const view = await openMimic('mimic-priority')
      edit({ paper_path: '2211asm1' })
      confirm()
      // The folder outranks a document, and an image is no paper at all.
      await attach(docx('context'))
      await attach(new File(['pixels'], 'page.png', { type: 'image/png' }))
      expect(canSend()).toBe(true)

      // A PDF outranks the folder.
      await attach(pdf('exam.pdf'))
      expect(canSend()).toBe(false)
      confirm()
      await attach(pdf('appendix.pdf'))
      expect(canSend()).toBe(true)

      // Without the first, the second PDF is the paper.
      detach(2)
      expect(canSend()).toBe(false)
      view.unmount()
    })

    it('asks again when the first paper takes its place back', async () => {
      const view = await openMimic('mimic-back')
      edit({ paper_path: '2211asm1' })
      confirm()
      await attach(pdf('exam.pdf'))
      expect(canSend()).toBe(false)
      detach(0)
      expect(card()).toMatchObject({ confirmed: false, canConfirm: true })
      expect(canSend()).toBe(false)
      view.unmount()
    })

    it('ignores message attachments while the form holds its own PDF', async () => {
      const view = await openMimic('mimic-form-pdf')
      upload(pdf('exam.pdf'))
      confirm()
      await attach(pdf('notes.pdf'))
      detach(0)
      expect(canSend()).toBe(true)
      view.unmount()
    })

    it('takes a PDF known only by its MIME type, but no other nameless document', async () => {
      const view = await openMimic('mimic-mime')
      await attach(
        new File(['exam'], 'exam', {
          type: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
        })
      )
      expect(form().paperAttached).toBe(false)
      expect(card().canConfirm).toBe(false)

      await attach(pdf('midterm'))
      expect(form().paperAttached).toBe(true)
      confirm()
      expect(canSend()).toBe(true)
      await send()
      expect(lastSend().attachments[1]).toMatchObject({
        filename: 'midterm',
        mime_type: 'application/pdf',
      })
      view.unmount()
    })

    it('asks again when a file finishes loading after Confirm', async () => {
      const view = await openMimic('mimic-late-file')
      edit({ paper_path: '2211asm1' })
      let added: Promise<void> | undefined
      act(() => {
        added = (fixture.composerProps!.onAddFiles as (files: File[]) => Promise<void>)([
          pdf('exam.pdf'),
        ])
      })
      confirm()
      await act(async () => added)
      expect(fixture.composerProps!.attachments).toHaveLength(1)
      expect(canSend()).toBe(false)
      view.unmount()
    })

    it('keeps the confirmation through message updates', async () => {
      const view = await openMimic('mimic-stream')
      await attach(docx('exam'))
      confirm()
      for (const patch of [
        { isStreaming: true, currentStage: 'responding' },
        { messages: [...storedQuizTurn, { id: 3, role: 'user', content: 'Next' } as MessageItem] },
        { isStreaming: false, currentStage: '' },
      ]) {
        act(() => {
          applyState(patch)
          view.rerender(<ChatWorkspace />)
        })
        expect(canSend()).toBe(true)
        expect(card().confirmed).toBe(true)
      }
      view.unmount()
    })

    it('spends the confirmation with the message that carried the paper', async () => {
      const view = await openMimic('mimic-sent')
      await attach(docx('exam'))
      confirm()
      let accept: (value: boolean) => void = () => {}
      fixture.adapter.sendMessage.mockReturnValueOnce(
        new Promise<boolean>((resolve) => {
          accept = resolve
        })
      )
      let sent: unknown
      act(() => {
        sent = (fixture.composerProps!.onSend as (text: string) => unknown)('Go')
      })
      await waitFor(() => expect(fixture.adapter.sendMessage).toHaveBeenCalledTimes(1))
      expect(canSend()).toBe(true)

      await act(async () => {
        accept(true)
        await sent
      })
      expect(canSend()).toBe(false)
      await attach(docx('exam'))
      expect(canSend()).toBe(false)
      view.unmount()
    })

    it('keeps a confirmed folder for the next message and the next visit', async () => {
      const view = await openMimic('mimic-folder')
      edit({ paper_path: '2211asm1' })
      confirm()
      await send()
      expect(canSend()).toBe(true)
      expect(stored('mimic-folder').capabilityConfigConfirmed).toBe(true)
      view.unmount()

      const again = openStoredQuizSession('mimic-folder')
      await waitFor(() => expect(canSend()).toBe(true))
      again.unmount()
    })

    it('does not store a file confirmation that a folder could inherit', async () => {
      const view = await openMimic('mimic-inherit')
      edit({ paper_path: '2211asm1' })
      await attach(pdf('exam.pdf'))
      confirm()
      expect(canSend()).toBe(true)
      expect(stored('mimic-inherit').capabilityConfigConfirmed).toBe(false)
      view.unmount()
    })

    it('does not carry the previous session into the one being opened', async () => {
      store('mimic-a', { paper_path: 'paper-of-a' })
      fixture.routeSessionId = 'mimic-b'
      applyState({
        sessionKey: 'mimic-a',
        sessionId: 'mimic-a',
        activeCapability: 'deep_question',
        messages: storedQuizTurn,
      })
      const view = renderWorkspace()
      act(() => {
        applyState({ sessionKey: 'mimic-b', sessionId: 'mimic-b' })
        view.rerender(<ChatWorkspace />)
      })
      await waitFor(() => expect(fixture.composerProps?.inputDisabled).toBe(false))
      expect(configuredQuizMode()).toBe('custom')
      expect(canSend()).toBe(false)
      expect(stored('mimic-a')).toMatchObject({
        quizConfig: { paper_path: 'paper-of-a' },
        capabilityConfigConfirmed: true,
      })
      view.unmount()
    })

    it('does not carry a confirmation, or a late one, into a new draft', async () => {
      fixture.routeSessionId = null
      applyState({ sessionKey: 'draft_1', activeCapability: 'deep_question' })
      const view = renderWorkspace()
      edit({ mode: 'mimic', paper_path: '2211asm1' })
      confirm()
      expect(canSend()).toBe(true)
      const oldConfirm = card().onConfirm

      act(() => {
        applyState({ sessionKey: 'draft_2' })
        view.rerender(<ChatWorkspace />)
      })
      expect(canSend()).toBe(false)
      act(() => oldConfirm())
      expect(canSend()).toBe(false)

      confirm()
      expect(canSend()).toBe(true)
      // The first send gives this same conversation its session id.
      act(() => {
        applyState({ sessionKey: 'mimic-bound', sessionId: 'mimic-bound' })
        view.rerender(<ChatWorkspace />)
      })
      expect(canSend()).toBe(true)
      view.unmount()
    })

    describe('in the real settings form', () => {
      beforeEach(() => {
        fixture.drawSettings = true
      })

      const settings = () => within(screen.getByTestId('settings'))
      const paper = () => settings().getByRole('status')
      const confirmButton = () => settings().getByRole('button', { name: /^Confirm(ed)?$/ })
      const limit = () => settings().getByRole('spinbutton', { name: /^Max/ })
      const pressConfirm = () => {
        fireEvent.click(confirmButton())
        expect(confirmButton()).toHaveTextContent('Confirmed')
        expect(canSend()).toBe(true)
      }
      const typeFolder = (name: string) =>
        fireEvent.change(settings().getByRole('textbox', { name: /^Parsed Dir/ }), { target: { value: name } })
      const choose = (file: File) =>
        fireEvent.change(settings().getByLabelText('Upload PDF'), { target: { files: [file] } })
      /** Not confirmed, could be, and nothing leaves until it is. */
      const mustConfirmAgain = async () => {
        expect(confirmButton()).toHaveTextContent('Confirm')
        expect(confirmButton()).not.toHaveTextContent('Confirmed')
        expect(confirmButton()).toBeEnabled()
        expect(canSend()).toBe(false)
        const before = fixture.adapter.sendMessage.mock.calls.length
        expect(await send()).toBe(false)
        expect(fixture.adapter.sendMessage).toHaveBeenCalledTimes(before)
      }

      it('names the paper in use, and asks again whenever it changes', async () => {
        const view = await openMimic('mimic-form')
        expect(paper()).toBeEmptyDOMElement()
        expect(confirmButton()).toBeDisabled()

        typeFolder('2211asm1')
        expect(paper()).toHaveTextContent('Using the parsed folder as the paper.')
        pressConfirm()

        await attach(pdf('notes.pdf'))
        expect(paper()).toHaveTextContent(
          'Using notes.pdf, attached to your message. The parsed folder is not used while a PDF is attached.'
        )
        await mustConfirmAgain()

        detach(0)
        expect(paper()).toHaveTextContent('Using the parsed folder as the paper.')
        await mustConfirmAgain()
        view.unmount()
      })

      it('asks again for a restored folder once a PDF came and went', async () => {
        store('mimic-form-restored', { paper_path: '2211asm1' })
        const view = openStoredQuizSession('mimic-form-restored')
        await waitFor(() => expect(confirmButton()).toHaveTextContent('Confirmed'))
        await waitFor(() => expect(fixture.composerProps?.inputDisabled).toBe(false))
        await attach(pdf('notes.pdf'))
        detach(0)
        expect(paper()).toHaveTextContent('Using the parsed folder as the paper.')
        await mustConfirmAgain()
        view.unmount()
      })

      it('asks again when a PDF is replaced by another of the same name', async () => {
        const view = await openMimic('mimic-form-same-name')
        await attach(pdf('exam.pdf', 'first'))
        pressConfirm()
        detach(0)
        await attach(pdf('exam.pdf', 'second'))
        expect(paper()).toHaveTextContent('Using exam.pdf, attached to your message, as the paper.')
        await mustConfirmAgain()

        // The same in the form itself, whose PDF goes first.
        choose(pdf('exam.pdf', 'third'))
        pressConfirm()
        fireEvent.click(settings().getByRole('button', { name: 'Remove PDF' }))
        await mustConfirmAgain()
        choose(pdf('exam.pdf', 'fourth'))
        await mustConfirmAgain()
        pressConfirm()
        await send()
        expect(lastSend().attachments[0]).toMatchObject({
          filename: 'exam.pdf',
          base64: btoa('fourth'),
        })
        view.unmount()
      })

      it('cannot be confirmed without a paper or with a refused limit', async () => {
        const view = await openMimic('mimic-form-limit')
        choose(pdf('exam.pdf'))
        pressConfirm()
        fireEvent.click(settings().getByRole('button', { name: 'Remove PDF' }))
        expect(confirmButton()).toBeDisabled()
        expect(canSend()).toBe(false)

        typeFolder('2211asm1')
        fireEvent.change(limit(), { target: { value: '101' } })
        expect(confirmButton()).toBeDisabled()
        expect(canSend()).toBe(false)
        view.unmount()
      })

      const openDraft = (key: string) => {
        fixture.routeSessionId = null
        applyState({ sessionKey: key, activeCapability: 'deep_question' })
        const view = renderWorkspace()
        fireEvent.click(settings().getByRole('button', { name: 'Mimic Paper' }))
        return view
      }

      it('keeps what a new draft inherits in sight, to be confirmed again', async () => {
        const view = openDraft('draft_1')
        await attach(pdf('notes.pdf'))
        choose(pdf('exam.pdf', 'exam'))
        edit({ max_questions: 12 })
        pressConfirm()

        act(() => {
          applyState({ sessionKey: 'draft_2' })
          view.rerender(<ChatWorkspace />)
        })
        expect(paper()).toHaveTextContent(
          'Using exam.pdf, chosen here. The PDF attached to your message is not the paper.'
        )
        expect(settings().getByTitle('exam.pdf')).toBeInTheDocument()
        expect(limit()).toHaveValue('12')
        expect(fixture.composerProps!.attachments).toMatchObject([{ filename: 'notes.pdf' }])
        await mustConfirmAgain()

        pressConfirm()
        await send()
        expect(lastSend().attachments).toMatchObject([
          { filename: 'exam.pdf', base64: btoa('exam') },
          { filename: 'notes.pdf' },
        ])
        expect(lastSend().config).toMatchObject({ max_questions: 12 })
        view.unmount()
      })

      it('sends a paper still being read to the draft it was sent from', async () => {
        const view = openDraft('draft_1')
        await waitFor(() => expect(fixture.composerProps?.inputDisabled).toBe(false))
        choose(pdf('exam.pdf', 'exam'))
        pressConfirm()
        const read = FileReader.prototype.readAsDataURL
        let finish = () => {}
        const reading = vi
          .spyOn(FileReader.prototype, 'readAsDataURL')
          .mockImplementation(function (this: FileReader, file: Blob) {
            finish = () => read.call(this, file)
          })
        let sent: unknown
        act(() => {
          sent = (fixture.composerProps!.onSend as (text: string) => unknown)('Go')
        })
        expect(reading).toHaveBeenCalledTimes(1)
        act(() => {
          applyState({ sessionKey: 'draft_2' })
          view.rerender(<ChatWorkspace />)
        })
        reading.mockRestore()
        await act(async () => {
          finish()
          await sent
        })
        expect(fixture.adapter.sendMessage).toHaveBeenCalledTimes(1)
        expect(lastSend().attachments).toMatchObject([{ filename: 'exam.pdf' }])
        expect(fixture.adapter.sendMessage.mock.lastCall![5]).toMatchObject({
          targetKey: 'draft_1',
        })
        await mustConfirmAgain()
        view.unmount()
      })
    })
  })
})
