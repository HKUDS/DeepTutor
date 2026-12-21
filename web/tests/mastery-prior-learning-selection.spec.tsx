import { fireEvent, render, screen } from '@testing-library/react'
import { useState } from 'react'
import { expect, it, vi } from 'vitest'

import { PriorLearningSelection } from '@/components/space/learning/PriorLearningSelection'
import type { PriorLearningCandidate, PriorLearningReference } from '@/lib/learning-api'

const mocks = vi.hoisted(() => ({ index: vi.fn(), preview: vi.fn() }))
vi.mock('@/lib/learning-api', () => ({ fetchMasteryTopicIndex: mocks.index, previewPriorLearning: mocks.preview }))
vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}))

it('sends only explicitly selected, available evidence references', async () => {
  const candidate: PriorLearningCandidate = {
    reference: { path_id: 'old', knowledge_point_id: 'point', expected_revision: 3 },
    path_name: 'Earlier path', knowledge_point_name: 'Known capability', knowledge_type: 'memory',
    mastery_source: 'system', evidence_kind: 'quantitative', independent_correct_count: 2,
    independent_failure_count: 0, latest_result: 'correct', latest_at: 1, source_status: 'unknown',
    assessment_scope: '', review_due: false, goal_match: true,
  }
  mocks.index.mockResolvedValue([{ path_id: 'old', name: 'Earlier path', emoji: '🧭' }])
  mocks.preview.mockResolvedValue([candidate, {
    ...candidate, reference: { ...candidate.reference, knowledge_point_id: 'unavailable' },
    knowledge_point_name: 'Revoked source', source_status: 'unavailable',
  }])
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
  fireEvent.click(available)
  expect(screen.getByText('[]')).toBeInTheDocument()
})
