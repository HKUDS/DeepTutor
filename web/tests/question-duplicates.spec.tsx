import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import DuplicateReview from '@/components/space/question-bank/DuplicateReview'
import { initI18n } from '@/i18n/init'
import * as api from '@/lib/practice-api'

vi.mock('@/lib/practice-api', async original => ({
  ...(await original<typeof api>()),
  previewDuplicates: vi.fn(),
  previewSimilar: vi.fn(),
  archiveDuplicates: vi.fn(),
  archivedDuplicates: vi.fn(),
  restoreDuplicate: vi.fn(),
}))

initI18n('en')
const scope = { source: 'mastery_path', search: 'sine', mistakes_only: false } as const
const group: api.DuplicateGroup = {
  token: 'snapshot',
  question: 'What is sin(0)?',
  question_type: 'single_choice',
  options: { A: '0', B: '1' },
  correct_answer: 'A',
  cards: [1, 2].map(id => ({
    id,
    source: 'mastery_path',
    title: 'Trigonometry',
    created_at: 100,
    bookmarked: false,
    attempts: 3,
    graded: 4,
    correct: 3,
    reviews: 1,
    due_at: 200,
    due: true,
  })),
}
const onChanged = vi.fn().mockResolvedValue(undefined)
beforeEach(() => {
  vi.clearAllMocks()
  vi.mocked(api.previewDuplicates).mockResolvedValue([group])
})

async function chooseCopy() {
  render(<DuplicateReview scope={scope} onChanged={onChanged} onClose={vi.fn()} />)
  const [first, second] = await screen.findAllByRole('checkbox')
  expect(api.previewDuplicates).toHaveBeenCalledWith(scope)
  expect(first).not.toBeChecked()
  expect(second).not.toBeChecked()
  expect(screen.getAllByText(/Accuracy: 75%/)).toHaveLength(2)
  fireEvent.click(second)
  expect(first).toBeDisabled()
  fireEvent.click(screen.getByRole('button', { name: 'Archive (1)' }))
  expect(screen.getByRole('status')).toHaveTextContent('1 of 1 due now')
  expect(api.archiveDuplicates).not.toHaveBeenCalled()
}

it('archives only selected copies after confirmation and restores by archive timestamp', async () => {
  await chooseCopy()
  vi.mocked(api.previewDuplicates).mockResolvedValue([])
  vi.mocked(api.archiveDuplicates).mockResolvedValue({ archived: 1 })
  fireEvent.click(screen.getByRole('button', { name: 'Confirm (1)' }))
  await screen.findByText('No duplicates found.')
  expect(api.archiveDuplicates).toHaveBeenCalledWith(scope, 'snapshot', [2])
  const card = { ...group.cards[1], question: group.question, duplicate_archived_at: 300 }
  vi.mocked(api.archivedDuplicates).mockResolvedValueOnce([card]).mockResolvedValue([])
  vi.mocked(api.restoreDuplicate).mockResolvedValue({ restored: 2 })
  fireEvent.click(screen.getByRole('button', { name: 'Archived' }))
  fireEvent.click(await screen.findByRole('button', { name: 'Restore' }))
  await screen.findByText('Nothing is archived yet.')
  expect(api.restoreDuplicate).toHaveBeenCalledWith(card)
  expect(onChanged).toHaveBeenCalledTimes(2)
})

it('requires a fresh review after a concurrent change', async () => {
  await chooseCopy()
  vi.mocked(api.archiveDuplicates).mockRejectedValueOnce(new api.PracticeRequestError('stale', 409))
  fireEvent.click(screen.getByRole('button', { name: 'Confirm (1)' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Cards changed')
  expect(onChanged).not.toHaveBeenCalled()
  fireEvent.click(screen.getByRole('button', { name: 'Refresh' }))
  await waitFor(() => expect(screen.getByRole('button', { name: 'Archive (0)' })).toBeDisabled())
  expect(api.previewDuplicates).toHaveBeenCalledTimes(2)
})

it('only embeds on request and confirms the chosen card against its peer without resending', async () => {
  vi.mocked(api.previewDuplicates).mockResolvedValue([])
  vi.mocked(api.previewSimilar).mockResolvedValue([
    {
      ...group,
      similarity: 0.935,
      cards: group.cards.map((card, i) => ({
        ...card,
        question: i ? 'Evaluate sine of zero.' : group.question,
      })),
    },
  ])
  vi.mocked(api.archiveDuplicates).mockResolvedValue({ archived: 1 })
  render(<DuplicateReview scope={scope} onChanged={onChanged} onClose={vi.fn()} />)
  const compare = await screen.findByRole('button', { name: 'Similar questions' })
  expect(api.previewSimilar).not.toHaveBeenCalled()
  fireEvent.click(compare)
  expect(await screen.findByText('Evaluate sine of zero.')).toBeVisible()
  expect(screen.getByText(group.question)).toBeVisible()
  expect(screen.getByText(/Text similarity 94%/)).toBeVisible()
  const [keep, other] = screen.getAllByRole('checkbox')
  expect(other).not.toBeChecked()
  fireEvent.click(other)
  expect(keep).toBeDisabled()
  fireEvent.click(screen.getByRole('button', { name: 'Archive (1)' }))
  expect(api.archiveDuplicates).not.toHaveBeenCalled()
  fireEvent.click(screen.getByRole('button', { name: 'Confirm (1)' }))
  await screen.findByRole('button', { name: 'Similar questions' })
  expect(api.archiveDuplicates).toHaveBeenCalledWith(scope, 'snapshot', [2], 1)
  expect(api.previewSimilar).toHaveBeenCalledTimes(1)
})
