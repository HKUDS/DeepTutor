import { act, fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import { ReviewTrail } from '@/components/space/learning/ReviewTrail'
import type { ReviewStrategy, TopicReview } from '@/lib/learning-api'

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, opts?: Record<string, unknown>) =>
      opts
        ? key.replace(/\{\{(\w+)\}\}/g, (_, name: string) => String(opts[name]))
        : key,
    i18n: { language: 'en' },
  }),
}))

const preset: ReviewStrategy = {
  template_id: 'preset-exam-cramming',
  name: 'Exam Cramming',
  description: '',
  builtin: true,
  desired_retention: 0.95,
  intervals: {
    memory: [0, 1, 1, 2],
    concept: [1, 2, 3],
    procedure: [1, 2],
    design: [3],
  },
  created_at: 1,
  updated_at: 1,
}

const reviews: TopicReview[] = [
  {
    id: 'review-1',
    knowledge_point_id: 'kp-1',
    knowledge_point_name: 'KP 1',
    knowledge_type: 'memory',
    due_at: 1,
    priority: 1,
    due: true,
    forgetting_risk: 0.5,
    reason: 'scheduled',
    stability: 1,
    retrievability: 0.9,
    desired_retention: 0.9,
    lapse_count: 0,
    recent_failure: false,
  },
]

function renderTrail(overrides: Partial<Parameters<typeof ReviewTrail>[0]> = {}) {
  return render(
    <ReviewTrail
      reviews={reviews}
      desiredRetention={0.9}
      retentionBusy={false}
      retentionError={null}
      onRetentionChange={vi.fn()}
      strategies={[preset]}
      selectedStrategyId=""
      strategyLoading={false}
      strategyError={null}
      strategyBusy={false}
      onStrategyChange={vi.fn()}
      onRetryStrategies={vi.fn()}
      onStrategySave={vi.fn()}
      onStrategyDuplicate={vi.fn()}
      onStrategyDelete={vi.fn()}
      zh={false}
      onSelect={vi.fn()}
      onStartReview={vi.fn()}
      {...overrides}
    />,
  )
}

describe('ReviewTrail strategies (#1908)', () => {
  it('shows the default empty state before a custom strategy exists', () => {
    renderTrail()

    expect(screen.getByText('No custom strategies yet')).toBeTruthy()
  })

  it('binds a selected strategy', () => {
    const onStrategyChange = vi.fn()
    renderTrail({ onStrategyChange })

    fireEvent.change(screen.getByLabelText('Strategy'), {
      target: { value: 'preset-exam-cramming' },
    })

    expect(onStrategyChange).toHaveBeenCalledWith('preset-exam-cramming')
  })

  it('rejects decreasing custom rounds before submission', async () => {
    const onStrategySave = vi.fn().mockResolvedValue(undefined)
    renderTrail({ onStrategySave })

    fireEvent.click(screen.getByRole('button', { name: 'Edit strategy' }))
    fireEvent.change(screen.getByLabelText('memory rounds (days)'), {
      target: { value: '0,2,1' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Save as custom' }))

    expect(
      await screen.findByText(
        'Use 1-16 non-decreasing whole-day rounds from 0-365 in every row.',
      ),
    ).toBeTruthy()
    expect(onStrategySave).not.toHaveBeenCalled()
  })
})

describe('ReviewTrail strategy retry (#3227)', () => {
  const click = async (name: string) => {
    await act(async () => { fireEvent.click(screen.getByRole('button', { name })) })
  }

  it('keeps the draft when creation fails', async () => {
    renderTrail({ onStrategySave: vi.fn().mockResolvedValue(null) })
    await click('Edit strategy')
    fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'My plan' } })
    await click('Save as custom')
    expect(screen.getByLabelText('Name')).toHaveProperty('value', 'My plan')
  })

  it('retries binding without creating the same template again', async () => {
    const onStrategySave = vi.fn().mockResolvedValue('tpl-1')
    const onStrategyChange = vi.fn().mockResolvedValueOnce(false).mockResolvedValueOnce(true)
    renderTrail({ onStrategySave, onStrategyChange })
    await click('Edit strategy')
    await click('Save as custom')
    await click('Save')
    expect(onStrategySave).toHaveBeenCalledTimes(1)
    expect(onStrategyChange.mock.calls).toEqual([['tpl-1'], ['tpl-1']])
    expect(screen.queryByLabelText('Name')).toBeNull()
  })

  it('updates the existing draft after a failed bind and forgets it on close', async () => {
    const onStrategySave = vi.fn().mockResolvedValue('tpl-1')
    renderTrail({ onStrategySave, onStrategyChange: vi.fn().mockResolvedValue(false) })
    await click('Edit strategy')
    await click('Save as custom')
    fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'Edited' } })
    await click('Save')
    expect(onStrategySave).toHaveBeenLastCalledWith(expect.objectContaining({ name: 'Edited' }), 'tpl-1')
    await click('Close strategy editor')
    await click('Edit strategy')
    await click('Save as custom')
    expect(onStrategySave).toHaveBeenLastCalledWith(expect.anything(), undefined)
  })

  it('ignores a save that resolves after the editor reopens', async () => {
    let finish!: (id: string) => void
    const onStrategySave = vi.fn().mockReturnValueOnce(new Promise<string>(resolve => { finish = resolve }))
    const onStrategyChange = vi.fn()
    renderTrail({ onStrategySave, onStrategyChange })
    await click('Edit strategy')
    await click('Save as custom')
    await click('Close strategy editor')
    await click('Edit strategy')
    fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'New plan' } })
    await act(async () => { finish('tpl-old') })
    expect(onStrategyChange).not.toHaveBeenCalled()
    expect(screen.getByLabelText('Name')).toHaveProperty('value', 'New plan')
    await click('Save as custom')
    expect(onStrategySave).toHaveBeenLastCalledWith(expect.objectContaining({ name: 'New plan' }), undefined)
  })
})
