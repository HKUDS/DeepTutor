import { fireEvent, render, screen } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import { ChatStateAdapterProvider, useChatStateAdapter } from '@/features/chat/ChatStateAdapter'
import { UserMessage } from '@/features/chat/messages/ChatMessageList'
import { AttachmentDeliverySummary } from '@/features/chat/messages/AttachmentDeliverySummary'
import { readAttachmentDelivery } from '@/lib/attachment-delivery'
import { initI18n } from '@/i18n/init'

initI18n('en')

const file = {
  filename: 'notes.pdf',
  chars: 3000,
  original_chars: 3000,
  preview_chars: 2000,
  images: 2,
  skipped_images: 1,
}

it('shows the available text separately from the preview and expands same-name documents', () => {
  const delivery = [
    file,
    { ...file, chars: 20, preview_chars: 20, reason: 'turn_limit', fallback: true },
  ]
  render(<AttachmentDeliverySummary delivery={delivery} />)
  const summary = screen.getByText(/3,020 characters available/)
  expect(summary).toHaveTextContent('Truncated')
  expect(summary).toHaveTextContent('Images 4/6')
  expect(summary.closest('details')).not.toHaveAttribute('open')
  fireEvent.click(summary)
  expect(summary.closest('details')).toHaveAttribute('open')
  expect(screen.getAllByText('notes.pdf')).toHaveLength(2)
  expect(screen.getByText(/Preview 2,000/)).toBeVisible()
  expect(screen.getByText('Message character limit')).toBeVisible()
  expect(screen.getByText('Used local PDF text')).toBeVisible()
})

it('distinguishes a complete document from a failed extraction', () => {
  const { rerender } = render(<AttachmentDeliverySummary delivery={[file]} />)
  expect(screen.getByText('Not truncated')).toBeInTheDocument()
  rerender(
    <AttachmentDeliverySummary
      delivery={[
        { filename: 'bad.pdf', chars: 0, images: 0, skipped_images: 0, reason: 'unreadable' },
      ]}
    />
  )
  expect(screen.queryByText('Not truncated')).toBeNull()
  expect(screen.getByText('Could not extract text')).toBeInTheDocument()
})

it('ignores legacy or malformed delivery metadata', () => {
  expect(readAttachmentDelivery(undefined)).toBeUndefined()
  expect(readAttachmentDelivery([])).toBeUndefined()
  expect(readAttachmentDelivery([{ ...file, chars: -1 }])).toBeUndefined()
  expect(readAttachmentDelivery([{ ...file, filename: {} }])).toBeUndefined()
  const { container } = render(<AttachmentDeliverySummary delivery={[{ ...file, chars: -1 }]} />)
  expect(container).toBeEmptyDOMElement()
})

vi.mock('@/lib/session-api', async importOriginal => ({
  ...(await importOriginal<typeof import('@/lib/session-api')>()),
  getSession: async () => ({
    id: 'saved',
    messages: [
      {
        id: 1,
        role: 'user',
        content: 'Compare',
        attachments: [
          { type: 'file', filename: 'notes.pdf', id: 'first' },
          { type: 'file', filename: 'notes.pdf', id: 'second' },
        ],
        metadata: {
          attachment_delivery: [
            file,
            { ...file, chars: 7, preview_chars: 7, reason: 'document_limit' },
          ],
        },
      },
    ],
  }),
}))

function SavedMessage() {
  const { loadSession, state } = useChatStateAdapter()
  const msg = state.messages[0]
  return (
    <>
      <button onClick={() => void loadSession('saved')}>Load</button>
      {msg && <UserMessage msg={msg} index={0} />}
    </>
  )
}

it('restores the breakdown on the saved user message without matching by filename', async () => {
  render(
    <ChatStateAdapterProvider>
      <SavedMessage />
    </ChatStateAdapterProvider>
  )
  fireEvent.click(screen.getByText('Load'))
  fireEvent.click(await screen.findByText(/3,007 characters available/))
  expect(screen.getByText(/7 \/ 3,000 chars/)).toBeVisible()
  expect(screen.getByText('Document character limit')).toBeVisible()
})
