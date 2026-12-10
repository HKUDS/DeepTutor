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
  const submit = async (name: string, count = 1) => {
    const button = screen.getByRole('button', { name })
    await act(async () => {
      for (let i = 0; i < count; i += 1) {
        fireEvent.click(
          // Re-query: earlier successes close the editor between saves.
          screen.queryByRole('button', { name }) ?? button,
        )
      }
    })
  }

  it('keeps the editor open with the learner input when the save fails', async () => {
    const onStrategySave = vi
      .fn()
      .mockResolvedValueOnce({ ok: false, template_id: 'tpl-1', message: 'bind failed' })
      .mockResolvedValueOnce({ ok: false, message: 'create failed' })
    renderTrail({ onStrategySave })

    fireEvent.click(screen.getByRole('button', { name: 'Edit strategy' }))
    fireEvent.change(screen.getByLabelText('Name'), {
      target: { value: 'My plan' },
    })
    await submit('Save as custom')

    // Bind failed: the editor stays open, the input is preserved and the
    // failure is visible inside the editor.
    expect(await screen.findByText('bind failed')).toBeTruthy()
    expect(screen.getByLabelText('Name')).toHaveProperty('value', 'My plan')
    expect(
      screen.getByRole('button', { name: 'Save as custom' }),
    ).toBeTruthy()

    // A second failing save does not close the editor either.
    await submit('Save as custom')
    expect(await screen.findByText('create failed')).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Save as custom' })).toBeTruthy()
  })

  it('retries with the created template id instead of creating a duplicate', async () => {
    const onStrategySave = vi
      .fn()
      .mockResolvedValueOnce({ ok: false, template_id: 'tpl-1', message: 'bind failed' })
      .mockResolvedValueOnce({ ok: true })
    renderTrail({ onStrategySave })

    fireEvent.click(screen.getByRole('button', { name: 'Edit strategy' }))
    await submit('Save as custom')
    await screen.findByText('bind failed')

    await submit('Save as custom')

    // The second save carries the template id created by the first attempt.
    expect(onStrategySave).toHaveBeenNthCalledWith(
      2,
      expect.objectContaining({ name: 'Default copy' }),
      'tpl-1',
    )
    // Success closes the editor.
    expect(await screen.findByText('No custom strategies yet')).toBeTruthy()
    expect(
      screen.queryByRole('button', { name: 'Save as custom' }),
    ).toBeNull()
  })

  it('ignores a stale save that resolves after the editor reopens (#3262)', async () => {
    let resolveFirst: (outcome: { ok: boolean; template_id?: string; message?: string }) => void;
    const onStrategySave = vi
      .fn()
      .mockImplementationOnce(
        () =>
          new Promise((resolve) => {
            resolveFirst = resolve as typeof resolveFirst;
          }),
      )
      .mockResolvedValueOnce({ ok: true });
    renderTrail({ onStrategySave });

    fireEvent.click(screen.getByRole('button', { name: 'Edit strategy' }));
    fireEvent.change(screen.getByLabelText('Name'), {
      target: { value: 'Old plan' },
    });
    await submit('Save as custom');

    // While the first save is still unresolved, close and reopen the editor
    // and retype the plan under a new name.
    fireEvent.click(screen.getByRole('button', { name: 'Close strategy editor' }));
    fireEvent.click(screen.getByRole('button', { name: 'Edit strategy' }));
    fireEvent.change(screen.getByLabelText('Name'), {
      target: { value: 'New plan' },
    });

    // The first save now fails with the template it already created.
    await act(async () => {
      resolveFirst!({ ok: false, template_id: 'tpl-old', message: 'bind failed' });
    });

    // The stale failure must not surface in the reopened editor.
    expect(screen.queryByText('bind failed')).toBeNull();
    expect(screen.getByLabelText('Name')).toHaveProperty('value', 'New plan');

    // Saving the new input creates a fresh template instead of adopting the
    // template the discarded attempt created.
    await submit('Save as custom');
    expect(onStrategySave).toHaveBeenLastCalledWith(
      expect.objectContaining({ name: 'New plan' }),
      undefined,
    );
  });

  it('bounds the created template only until the editor is toggled', async () => {
    const onStrategySave = vi
      .fn()
      .mockResolvedValueOnce({ ok: false, template_id: 'tpl-1', message: 'bind failed' })
      .mockResolvedValue({ ok: true })
    renderTrail({ onStrategySave })

    fireEvent.click(screen.getByRole('button', { name: 'Edit strategy' }))
    await submit('Save as custom')
    await screen.findByText('bind failed')

    // Close and reopen the editor: the stale template binding is forgotten.
    fireEvent.click(screen.getByRole('button', { name: 'Close strategy editor' }))
    fireEvent.click(screen.getByRole('button', { name: 'Edit strategy' }))
    await submit('Save as custom')

    expect(onStrategySave).toHaveBeenLastCalledWith(
      expect.objectContaining({ name: 'Default copy' }),
      undefined,
    )
  })
})
