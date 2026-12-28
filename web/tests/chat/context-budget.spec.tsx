import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import ContextBudgetChip from '@/components/chat/home/ContextBudgetChip'
import {
  createBudgetDraft,
  estimateAttachments,
  estimateDraftTokens,
  projectBudget,
  type ContextBudget,
} from '@/features/chat/model/context-budget'
import {
  invalidateLLMOptionsCache,
  listLLMOptions,
  readLastKnownLLMOptions,
  subscribeLLMOptionsInvalidation,
  type LLMOption,
} from '@/lib/llm-options'

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, options?: Record<string, string>) =>
      key === 'contextBudget.usage'
        ? [options?.used, options?.total, options?.percent].join('/')
        : key,
  }),
}))

const budget: ContextBudget = {
  model: 'first',
  window: 128000,
  planned_window: 10000,
  window_source: 'global',
  used_tokens: 1800,
  input_tokens: 2000,
  output_target: 3000,
  reserved_output_tokens: 3000,
  safety_margin_tokens: 1000,
  available_tokens: 4000,
  free_tokens: 126200,
  calibrated: true,
  task_state: 'Compacted one tool batch.',
  segments: [{ key: 'messages', tokens: 1800 }],
}
const option: LLMOption = {
  model: 'second',
  model_id: 'two',
  model_name: 'Two',
  profile_id: 'profile',
  profile_name: 'Profile',
  provider: 'provider',
  is_active_default: false,
  context_window: 100000,
  effective_context_window: 4000,
  context_window_source: 'known_model',
  output_target: 2000,
}

const branch = {
  workspaceId: 'course',
  sessionId: 'chat/1',
  leafMessageId: 'leaf+a',
  language: 'zh',
}
const selection = { model_id: 'two', profile_id: 'profile' }
const summary = {
  compacted: true,
  previous_history_tokens: 1500,
  history_tokens: 500,
  summary: 'Reviewed integrals',
  retained_messages: 2,
  summarized_messages: 6,
}

afterEach(() => {
  vi.unstubAllGlobals()
})

it('presents the planned window, provider-calibrated input, reserves and previous measurements separately', () => {
  render(<ContextBudgetChip budget={budget} />)
  fireEvent.click(screen.getByRole('button'))
  expect(screen.getByText('2k/10,000/20%')).toBeInTheDocument()
  expect(screen.getByText('4k')).toBeInTheDocument()
  expect(screen.getByText('contextBudget.shared')).toBeInTheDocument()
  expect(screen.getByText('contextBudget.reservedOutput').parentElement).toHaveTextContent('3k')
  expect(screen.getByText('contextBudget.safetyMargin').parentElement).toHaveTextContent('1k')
  expect(screen.getByText('contextBudget.lastRequest', { exact: false })).toBeInTheDocument()
  expect(screen.getByText('Compacted one tool batch.')).toBeInTheDocument()
  expect(screen.queryByText('contextBudget.compact')).not.toBeInTheDocument()
})

it('tracks draft edits and smaller model limits locally without modifying the measured turn', () => {
  const draft = createBudgetDraft()
  const network = vi.fn()
  vi.stubGlobal('fetch', network)
  const view = render(<ContextBudgetChip draft={draft} budget={budget} />)
  fireEvent.click(screen.getByRole('button'))
  act(() => draft.update('习'.repeat(1000)))
  expect(screen.getByText('3k/10,000/30%')).toBeInTheDocument()
  expect(screen.getByText('contextBudget.estimated')).toBeInTheDocument()
  view.rerender(<ContextBudgetChip draft={draft} model={option} budget={budget} />)
  expect(screen.getByText('3k/4,000/75%')).toBeInTheDocument()
  expect(screen.getByText('contextBudget.tight')).toBeInTheDocument()
  expect(screen.getByText(/contextBudget.limited/)).toBeInTheDocument()
  expect(screen.getByText('contextBudget.reservedOutput').parentElement).toHaveTextContent('600')
  expect(screen.getByText('contextBudget.freeSpace').parentElement).toHaveTextContent('0%')
  expect(screen.getByText(/contextBudget.lastRequest/)).toHaveTextContent('2k / 10k')
  act(() => draft.update(''))
  expect(screen.getByText('2k/4,000/50%')).toBeInTheDocument()
  expect(network).not.toHaveBeenCalled()
  expect(budget.input_tokens).toBe(2000)
})

it('handles large pastes, images, legacy measurements and oversize drafts', () => {
  expect(estimateDraftTokens('x'.repeat(100000))).toBe(25000)
  expect(estimateAttachments([{ type: 'image' }, { type: 'quote', text: '你好' }])).toBe(4098)
  expect(
    projectBudget({ window: 500, used_tokens: 300, free_tokens: 200, segments: [] }, null, 0)
  ).toMatchObject({ available: 200, input: 300, window: 500 })
  expect(projectBudget(budget, option, 50000)).toMatchObject({
    available: 0,
    reserved: 0,
    constrained: true,
  })
})

it('reads the selected branch on demand and compacts it with the current model, updating the estimate', async () => {
  const network = vi
    .fn()
    .mockResolvedValueOnce(Response.json({ ...summary, compacted: false, summary: '' }))
    .mockResolvedValueOnce(Response.json(summary))
  vi.stubGlobal('fetch', network)
  render(<ContextBudgetChip budget={budget} branch={branch} selection={selection} />)
  fireEvent.click(screen.getByRole('button'))
  expect(network).not.toHaveBeenCalled()
  fireEvent.click(
    within(screen.getByRole('dialog')).getByRole('button', {
      name: 'contextBudget.viewSummary',
    })
  )
  await screen.findByText('contextBudget.noSummary')
  expect(network.mock.calls[0][0]).toBe(
    '/api/sessions/chat%2F1/context-summary?leaf_message_id=leaf%2Ba&dt_workspace=course'
  )
  fireEvent.click(screen.getByText('contextBudget.compact'))
  await screen.findByText(summary.summary)
  expect(screen.getByText('1k/10,000/10%')).toBeInTheDocument()
  expect(network.mock.calls[1][0]).toBe('/api/sessions/chat%2F1/compact?dt_workspace=course')
  expect(network.mock.calls[1][1].method).toBe('POST')
  expect(JSON.parse(network.mock.calls[1][1].body)).toEqual({
    leaf_message_id: 'leaf+a',
    language: 'zh',
    llm_selection: { ...selection, reasoning_effort: null },
  })
})

it('prevents overlapping writes and preserves the previous measurement on conflicts', async () => {
  const network = vi
    .fn()
    .mockResolvedValueOnce(Response.json({ detail: 'busy' }, { status: 409 }))
    .mockResolvedValueOnce(Response.json({ ...summary, compacted: false }))
  vi.stubGlobal('fetch', network)
  const view = render(<ContextBudgetChip budget={budget} branch={branch} busy />)
  fireEvent.click(screen.getByRole('button'))
  expect(screen.getByText('contextBudget.compact')).toBeDisabled()
  view.rerender(<ContextBudgetChip budget={budget} branch={branch} />)
  fireEvent.click(screen.getByText('contextBudget.compact'))
  expect(screen.getByText('contextBudget.compacting')).toBeDisabled()
  expect(await screen.findByRole('alert')).toHaveTextContent('contextBudget.busy')
  fireEvent.click(screen.getByText('contextBudget.compact'))
  await screen.findByText('contextBudget.unchanged')
  expect(screen.getByText('2k/10,000/20%')).toBeInTheDocument()
})

it("drops a previous branch's summary when navigating between conversations", () => {
  const network = vi.fn().mockImplementation(() => new Promise(() => {}))
  vi.stubGlobal('fetch', network)
  const view = render(<ContextBudgetChip key="old" budget={budget} branch={branch} />)
  fireEvent.click(screen.getByRole('button'))
  fireEvent.click(
    within(screen.getByRole('dialog')).getByRole('button', {
      name: 'contextBudget.viewSummary',
    })
  )
  view.rerender(
    <ContextBudgetChip key="new" budget={budget} branch={{ ...branch, leafMessageId: 33 }} />
  )
  expect(network.mock.calls[0][1].signal.aborted).toBe(true)
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
})

it('uses the shared harness size for opaque deployments even when the legacy estimate is smaller', () => {
  const selected: LLMOption = {
    ...option,
    context_window: 16_384,
    effective_context_window: 131_072,
    context_window_source: 'global',
    output_target: 8000,
  }
  expect(projectBudget(budget, selected, 200)).toMatchObject({
    source: 'global',
    window: 131_072,
    margin: 13_108,
    input: 2200,
    reserved: 8000,
    available: 107_764,
  })
  expect(projectBudget(budget, selected, 200, -10000).input).toBe(200)
})

it('refreshes a mounted chat after Apply and shares the updated window with a new chat', async () => {
  const current = { ...option, model: budget.model!, effective_context_window: 10000 }
  const changed = { ...current, effective_context_window: 5000, context_window_source: 'global' }
  const network = vi
    .fn()
    .mockResolvedValueOnce(Response.json({ options: [current] }))
    .mockResolvedValueOnce(Response.json({ options: [changed] }))
  vi.stubGlobal('fetch', network)
  invalidateLLMOptionsCache()
  const initial = await listLLMOptions()
  const view = render(<ContextBudgetChip model={initial.options[0]} budget={budget} />)
  fireEvent.click(screen.getByRole('button'))
  expect(screen.getByText('2k/10,000/20%')).toBeInTheDocument()
  let pending: ReturnType<typeof listLLMOptions> | undefined
  const unsubscribe = subscribeLLMOptionsInvalidation(() => {
    pending = listLLMOptions()
  })
  try {
    invalidateLLMOptionsCache()
    const updated = await pending
    view.rerender(<ContextBudgetChip model={updated?.options[0]} budget={budget} />)
    expect(screen.getByText('2k/5,000/40%')).toBeInTheDocument()
    expect(screen.getByText(/contextBudget.lastRequest/)).toHaveTextContent('2k / 10k')
    expect((await listLLMOptions()).options[0].effective_context_window).toBe(5000)
    expect(network).toHaveBeenCalledTimes(2)
  } finally {
    unsubscribe()
    invalidateLLMOptionsCache()
  }
})

it('does not let a late pre-save catalog overwrite a newer window', async () => {
  let resolveOld!: (response: Response) => void
  const network = vi
    .fn()
    .mockImplementationOnce(
      () =>
        new Promise<Response>((resolve) => {
          resolveOld = resolve
        })
    )
    .mockResolvedValueOnce(Response.json({ options: [option] }))
  vi.stubGlobal('fetch', network)
  invalidateLLMOptionsCache()
  const older = listLLMOptions()
  invalidateLLMOptionsCache()
  expect(network.mock.calls[0][1].signal.aborted).toBe(true)
  const fresh = await listLLMOptions()
  resolveOld(Response.json({ options: [{ ...option, effective_context_window: 10000 }] }))
  expect(await older).toEqual(fresh)
  expect(readLastKnownLLMOptions()).toEqual([option])
  expect(network).toHaveBeenCalledTimes(2)
  invalidateLLMOptionsCache()
})

it('previews only drafts and attachments before a first result, without claiming previous usage', () => {
  const draft = createBudgetDraft()
  const network = vi.fn()
  vi.stubGlobal('fetch', network)
  const view = render(<ContextBudgetChip budget={null} draft={draft} model={option} />)
  expect(screen.queryByRole('button')).toBeNull()
  act(() => draft.update('字'.repeat(1000)))
  fireEvent.click(screen.getByRole('button'))
  expect(screen.getByText('1k/4,000/25%')).toBeInTheDocument()
  expect(screen.getByText('contextBudget.draftOnly')).toBeInTheDocument()
  expect(screen.getByText('contextBudget.estimated')).toBeInTheDocument()
  expect(screen.queryByText('contextBudget.reported')).toBeNull()
  expect(screen.queryByText(/contextBudget.lastRequest/)).toBeNull()
  expect(screen.getByText('contextBudget.freeSpace').parentElement).toHaveTextContent('600')
  view.rerender(
    <ContextBudgetChip
      budget={null}
      draft={draft}
      model={{ ...option, effective_context_window: 8000 }}
      attachmentTokens={1000}
    />
  )
  expect(screen.getByText('2k/8,000/25%')).toBeInTheDocument()
  act(() => draft.update(''))
  expect(screen.getByText('1k/8,000/13%')).toBeInTheDocument()
  view.rerender(<ContextBudgetChip budget={null} draft={draft} model={option} />)
  expect(screen.queryByRole('button')).toBeNull()
  expect(network).not.toHaveBeenCalled()
})

it('requires an effective agent window before previewing a first draft', () => {
  const draft = createBudgetDraft()
  draft.update('hello')
  const view = render(<ContextBudgetChip budget={null} draft={draft} />)
  expect(screen.queryByRole('button')).toBeNull()
  for (const effective_context_window of [0, -1, undefined, NaN]) {
    view.rerender(
      <ContextBudgetChip
        budget={null}
        draft={draft}
        model={{ ...option, effective_context_window }}
      />
    )
    expect(screen.queryByRole('button')).toBeNull()
  }
})

it('keeps summary actions available on reloaded branches without claiming zero usage', async () => {
  const network = vi.fn().mockResolvedValueOnce(Response.json({ ...summary, compacted: false }))
  vi.stubGlobal('fetch', network)
  const view = render(<ContextBudgetChip budget={null} branch={branch} />)
  fireEvent.click(screen.getByRole('button', { name: 'contextBudget.viewSummary' }))
  expect(screen.queryByText(/%/)).toBeNull()
  expect(screen.queryByText(/contextBudget.lastRequest/)).toBeNull()
  expect(screen.getByText('contextBudget.compact')).toBeEnabled()
  fireEvent.click(
    within(screen.getByRole('dialog')).getByRole('button', {
      name: 'contextBudget.viewSummary',
    })
  )
  await screen.findByText(summary.summary)
  view.rerender(<ContextBudgetChip budget={null} model={option} branch={branch} />)
  expect(screen.queryByText(/%/)).toBeNull()
  expect(screen.getByText(summary.summary)).toBeInTheDocument()
  expect(network).toHaveBeenCalledTimes(1)
})
