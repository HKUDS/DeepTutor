import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { ModuleOutline } from '@/components/space/learning/ModuleOutline'
import { initI18n } from '@/i18n/init'
import { fetchObjectiveReport } from '@/lib/learning-api'
import { manualReport as report, manualTopic as topic } from './fixtures/mastery-manual'

vi.mock('@/lib/learning-api', () => ({ fetchObjectiveReport: vi.fn() }))
initI18n('en')

function show(
  options: {
    deferred?: boolean
    onDefer?: (objectiveId: string, note: string) => Promise<void>
    onOverride?: (objectiveId: string, mastered: boolean, note: string) => Promise<void>
    onResume?: (objectiveId: string, deferredAt: number) => Promise<void>
  } = {}
) {
  const onDefer = options.onDefer ?? vi.fn().mockResolvedValue(undefined)
  const onOverride = options.onOverride ?? vi.fn().mockResolvedValue(undefined)
  const onResume = options.onResume ?? vi.fn().mockResolvedValue(undefined)
  const outline = (deferred: boolean, revision: number) => {
    const snapshot = structuredClone(topic)
    snapshot.map.modules[0].knowledge_points[0].deferred = deferred
    return (
      <ModuleOutline
        topic={snapshot}
        revision={revision}
        selectedId="kp1"
        zh={false}
        onSelect={vi.fn()}
        onOverride={onOverride}
        onDefer={onDefer}
        onResume={onResume}
      />
    )
  }
  const view = render(outline(options.deferred ?? false, 1))
  const update = (deferred: boolean, revision: number) =>
    view.rerender(outline(deferred, revision))
  return { ...view, update, onDefer, onOverride, onResume }
}

beforeEach(() => {
  vi.mocked(fetchObjectiveReport).mockReset()
  vi.mocked(fetchObjectiveReport).mockResolvedValue(report)
})

describe('manual mastery and deferral', () => {
  it('requires explicit confirmation and explains that deferral gives no mastery credit', async () => {
    const actions = show()
    fireEvent.click(
      await screen.findByRole('button', { name: 'Skip this knowledge point for now' })
    )
    expect(screen.getByText(/Skipping does not count as mastery/)).toBeVisible()
    expect(actions.onDefer).not.toHaveBeenCalled()
    fireEvent.change(screen.getByLabelText('Optional note'), {
      target: { value: 'No question appeared' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Skip for now' }))
    await waitFor(() =>
      expect(actions.onDefer).toHaveBeenCalledExactlyOnceWith('kp1', 'No question appeared')
    )
    expect(actions.onOverride).not.toHaveBeenCalled()
  })

  it('lets the learner cancel without changing progress', async () => {
    const actions = show()
    fireEvent.click(
      await screen.findByRole('button', { name: 'Skip this knowledge point for now' })
    )
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(screen.queryByRole('button', { name: 'Skip for now' })).not.toBeInTheDocument()
    expect(actions.onDefer).not.toHaveBeenCalled()
    expect(actions.onOverride).not.toHaveBeenCalled()
  })

  it('keeps mastery confirmation separate from skipping', async () => {
    const actions = show()
    fireEvent.click(await screen.findByRole('button', { name: 'I already know this — advance' }))
    expect(screen.getByText(/Confirming mastery counts toward progress/)).toBeVisible()
    fireEvent.change(screen.getByLabelText('Optional note'), {
      target: { value: 'My wording was equivalent' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Confirm mastery' }))
    await waitFor(() =>
      expect(actions.onOverride).toHaveBeenCalledExactlyOnceWith(
        'kp1',
        true,
        'My wording was equivalent'
      )
    )
    expect(actions.onDefer).not.toHaveBeenCalled()
  })

  it('retains the reason on failure and allows retry without double submission', async () => {
    let reject!: (reason: Error) => void
    const onDefer = vi
      .fn()
      .mockImplementationOnce(
        () =>
          new Promise((_, fail) => {
            reject = fail
          })
      )
      .mockResolvedValue(undefined)
    show({ onDefer })
    fireEvent.click(
      await screen.findByRole('button', { name: 'Skip this knowledge point for now' })
    )
    fireEvent.change(screen.getByLabelText('Optional note'), {
      target: { value: 'Missing question' },
    })
    const confirm = screen.getByRole('button', { name: 'Skip for now' })
    fireEvent.click(confirm)
    expect(confirm).toBeDisabled()
    fireEvent.click(confirm)
    expect(onDefer).toHaveBeenCalledTimes(1)
    reject(new Error('Another update is in progress'))
    expect(await screen.findByRole('alert')).toHaveTextContent('Another update is in progress')
    expect(screen.getByLabelText('Optional note')).toHaveValue('Missing question')
    fireEvent.click(confirm)
    await waitFor(() => expect(onDefer).toHaveBeenCalledTimes(2))
  })

  it('labels a deferred objective without offering it as already mastered', async () => {
    show({ deferred: true })
    expect(await screen.findByText(/Skipping does not count as mastery/)).toBeVisible()
    expect(screen.getByText('Deferred for now')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Skip this knowledge point for now' })).toBeNull()
    expect(screen.getByRole('button', { name: 'I already know this — advance' })).toBeEnabled()
    expect(screen.queryByText('Confirmed by you')).toBeNull()
  })

  it('allows an existing learner confirmation to be withdrawn', async () => {
    vi.mocked(fetchObjectiveReport).mockResolvedValue({
      ...report,
      mastered: true,
      mastery_source: 'learner',
    })
    const actions = show()
    fireEvent.click(await screen.findByRole('button', { name: 'Return to assessment' }))
    await waitFor(() =>
      expect(actions.onOverride).toHaveBeenCalledExactlyOnceWith('kp1', false, '')
    )
    expect(actions.onDefer).not.toHaveBeenCalled()
  })

  it('shows the saved skip note and resumes exactly the deferral on screen', async () => {
    vi.mocked(fetchObjectiveReport).mockResolvedValue({
      ...report,
      deferred_note: 'After the exam',
      deferred_at: 1766812345.123456,
    })
    const actions = show({ deferred: true })
    const resume = await screen.findByRole('button', { name: 'Return to assessment' })
    expect(screen.getByText('After the exam')).toBeVisible()
    fireEvent.click(resume)
    fireEvent.click(resume)
    await waitFor(() =>
      expect(actions.onResume).toHaveBeenCalledExactlyOnceWith('kp1', 1766812345.123456)
    )
    expect(actions.onOverride).not.toHaveBeenCalled()
    expect(actions.onDefer).not.toHaveBeenCalled()
  })

  it('shows the note saved with a learner confirmation', async () => {
    vi.mocked(fetchObjectiveReport).mockResolvedValue({
      ...report,
      mastered: true,
      mastery_source: 'learner',
      override_note: 'Covered in class',
    })
    show()
    expect(await screen.findByText('Covered in class')).toBeVisible()
  })

  it('reports a refused resume and keeps the objective deferred', async () => {
    vi.mocked(fetchObjectiveReport).mockResolvedValue({ ...report, deferred_at: 1 })
    show({
      deferred: true,
      onResume: vi.fn().mockRejectedValue(new Error('This knowledge point was skipped again')),
    })
    const resume = await screen.findByRole('button', { name: 'Return to assessment' })
    fireEvent.click(resume)
    expect(await screen.findByRole('alert')).toHaveTextContent('skipped again')
    expect(screen.getByText('Deferred for now')).toBeInTheDocument()
    expect(resume).toBeEnabled()
  })

  it('hides an old note and resume action until the newer report arrives', async () => {
    vi.mocked(fetchObjectiveReport).mockResolvedValueOnce({
      ...report,
      deferred_note: 'First reason',
      deferred_at: 1,
    })
    const actions = show({ deferred: true })
    expect(await screen.findByText('First reason')).toBeVisible()

    let deliver!: (value: typeof report) => void
    vi.mocked(fetchObjectiveReport).mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          deliver = resolve
        })
    )
    actions.update(true, 2)
    expect(screen.queryByText('First reason')).toBeNull()
    expect(screen.queryByRole('button', { name: 'Return to assessment' })).toBeNull()

    deliver({ ...report, deferred_note: 'Second reason', deferred_at: 2 })
    fireEvent.click(await screen.findByRole('button', { name: 'Return to assessment' }))
    await waitFor(() => expect(actions.onResume).toHaveBeenCalledExactlyOnceWith('kp1', 2))
  })

  it('offers no resume action when an older server does not identify the deferral', async () => {
    show({ deferred: true })
    expect(
      await screen.findByRole('button', { name: 'I already know this — advance' })
    ).toBeEnabled()
    expect(screen.queryByRole('button', { name: 'Return to assessment' })).toBeNull()
  })
})
