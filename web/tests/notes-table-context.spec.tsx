/** Dito beside a page: what a table is called there, and what stays its target. */
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import NoteCompanion from '@/features/notes/components/NoteCompanion'
import NoteWorkspace from '@/features/notes/components/NoteWorkspace'
import { tableText } from '@/features/notes/model/threads'
import { anchorThread, getNote, getSuggestions, listNotes, listThreads } from '@/lib/notes-api'
import type { NotePage } from '@/lib/notes-api'

const chat = vi.hoisted(() => ({ current: {} as Record<string, unknown> }))
const page = vi.hoisted(() => {
  const text = (value: string) => [{ type: 'text', text: value, styles: {} }]
  const block = (id: string, type: string, content?: unknown) => ({
    id, type, props: {}, content, children: [],
  })
  return {
    id: 'abcdef123456', title: 'Synthetic', content: '', parent_id: null, icon: '', cover: '',
    pinned: false, revision: 1, created_at: 1, updated_at: 1,
    blocks: [
      block('intro', 'paragraph', text('First line')),
      block('grid', 'table', {
        type: 'tableContent',
        rows: [{ cells: [text('Planet'), []] }, { cells: [text('Mars'), text('Red')] }],
      }),
      block('bare', 'table', { type: 'tableContent', rows: [{ cells: [[], []] }] }),
      block('blank', 'paragraph', []),
    ],
  }
})
vi.mock('next/navigation', () => ({
  usePathname: () => '/co-writer/abcdef123456',
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
}))
vi.mock('react-i18next', async importOriginal => {
  const t = (key: string) => key
  return {
    ...(await importOriginal<object>()),
    useTranslation: () => ({ t, i18n: { language: 'en' } }),
  }
})
vi.mock('@/hooks/useAuthStatus', () => ({
  useAuthStatus: () => ({ statusAvailable: true, loading: false, enabled: false }),
}))
vi.mock('@/features/chat/ChatStateAdapter', () => ({ useChatStateAdapter: () => chat.current }))
vi.mock('@/hooks/useResearchOutlineContinuation', () => ({
  useResearchOutlineContinuation: () => vi.fn(),
}))
vi.mock('@/components/chat/home/SessionViewerPanel', () => ({ default: () => null }))
vi.mock('@/components/chat/home/ChatViewerBridges', () => ({ ChatViewerBridges: () => null }))
vi.mock('@/features/chat/messages', () => ({
  RoughActionButton: () => null,
  ChatMessageList: () => <p>Transcript</p>,
}))
vi.mock('@/lib/llm-options', async importOriginal => ({
  ...(await importOriginal<object>()),
  listLLMOptions: async () => ({ options: [], active: null }),
}))
vi.mock('@/lib/notes-api', () => ({
  getNote: vi.fn(), listNotes: vi.fn(), saveNote: vi.fn(), getSuggestions: vi.fn(),
  noteRequest: vi.fn(), reviewSuggestion: vi.fn(), exportNoteFlashcards: vi.fn(),
  listThreads: vi.fn(), anchorThread: vi.fn(), deleteThread: vi.fn(), createNote: vi.fn(),
}))
// Only what the workspace hears from the editor: the block a click landed in.
vi.mock('@/features/notes/components/NoteEditor', async () => {
  const { useEffect } = await import('react')
  return {
    default: function MockEditor({ onReady, onAI, onFocusBlock }: {
      onReady: (value: unknown) => void
      onAI: (ask: { blockId: string }) => void
      onFocusBlock?: (blockId: string) => void
    }) {
      useEffect(() => {
        onReady({ setEditable: vi.fn(), replace: vi.fn(), cursorBlockId: () => 'intro' })
      }, []) // eslint-disable-line react-hooks/exhaustive-deps
      return (
        <div>
          <button onClick={() => onAI({ blockId: 'intro' })}>Ask</button>
          {page.blocks.map(({ id }) => (
            <button key={id} onClick={() => onFocusBlock?.(id)}>{`Click ${id}`}</button>
          ))}
        </div>
      )
    },
  }
})

function setChat(state: Record<string, unknown> = {}) {
  const names = [
    'submitUserReply', 'cancelStreamingTurn', 'setLLMSelection', 'deleteTurn', 'editMessage',
    'switchBranch', 'loadMessageTrace', 'releaseMessageTrace', 'discardFailedSubmission',
    'retryFailedSubmission', 'loadSession', 'showCachedSession', 'configureSession',
    'sendMessage', 'regenerateLastMessage', 'resendLastMessage', 'setKBs',
  ]
  chat.current = {
    ...Object.fromEntries(names.map(name => [name, vi.fn()])),
    newSession: vi.fn(() => 'draft'),
    sessionStatuses: {},
    state: {
      messages: [], isStreaming: false, lastTurnFailed: false, sessionId: null,
      sessionKey: 'draft', boundFromKey: null, selectedBranches: {}, language: 'en',
      llmSelection: null, ...state,
    },
  }
}
const workspace = () => <NoteWorkspace docId={page.id} companion={NoteCompanion} />
const anchor = () => document.querySelector('.dt-note-anchor')!
const click = (name: string) => act(async () => fireEvent.click(screen.getByText(name)))
async function openDito() {
  const view = render(workspace())
  fireEvent.click(await screen.findByText('Ask'))
  await waitFor(() => expect(anchor()).toHaveTextContent('First line'))
  return view
}
beforeEach(() => {
  setChat()
  vi.mocked(getNote).mockResolvedValue(page as unknown as NotePage)
  vi.mocked(listNotes).mockResolvedValue({ documents: [] })
  vi.mocked(getSuggestions).mockResolvedValue({ suggestions: [] } as never)
  vi.mocked(listThreads).mockResolvedValue({ threads: [] })
  vi.mocked(anchorThread).mockResolvedValue({} as never)
})

it('names a table by its cells, plain, styled or merged', () => {
  const text = (value: string) => ({ type: 'text', text: value })
  const rows = [
    { cells: [[text('A')], { type: 'tableCell', props: { colspan: 2 }, content: [text('B')] }] },
    { cells: [[], [{ type: 'link', content: [text('Docs')] }], 'odd', null] },
    { cells: [[{ type: 'inlineMath', props: { formula: 'x^2' } }]] },
  ]
  expect(tableText({ rows })).toBe('A · B · Docs · x^2')
  for (const empty of [undefined, [], {}, { rows: [] }, { rows: [{}] }]) expect(tableText(empty)).toBe('')
  expect(tableText({ rows: [{ cells: [[text('x'.repeat(500))]] }] })).toHaveLength(201)
})

it('moves a conversation not begun yet to the table, and says so', async () => {
  await openDito()
  await click('Click grid')
  expect(anchor()).toHaveTextContent('Table · Planet · Mars · Red')
  // A second cell is the same table.
  await click('Click grid')
  expect(anchor()).toHaveTextContent('Table · Planet · Mars · Red')
  expect(screen.getByText('Improve this block')).toBeInTheDocument()
  expect(screen.queryByText('Continue writing here')).toBeNull()
  await click('Click bare')
  expect(anchor().textContent).toBe('Table')
  await click('Click blank')
  expect(anchor()).toHaveTextContent('Empty line')
  expect(screen.getByText('Continue writing here')).toBeInTheDocument()
})

it('files the first message at the table that was shown', async () => {
  const view = await openDito()
  await click('Click grid')
  await click('Improve this block')
  await waitFor(() => expect(chat.current.sendMessage).toHaveBeenCalledTimes(1))
  // The runtime names the session once the turn has started.
  setChat({ sessionId: 'session-1', messages: [{ id: 1, role: 'user', content: 'x' }] })
  await act(async () => view.rerender(workspace()))
  await waitFor(() =>
    expect(anchorThread).toHaveBeenCalledWith(
      page.id,
      expect.objectContaining({ session_id: 'session-1', block_id: 'grid', quote: '' })
    )
  )
})

it('offers the table to a conversation under way instead of moving it', async () => {
  const view = await openDito()
  setChat({ sessionId: 'session-1', messages: [{ id: 1, role: 'user', content: 'x' }] })
  await act(async () => view.rerender(workspace()))
  await click('Click grid')
  expect(anchor()).toHaveTextContent('First line')
  expect(document.querySelector('.dt-note-composer-focus-label')).toHaveTextContent(
    'Table · Planet · Mars · Red'
  )
  expect(chat.current.sendMessage).not.toHaveBeenCalled()
})
