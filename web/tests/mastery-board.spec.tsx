import { fireEvent, render, screen } from '@testing-library/react'
import { expect, it, vi } from 'vitest'

import { LearningBoard } from '@/components/space/learning/LearningBoard'
import { initI18n } from '@/i18n/init'
import { fetchObjectiveReport, type BoardCard, type BoardModule } from '@/lib/learning-api'
import { manualReport } from './fixtures/mastery-manual'

vi.mock('@/lib/learning-api', () => ({ fetchObjectiveReport: vi.fn() }))
initI18n('en')

const card = (id: string, name: string, row: number): BoardCard => ({
  id,
  name,
  type: 'concept',
  module_id: 'm1',
  module_name: 'Logic',
  status: 'new',
  mastery_level: 0,
  next_review_at: null,
  position: { column: 0, row },
})
const modules: BoardModule[] = [
  {
    id: 'm1',
    name: 'Logic',
    order: 0,
    mastered: 0,
    total: 2,
    cards: [card('kp1', 'Equivalent explanations', 0), card('kp2', 'Truth tables', 1)],
  },
]

it('marks only deferred cards, and tutoring neither clears nor hides the mark', async () => {
  vi.mocked(fetchObjectiveReport).mockResolvedValue(manualReport)
  const onStartTutoring = vi.fn()
  const board = (deferredIds: ReadonlySet<string>) => (
    <LearningBoard
      pathId="manual"
      modules={modules}
      deferredIds={deferredIds}
      revision={1}
      zh={false}
      onStartTutoring={onStartTutoring}
    />
  )
  const view = render(board(new Set(['kp1'])))
  const deferred = screen.getByRole('button', { name: /Equivalent explanations/ })
  expect(deferred).toHaveTextContent('Deferred for now')
  expect(screen.getByRole('button', { name: /Truth tables/ })).not.toHaveTextContent(
    'Deferred for now'
  )

  fireEvent.click(deferred)
  fireEvent.click(await screen.findByRole('button', { name: 'Start tutoring' }))
  expect(onStartTutoring).toHaveBeenCalledExactlyOnceWith('Equivalent explanations')
  expect(deferred).toHaveTextContent('Deferred for now')

  view.rerender(board(new Set()))
  expect(screen.queryByText('Deferred for now')).toBeNull()
})
