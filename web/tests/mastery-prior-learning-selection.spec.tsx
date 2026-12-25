import { fireEvent, render, screen } from '@testing-library/react'
import { useState } from 'react'
import { expect, it, vi } from 'vitest'

import { PriorLearningSelection } from '@/components/space/learning/PriorLearningSelection'
import { LearnerProfileCard } from '@/components/space/learning/LearnerProfileCard'
import type { PriorLearningCandidate, PriorLearningReference } from '@/lib/learning-api'

const mocks = vi.hoisted(() => ({ index: vi.fn(), preview: vi.fn() }))
vi.mock('@/lib/learning-api', () => ({ fetchMasteryTopicIndex: mocks.index }))
vi.mock('@/lib/mastery-prior-learning', () => ({ previewPriorLearning: mocks.preview, PRIOR_LEARNING_PAGE_SIZE: 8 }))
vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key: string) => key, i18n: { language: 'en' } }),
}))

const candidate: PriorLearningCandidate = {
  reference: { path_id: 'old', knowledge_point_id: 'point', expected_revision: 3 },
  path_name: 'Earlier path', knowledge_point_name: 'Known capability', knowledge_type: 'memory',
  mastery_source: 'system', evidence_kind: 'quantitative', independent_correct_count: 2,
  independent_failure_count: 0, latest_result: 'correct', latest_at: 1, source_status: 'unknown',
  assessment_scope: '', review_due: false, goal_match: true,
}

it('sends only explicitly selected, available evidence references', async () => {
  mocks.index.mockResolvedValue([{ path_id: 'old', name: 'Earlier path', emoji: '🧭' }])
  mocks.preview.mockResolvedValue({ remaining: 0, candidates: [candidate, {
    ...candidate, reference: { ...candidate.reference, knowledge_point_id: 'unavailable' },
    knowledge_point_name: 'Revoked source', source_status: 'unavailable',
  }] })
  function Harness() {
    const [selected, setSelected] = useState<PriorLearningReference[]>([])
    return <><PriorLearningSelection goal="Applied capability" selected={selected} onChange={setSelected} />
      <output>{JSON.stringify(selected)}</output></>
  }
  render(<Harness />)
  fireEvent.click(screen.getByRole('button', { name: 'Choose topics' }))
  fireEvent.click(await screen.findByRole('checkbox', { name: 'Earlier path' }))
  fireEvent.click(screen.getByRole('button', { name: 'Preview evidence' }))
  const available = await screen.findByRole('checkbox', { name: /Known capability/ })
  expect(mocks.preview).toHaveBeenCalledWith(['old'], 'Applied capability')
  expect(screen.getByText('[]')).toBeInTheDocument()
  expect(screen.getByRole('checkbox', { name: /Revoked source/ })).toBeDisabled()
  fireEvent.click(available)
  expect(screen.getByText(JSON.stringify([candidate.reference]))).toBeInTheDocument()
  mocks.preview.mockRejectedValueOnce(new Error('Source unavailable'))
  fireEvent.click(screen.getByRole('button', { name: 'Preview evidence' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Could not load evidence. Please retry.')
  expect(screen.getByText('[]')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: /Load more/ })).toBeNull()
  mocks.preview.mockResolvedValueOnce({
    candidates: [{ ...candidate, reference: { ...candidate.reference, expected_revision: 4 } }], remaining: 0,
  })
  fireEvent.click(screen.getByRole('button', { name: 'Preview evidence' }))
  const refreshed = await screen.findByRole('checkbox', { name: /Known capability/ })
  fireEvent.click(refreshed)
  expect(screen.getByText(JSON.stringify([{ ...candidate.reference, expected_revision: 4 }]))).toBeInTheDocument()
  fireEvent.click(refreshed)
  expect(screen.getByText('[]')).toBeInTheDocument()
})

it('loads the remaining points of a topic without dropping the current selection', async () => {
  const later = {
    ...candidate, reference: { ...candidate.reference, knowledge_point_id: 'later' }, knowledge_point_name: 'Ninth point',
  }
  mocks.index.mockResolvedValue([{ path_id: 'old', name: 'Earlier path', emoji: '🧭' }])
  mocks.preview.mockReset()
  mocks.preview.mockResolvedValueOnce({ candidates: [candidate], remaining: 1 })
  mocks.preview.mockResolvedValueOnce({ candidates: [candidate, later], remaining: 0 })
  function Harness() {
    const [selected, setSelected] = useState<PriorLearningReference[]>([])
    return <><PriorLearningSelection goal="Goal" selected={selected} onChange={setSelected} />
      <output>{selected.map(item => item.knowledge_point_id).join(',')}</output></>
  }
  render(<Harness />)
  fireEvent.click(screen.getByRole('button', { name: 'Choose topics' }))
  fireEvent.click(await screen.findByRole('checkbox', { name: 'Earlier path' }))
  fireEvent.click(screen.getByRole('button', { name: 'Preview evidence' }))
  fireEvent.click(await screen.findByRole('checkbox', { name: /Known capability/ }))
  fireEvent.click(screen.getByRole('button', { name: 'Load more (1)' }))
  fireEvent.click(await screen.findByRole('checkbox', { name: /Ninth point/ }))
  expect(mocks.preview).toHaveBeenLastCalledWith(['old'], 'Goal', 8)
  expect(screen.getAllByRole('checkbox', { name: /Known capability/ })).toHaveLength(1)
  expect(screen.getByText('point,later')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: /Load more/ })).toBeNull()
})

it('shows an unavailable saved reference without presenting it as usable', () => {
  render(<LearnerProfileCard profile={null} references={[{
    reference: { path_id: 'old', knowledge_point_id: 'point', expected_revision: 3 },
    status: 'unavailable_or_changed',
  }]} />)
  expect(screen.getByText('Reference changed or unavailable.')).toBeInTheDocument()
})
