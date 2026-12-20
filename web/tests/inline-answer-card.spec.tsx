import { act, fireEvent, render, screen } from '@testing-library/react'
import { expect, test, vi } from 'vitest'
import type { ChatState, MessageItem } from '@/features/chat/ChatStateAdapter'
import { AnswerCard } from '@/features/chat/inline-answers/AnswerCard'
import { answerAttachment } from '@/features/chat/inline-answers/answer-attachment'
import { InlineAnswersProvider } from '@/features/chat/inline-answers/context'
import { InlineAnswerDraftsProvider } from '@/features/chat/inline-answers/DraftProvider'
import { useInlineAnswerDrafts } from '@/features/chat/inline-answers/drafts'
import { RECOVERY_PRINCIPAL_CHANGED } from '@/lib/recovery-principal'

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}))

const first: MessageItem = { role: 'assistant', id: 7, content: 'What is pH?\n[[answer:q1]]\n[[answer:q2]]' }
const second: MessageItem = { role: 'assistant', id: 'pb8', parentMessageId: 7, content: 'Why?\n[[answer:q1]]' }
const questions = [first, second]
const payload = { question_id: 'q1', question: 'What is pH?', answer: 'pH 12.26', source_message_id: 7 }
const attachment = answerAttachment(payload)
const user: MessageItem = { id: -9, parentMessageId: 'pb8', role: 'user', content: 'check', attachments: [attachment] }

type Props = Partial<Pick<ChatState, 'sessionKey' | 'messages' | 'selectedBranches' | 'queuedMessages'>> & {
  auto?: boolean
  busy?: boolean
}

function Cards({ sessionKey = 'A', messages = questions, selectedBranches = {}, queuedMessages = [], auto = false, busy = false }: Props) {
  const { value, pending, remove } = useInlineAnswerDrafts(
    { sessionKey, messages, selectedBranches, queuedMessages }, auto, busy,
  )
  return (
    <InlineAnswersProvider value={value}>
      <AnswerCard messageId={7} questionId="q1" question="What is pH?" />
      <AnswerCard messageId={7} questionId="q2" question="How?" />
      <AnswerCard messageId="pb8" questionId="q1" question="Why?" />
      <output data-testid="pending">{JSON.stringify(pending)}</output>
      {pending.map((answer, i) => <button key={i} onClick={() => remove(answer)}>Remove {i}</button>)}
    </InlineAnswersProvider>
  )
}

const fields = () => screen.getAllByLabelText('Your answer')
const fill = (index: number, value: string) => fireEvent.change(fields()[index], { target: { value } })
const pending = () => JSON.parse(screen.getByTestId('pending').textContent || '[]')
const attach = (index = 0) => fireEvent.click(screen.getAllByRole('button', { name: 'Attach' })[index])

test('defaults to manual attach and collapses to a link without losing the written answer', () => {
  render(<Cards />)
  fill(0, 'pH 12.26')
  expect(pending()).toEqual([])
  attach()
  expect(pending()).toEqual([payload])
  expect(screen.getByRole('button', { name: /What is pH\?/ })).toHaveTextContent('pH 12.26')
  fireEvent.click(screen.getByText('Remove 0'))
  expect(fields()[0]).toHaveValue('pH 12.26')
  expect(pending()).toEqual([])
})

test('includes the latest nonblank edits, distinguishes repeated ids, and never duplicates manual answers', () => {
  const view = render(<Cards auto />)
  fill(0, 'old')
  fill(0, '  pH 12.26  ')
  fill(1, '  \n  ')
  fill(2, '氧气 🧪')
  expect(pending()).toEqual([payload, {
    question_id: 'q1', question: 'Why?', answer: '氧气 🧪', source_message_id: 'pb8',
  }])
  expect(fields()).toHaveLength(3)
  attach()
  expect(pending()).toHaveLength(2)
  view.rerender(<Cards />)
  expect(pending()).toEqual([payload])
  view.rerender(<Cards auto />)
  fireEvent.click(screen.getByText('Remove 0'))
  expect(fields()[0]).toHaveValue('pH 12.26')
  expect(pending().map((a: typeof payload) => a.answer)).toEqual(['氧气 🧪'])
  fill(0, 'revised')
  fill(2, '')
  expect(pending()).toEqual([{ ...payload, answer: 'revised' }])
})

test('isolates remounted routes, inactive branches, and account changes', () => {
  const page = (sessionKey: string, messages = questions) => (
    <InlineAnswerDraftsProvider><Cards key={sessionKey} sessionKey={sessionKey} auto messages={messages} /></InlineAnswerDraftsProvider>
  )
  const view = render(page('A'))
  fill(2, 'only A')
  fill(0, 'manual A')
  attach()
  view.rerender(page('B'))
  expect(pending()).toEqual([])
  expect(fields()[0]).toHaveValue('')
  fill(0, 'only B')
  view.rerender(page('A', [first, second, { id: 'other', role: 'assistant', parentMessageId: 7, content: 'branch' }]))
  expect(pending()).toEqual([{ ...payload, answer: 'manual A' }])
  view.rerender(page('A'))
  expect(pending()).toHaveLength(2)
  view.rerender(page('B'))
  expect(fields()[0]).toHaveValue('only B')
  act(() => { window.dispatchEvent(new Event(RECOVERY_PRINCIPAL_CHANGED)) })
  expect(pending()).toEqual([])
  view.rerender(page('A'))
  expect(fields()[0]).toHaveValue('')
})

test('reserves a queued or optimistic answer, restores on withdrawal or failure, retires on persistence', () => {
  const view = render(<Cards auto />)
  fill(0, 'pH 12.26')
  view.rerender(<Cards auto busy />)
  expect(fields()[0]).toBeDisabled()
  view.rerender(<Cards auto queuedMessages={[{
    id: 'waiting', content: 'check', send: ['check', [attachment]], steerable: false, offeredTo: null,
  }]} />)
  expect(pending()).toEqual([])
  view.rerender(<Cards auto />)
  expect(pending()).toEqual([payload])
  view.rerender(<Cards auto messages={[...questions, user]} />)
  expect(pending()).toEqual([])
  view.rerender(<Cards auto messages={[...questions, { ...user, failedSubmission: true }]} />)
  expect(fields()[0]).toHaveValue('pH 12.26')
  expect(pending()).toEqual([payload])
  view.rerender(<Cards auto messages={[...questions, { ...user, id: 99 }]} />)
  expect(pending()).toEqual([])
  expect(screen.getByRole('button', { name: /What is pH\?/ })).toHaveTextContent('pH 12.26')
  view.rerender(<Cards auto />)
  expect(fields()[0]).toHaveValue('')
  expect(pending()).toEqual([])
})

test('a failed manual submission returns as one removable chip even when auto-attach is off', () => {
  const view = render(<Cards />)
  fill(0, 'pH 12.26')
  attach()
  view.rerender(<Cards messages={[...questions, user]} />)
  expect(pending()).toEqual([])
  view.rerender(<Cards messages={[...questions, { ...user, failedSubmission: true }]} />)
  expect(pending()).toEqual([payload])
  fireEvent.click(screen.getByText('Remove 0'))
  expect(fields()[0]).toHaveValue('pH 12.26')
})

test('submits in question order and skips a marker removed from the active response', () => {
  const view = render(<Cards auto />)
  fill(2, 'third')
  fill(1, 'second')
  fill(0, '0')
  expect(pending().map((a: typeof payload) => a.answer)).toEqual(['0', 'second', 'third'])
  view.rerender(<Cards auto messages={[{ ...first, content: 'Updated\n[[answer:q2]]' }, second]} />)
  expect(pending().map((a: typeof payload) => a.answer)).toEqual(['second', 'third'])
})

test('retrying an earlier failed snapshot cannot consume a newer edit', () => {
  const view = render(<Cards auto messages={[...questions, { ...user, failedSubmission: true }]} />)
  fill(0, 'corrected')
  view.rerender(<Cards auto messages={[...questions, { ...user, id: 99 }]} />)
  expect(fields()[0]).toHaveValue('corrected')
  expect(pending()).toEqual([{ ...payload, answer: 'corrected' }])
})
