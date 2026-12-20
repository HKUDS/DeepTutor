import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import type { ReactNode } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { notify } from '@/lib/notifications'
import { MAX_QUOTE_LENGTH, quoteText } from '@/lib/quote-attachments'
import { updateRecoveryPrincipal } from '@/lib/recovery-principal'
import { initI18n } from '@/i18n/init'
import type { ChatState, MessageItem } from '@/features/chat/ChatStateAdapter'
import type { StreamEvent } from '@/features/chat/model/protocol'
import { deleteSession, updateSessionOrganization } from '@/lib/session-api'
import type { SessionSummary } from '@/lib/session-api'
import { AnswerCard } from '@/features/chat/inline-answers/AnswerCard'
import { readAnswerAttachment } from '@/features/chat/inline-answers/answer-attachment'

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
  autoAttachAnswers: false,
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
    newSession: vi.fn(() => 'draft:general'),
    loadSession: vi.fn(async (_id: string, _options?: { signal?: AbortSignal }) => []),
    showCachedSession: vi.fn(() => false),
    loadMessageTrace: vi.fn(async () => undefined),
    releaseMessageTrace: vi.fn(),
    renameSessionTitle: vi.fn(async () => undefined),
  },
  getChatConsult: vi.fn(),
  routeSessionId: null as string | null,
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

vi.mock('@/features/chat/inline-answers/useAutoAttachAnswers', () => ({
  useAutoAttachAnswers: () => fixture.autoAttachAnswers,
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
    useSearchParams: () => new URLSearchParams(''),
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
  return {
    default: forwardRef(function StubViewer(
      props: { open?: boolean; configSection?: unknown },
      ref
    ) {
      fixture.viewerRender(props)
      useImperativeHandle(ref, () => fixture.viewer as never, [])
      return null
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
          <div key={message.id ?? index} data-role={message.role}>
            {message.content}
            {message.role === 'assistant' && props.assistantActions?.(message)}
            {message.role === 'assistant' && message.content.includes('[[answer:q1]]') &&
              <AnswerCard messageId={message.id} questionId="q1" question="2 + 3?" />}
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
const { default: SessionPage } = await import('@/app/(workspace)/chat/[sessionId]/page')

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
    fixture.autoAttachAnswers = false
    fixture.routeSessionId = null
    fixture.getChatConsult.mockResolvedValue({
      settings: { knowledge_bases: [], consult_partner_id: null, subagent_consult_budget: null },
      agents: {}, partners: { 'tutor-a': 'Tutor' }, system_budget: 3,
    })
    fixture.listKnowledgeBases.mockResolvedValue([])
    fixture.composerProps = null
    fixture.listProps = null
    fixture.extraCapabilities = []
    fixture.adapter.state = emptyChatState()
    window.localStorage.clear()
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

  it('sends one answer per source, preserves it on refusal, and excludes confirmed answers from later sends', async () => {
    const questions: MessageItem[] = [
      { id: 7, role: 'assistant', content: '[[answer:q1]]' },
      { id: 'pb8', parentMessageId: 7, role: 'assistant', content: '[[answer:q1]]' },
    ]
    applyState({ sessionKey: 'A', sessionId: 'A', messages: questions })
    const view = renderWorkspace()
    await screen.findByTestId('message-list')
    const fields = screen.getAllByLabelText('Your answer')
    fireEvent.change(fields[0], { target: { value: ' 5 ' } })
    fireEvent.change(fields[1], { target: { value: '五' } })
    const send = () => (fixture.composerProps!.onSend as (text: string) => Promise<boolean>)('')
    await act(async () => { expect(await send()).toBe(false) })
    expect(fixture.adapter.sendMessage).not.toHaveBeenCalled()
    fireEvent.click(screen.getAllByRole('button', { name: 'Attach' })[0])
    fixture.autoAttachAnswers = true
    view.rerender(<ChatWorkspace />)
    fixture.adapter.sendMessage.mockResolvedValueOnce(false).mockRejectedValueOnce(new Error('offline'))
    await act(async () => { expect(await send()).toBe(false) })
    await act(async () => { expect(await send()).toBe(false) })
    expect(screen.getByLabelText('Your answer')).toHaveValue('五')
    fixture.adapter.sendMessage.mockResolvedValueOnce(true)
    await act(async () => {
      const first = send()
      expect(await send()).toBe(false)
      expect(await first).toBe(true)
    })
    expect(fixture.adapter.sendMessage).toHaveBeenCalledTimes(3)
    for (const [content, attachments] of fixture.adapter.sendMessage.mock.calls) {
      expect(content).toBe('')
      expect(attachments.map(readAnswerAttachment)).toEqual([
        { question_id: 'q1', question: '2 + 3?', answer: '5', source_message_id: 7 },
        { question_id: 'q1', question: '2 + 3?', answer: '五', source_message_id: 'pb8' },
      ])
      expect(attachments[0]).toMatchObject({ type: 'answer', filename: 'answer-q1.json', mime_type: 'application/json' })
      expect(attachments[0]).not.toHaveProperty('mode')
    }
    applyState({ messages: [...questions, {
      id: 9, parentMessageId: 'pb8', role: 'user', content: '',
      attachments: fixture.adapter.sendMessage.mock.calls[2][1],
    }] })
    view.rerender(<ChatWorkspace />)
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Send' })) })
    expect(fixture.adapter.sendMessage.mock.calls[3][1]).toEqual([])
  })

  it('leaves later answers out of a retry and sends them once with a quoted reply', async () => {
    fixture.autoAttachAnswers = true
    const content = 'A new question\n[[answer:q1]]'
    applyState({
      sessionKey: 'A', sessionId: 'A',
      messages: [{ id: 7, role: 'assistant', content }],
    })
    renderWorkspace()
    const input = await screen.findByLabelText('Your answer')
    fireEvent.change(input, { target: { value: '5' } })
    const send = screen.getByRole('button', { name: 'Send' })
    act(() => {
      fixture.listProps!.onRetryTurn!({ role: 'user', content: 'Earlier prompt', parentMessageId: null })
    })
    expect(fixture.composerProps!.answerDrafts).toMatchObject({ pending: [] })
    await act(async () => { fireEvent.click(send) })
    expect(fixture.adapter.sendMessage.mock.calls[0][1]).toEqual([])
    expect(input).toHaveValue('5')
    fireEvent.click(screen.getByRole('button', { name: 'Reply to this answer' }))
    await act(async () => { fireEvent.click(send) })
    const items = fixture.adapter.sendMessage.mock.calls[1][1]
    expect(items).toHaveLength(2)
    expect(quoteText(items[0])).toBe(content)
    expect(readAnswerAttachment(items[1])?.answer).toBe('5')
  })

  it('keeps oversized answers editable instead of losing a truncated submission', async () => {
    fixture.autoAttachAnswers = true
    applyState({
      sessionKey: 'A', sessionId: 'A',
      messages: [{ id: 7, role: 'assistant', content: '[[answer:q1]]' }],
    })
    renderWorkspace()
    await screen.findByTestId('message-list')
    const input = screen.getByLabelText('Your answer')
    const longAnswer = 'a'.repeat(20_001)
    fireEvent.change(input, { target: { value: longAnswer } })
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Send' })) })
    expect(fixture.adapter.sendMessage).not.toHaveBeenCalled()
    expect(input).toHaveValue(longAnswer)
    expect(input).toBeEnabled()
  })

  it('keeps cards out of a paused ask_user reply, then restores the pending preview', async () => {
    fixture.autoAttachAnswers = true
    const question: MessageItem = { id: 7, role: 'assistant', content: '[[answer:q1]]' }
    applyState({ sessionKey: 'A', sessionId: 'A', messages: [question] })
    const view = renderWorkspace()
    await screen.findByTestId('message-list')
    fireEvent.change(screen.getByLabelText('Your answer'), { target: { value: '5' } })
    const ask = streamEvent('tool_result', '', { metadata: {
      tool_call_id: 'call-1', tool_metadata: { ask_user: { questions: [{ id: 'scope', prompt: 'What scope?' }] } },
    } })
    applyState({ isStreaming: true, messages: [{ ...question, events: [ask] }] })
    view.rerender(<ChatWorkspace />)
    expect(fixture.composerProps!.answerDrafts).toBeUndefined()
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Send' })) })
    expect(fixture.adapter.submitUserReply).toHaveBeenCalledWith({ text: 'Explain photosynthesis' }, 'A')
    expect(fixture.adapter.sendMessage).not.toHaveBeenCalled()
    applyState({ isStreaming: false, messages: [question] })
    view.rerender(<ChatWorkspace />)
    expect(fixture.composerProps!.answerDrafts).toMatchObject({ pending: [{ answer: '5' }] })
  })

  it('queues filled cards as a separate turn instead of steering a running turn', async () => {
    fixture.autoAttachAnswers = true
    applyState({
      sessionKey: 'A', sessionId: 'A', isStreaming: true,
      messages: [{ id: 7, role: 'assistant', content: '[[answer:q1]]' }],
    })
    renderWorkspace()
    await screen.findByTestId('message-list')
    fireEvent.change(screen.getByLabelText('Your answer'), { target: { value: '5' } })
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Send' })) })
    expect(fixture.adapter.queueMessage).toHaveBeenCalledWith(
      'Explain photosynthesis', expect.any(Array), false, 'A',
    )
    expect(readAnswerAttachment(fixture.adapter.queueMessage.mock.calls[0][1][1][0])?.answer).toBe('5')
    expect(fixture.adapter.sendMessage).not.toHaveBeenCalled()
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

    applyState({ submissionNoLlmAccess: true })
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
})
