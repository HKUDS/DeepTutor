import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import NewQuestionPage from '@/app/(shell)/(utility)/space/questions/new/page'
import EditQuestionPage from '@/app/(shell)/(utility)/space/questions/[id]/edit/page'
import QuestionCard from '@/components/space/question-bank/QuestionCard'
import QuestionEditor from '@/components/space/question-bank/QuestionEditor'
import { initI18n } from '@/i18n/init'
import { getNotebookEntry, type NotebookEntry } from '@/lib/notebook-api'
import { createBankQuestion, updateBankQuestion, PracticeRequestError } from '@/lib/practice-api'
import { notify } from '@/lib/notifications'

const replace = vi.fn()
vi.mock('next/navigation', () => ({
  useRouter: () => ({ replace }),
  notFound: () => {
    throw new Error('404')
  },
}))
vi.mock('next/dynamic', () => ({
  default:
    () =>
    ({ content }: { content: string }) => <div>{content}</div>,
}))
vi.mock('@/lib/notebook-api', () => ({ getNotebookEntry: vi.fn() }))
vi.mock('@/lib/notifications', () => ({ notify: vi.fn() }))
vi.mock('@/lib/practice-api', async original => ({
  ...(await original<typeof import('@/lib/practice-api')>()),
  createBankQuestion: vi.fn(),
  updateBankQuestion: vi.fn(),
}))
initI18n('en')

const entry: NotebookEntry = {
  id: 9,
  question_id: 'q1',
  question: 'Choose a planet',
  question_type: 'choice',
  options: { A: 'The Sun', C: 'Earth' },
  correct_answer: 'Earth',
  explanation: 'The Sun is a star.',
  source: 'deep_question',
  session_id: 'class',
  session_title: 'Stars',
  user_answer: 'A',
  difficulty: 'advanced',
  turn_id: 'turn',
  score_trend: 'new',
  section_id: '',
  section_title: '',
  material_id: '',
  material_title: '',
  is_correct: false,
  resolved: false,
  bookmarked: true,
  followup_session_id: '',
  created_at: 100,
  updated_at: 201.125,
  categories: [{ id: 5, name: 'Stars, planets', entry_count: 1, created_at: 100 }],
}

const change = (name: string, value: string) =>
  fireEvent.change(screen.getByLabelText(name), { target: { value } })
const click = (name: string) => fireEvent.click(screen.getByRole('button', { name }))

beforeEach(() => {
  window.history.replaceState(null, '', '/space/questions/new?dt_workspace=astro')
  vi.mocked(getNotebookEntry).mockResolvedValue(entry)
  vi.mocked(updateBankQuestion).mockResolvedValue(entry)
  vi.mocked(createBankQuestion).mockResolvedValue(entry)
})
afterEach(() => window.history.replaceState(null, '', '/'))

it('creates a question with only its authored fields and prevents double submission', async () => {
  let finish!: (result: NotebookEntry) => void
  vi.mocked(createBankQuestion).mockImplementationOnce(
    () =>
      new Promise(resolve => {
        finish = resolve
      })
  )
  render(<NewQuestionPage />)
  change('Question', '   ')
  change('Correct answer', 'Mercury')
  click('Save')
  expect(screen.getByRole('alert')).toHaveTextContent('Enter a question')
  expect(createBankQuestion).not.toHaveBeenCalled()
  change('Question', ' Closest planet to the Sun? ')
  change('Question type', 'fill_blank')
  change('Difficulty', 'medium')
  change('Explanation', 'Smallest orbit')
  change('Tags', 'Planets, Stars')
  click('Add tag')
  click('Remove tag Stars')
  change('Tags', 'Planets，Space')
  click('Save')
  expect(screen.getByRole('button', { name: 'Saving…' })).toBeDisabled()
  expect(createBankQuestion).toHaveBeenCalledExactlyOnceWith({
    question: 'Closest planet to the Sun?',
    question_type: 'fill_blank',
    correct_answer: 'Mercury',
    explanation: 'Smallest orbit',
    options: {},
    difficulty: 'medium',
    tags: ['Planets', 'Space'],
  })
  expect(replace).not.toHaveBeenCalled()
  await act(async () => finish(entry))
  expect(notify).toHaveBeenCalledWith('Question saved', { tone: 'success' })
  expect(replace).toHaveBeenCalledWith('/space/questions?dt_workspace=astro')
})

it('rejects missing keys, removes deleted choices from the key and saves a multi-select answer', async () => {
  render(<QuestionEditor />)
  change('Question type', 'single_choice')
  change('Question', 'Select the primes.')
  change('Option A', '2')
  change('Option B', '4')
  click('Save')
  expect(screen.getByRole('alert')).toHaveTextContent('select the correct answer')
  fireEvent.click(screen.getByRole('radio', { name: 'Answer: B' }))
  click('Add option')
  change('Option C', '5')
  click('Remove option B')
  click('Save')
  expect(createBankQuestion).not.toHaveBeenCalled()
  change('Question type', 'multi_choice')
  fireEvent.click(screen.getByRole('checkbox', { name: 'Answer: A' }))
  fireEvent.click(screen.getByRole('checkbox', { name: 'Answer: C' }))
  click('Save')
  await waitFor(() =>
    expect(createBankQuestion).toHaveBeenCalledWith(
      expect.objectContaining({
        question_type: 'multi_choice',
        options: { A: '2', C: '5' },
        correct_answer: 'A,C',
      })
    )
  )
})

it('drops stale options when changing types and keeps the draft on a failed save', async () => {
  vi.mocked(createBankQuestion).mockRejectedValueOnce(new Error('Offline'))
  render(<QuestionEditor />)
  change('Question', 'The Sun is a planet.')
  change('Question type', 'single_choice')
  change('Option A', 'A stale choice')
  change('Question type', 'true_false')
  fireEvent.click(screen.getByRole('radio', { name: 'False' }))
  click('Save')
  expect(await screen.findByRole('alert')).toHaveTextContent('Offline')
  expect(screen.getByRole('radio', { name: 'False' })).toBeChecked()
  expect(replace).not.toHaveBeenCalled()
  click('Save')
  await waitFor(() => expect(replace).toHaveBeenCalledOnce())
  expect(createBankQuestion).toHaveBeenLastCalledWith(
    expect.objectContaining({
      question_type: 'true_false',
      correct_answer: 'F',
      options: {},
    })
  )
})

it('preserves the original key, tags, timestamp and mistakes view without sending learning history', async () => {
  render(
    await EditQuestionPage({
      params: Promise.resolve({ id: '9' }),
      searchParams: Promise.resolve({ view: 'mistakes' }),
    })
  )
  expect(await screen.findByRole('radio', { name: 'Answer: C' })).toBeChecked()
  change('Explanation', 'Earth orbits the Sun.')
  click('Save changes')
  await waitFor(() =>
    expect(updateBankQuestion).toHaveBeenCalledExactlyOnceWith(9, {
      question: entry.question,
      question_type: 'choice',
      options: entry.options,
      correct_answer: 'C',
      explanation: 'Earth orbits the Sun.',
      difficulty: 'advanced',
      tags: ['Stars, planets'],
      updated_at: entry.updated_at,
    })
  )
  expect(replace).toHaveBeenCalledWith('/space/questions?view=mistakes&dt_workspace=astro')
})

it('keeps a coding question ungraded when only its explanation is edited', async () => {
  vi.mocked(getNotebookEntry).mockResolvedValueOnce({
    ...entry,
    question_type: 'coding',
    correct_answer: '',
    options: {},
  })
  render(<QuestionEditor entryId={9} />)
  await screen.findByRole('button', { name: 'Save changes' })
  change('Explanation', 'Test your code with an empty list.')
  click('Save changes')
  await waitFor(() =>
    expect(updateBankQuestion).toHaveBeenCalledWith(
      9,
      expect.objectContaining({
        question_type: 'coding',
        correct_answer: '',
        options: {},
      })
    )
  )
})

it('offers explicit reload after a conflict and never overwrites from a failed load', async () => {
  vi.mocked(getNotebookEntry).mockRejectedValueOnce(new Error('Unavailable'))
  vi.mocked(updateBankQuestion).mockRejectedValueOnce(new PracticeRequestError('Another edit', 409))
  render(<QuestionEditor entryId={9} />)
  expect(await screen.findByRole('alert')).toHaveTextContent('Unavailable')
  expect(screen.queryByRole('button', { name: 'Save changes' })).not.toBeInTheDocument()
  click('Retry')
  await screen.findByDisplayValue(entry.question)
  change('Question', 'Changed')
  click('Save changes')
  expect(await screen.findByRole('alert')).toHaveTextContent('Another edit')
  expect(screen.getByLabelText('Question')).toHaveValue('Changed')
  click('Reload question')
  await screen.findByDisplayValue(entry.question)
  click('Cancel')
  expect(getNotebookEntry).toHaveBeenCalledTimes(3)
  expect(updateBankQuestion).toHaveBeenCalledTimes(1)
  expect(createBankQuestion).not.toHaveBeenCalled()
})

it('does not turn a malformed edit route into a new question', async () => {
  await expect(
    EditQuestionPage({ params: Promise.resolve({ id: '1e3' }), searchParams: Promise.resolve({}) })
  ).rejects.toThrow('404')
  expect(getNotebookEntry).not.toHaveBeenCalled()
})

it.each(['A,C', 'A、C'])('opens the legacy key %s as multi-select and preserves literal option text', async answer => {
  vi.mocked(getNotebookEntry)
    .mockResolvedValueOnce({ ...entry, correct_answer: answer })
    .mockResolvedValueOnce({
      ...entry,
      id: 10,
      question: 'Next question',
      options: { A: answer, B: 'X' },
      correct_answer: answer,
    })
  const view = render(<QuestionEditor entryId={9} />)
  expect(await screen.findByRole('checkbox', { name: 'Answer: C' })).toBeChecked()
  expect(screen.getByRole('checkbox', { name: 'Answer: A' })).toBeChecked()
  click('Save changes')
  await waitFor(() =>
    expect(updateBankQuestion).toHaveBeenCalledWith(
      9,
      expect.objectContaining({
        question_type: 'multi_choice',
        correct_answer: 'A,C',
      })
    )
  )
  view.rerender(<QuestionEditor entryId={10} />)
  expect(await screen.findByRole('radio', { name: 'Answer: A' })).toBeChecked()
  expect(screen.getByLabelText('Question')).toHaveValue('Next question')
})

it('does not redirect a different workspace when a previous save finishes', async () => {
  let finish!: (result: NotebookEntry) => void
  vi.mocked(updateBankQuestion).mockImplementationOnce(
    () =>
      new Promise(resolve => {
        finish = resolve
      })
  )
  const view = render(<QuestionEditor entryId={9} />)
  await screen.findByDisplayValue(entry.question)
  click('Save changes')
  view.unmount()
  window.history.replaceState(null, '', '/space/questions/9/edit?dt_workspace=another')
  await act(async () => finish(entry))
  expect(replace).not.toHaveBeenCalled()
  expect(notify).not.toHaveBeenCalled()
})

it('ignores a late question response after moving to another entry', async () => {
  let finish!: (result: NotebookEntry) => void
  vi.mocked(getNotebookEntry)
    .mockImplementationOnce(
      () =>
        new Promise(resolve => {
          finish = resolve
        })
    )
    .mockResolvedValueOnce({ ...entry, id: 10, question: 'Next question' })
  const view = render(<QuestionEditor entryId={9} />)
  view.rerender(<QuestionEditor entryId={10} />)
  await screen.findByDisplayValue('Next question')
  change('Question', 'My draft')
  await act(async () => finish(entry))
  expect(screen.getByLabelText('Question')).toHaveValue('My draft')
  click('Save changes')
  await waitFor(() =>
    expect(updateBankQuestion).toHaveBeenCalledWith(
      10,
      expect.objectContaining({ question: 'My draft' })
    )
  )
})

it('links to the scoped editor and reveals all correct picks only on request', async () => {
  render(
    <ul>
      <QuestionCard
        entry={{ ...entry, question_type: 'multi_choice', correct_answer: 'A,C' }}
        categories={[]}
        mistakesOnly
        collapseAnswers
        selected={false}
        disabled={false}
        onToggleSelected={vi.fn()}
        onToggleBookmark={vi.fn()}
        onToggleResolved={vi.fn()}
        onDelete={vi.fn()}
        onFile={vi.fn()}
        onUnfile={vi.fn()}
        onCreateAndFile={vi.fn()}
      />
    </ul>
  )
  expect(screen.getByRole('link', { name: 'Edit question' })).toHaveAttribute(
    'href',
    '/space/questions/9/edit?view=mistakes&dt_workspace=astro'
  )
  expect(screen.queryByText('✓ Correct')).not.toBeInTheDocument()
  fireEvent.click(screen.getByText('Answer and explanation'))
  expect(await screen.findAllByText('✓ Correct')).toHaveLength(2)
})
