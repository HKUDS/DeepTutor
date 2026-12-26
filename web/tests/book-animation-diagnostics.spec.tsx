import { fireEvent, render, screen } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import AnimationDiagnostics from '@/app/(shell)/(workspace)/learning/books/components/blocks/AnimationDiagnostics'
import { reduceAnimationProgress, repairDetails, repairFailure } from '@/lib/book-animation'
import type { Block } from '@/lib/book-types'

vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }))

const event = (run_id: string, state = 'repairing', block_id = 'b') => ({
  type: 'progress',
  metadata: {
    kind: 'animation_progress',
    run_id,
    state,
    block_id,
    page_id: 'p',
    attempt: 2,
    output_chars: 0,
    reasoning_chars: 67,
  },
})
const failure = {
  cause: undefined,
  timeout: true,
  retryable: true,
  data: {
    stage: 'code_repair',
    model: 'org/repair-model',
    attempt: 1,
    timeout_seconds: 180,
    trigger: 'Layout check failed (2 issues).',
    raw: 'private text',
    finish_reason: 'private text',
  },
}

it('isolates repairs by block and run, including a late finish and stream reset', () => {
  const active = [
    event('old'),
    event('other', 'rendering', 'c'),
    event('new'),
    event('old', 'finished'),
  ].reduce(reduceAnimationProgress, [])
  expect(active.map(item => item.run_id)).toEqual(['other', 'new'])
  expect(reduceAnimationProgress(active, event('new', 'finished'))).toHaveLength(1)
  expect(reduceAnimationProgress(active, { type: '__reset' })).toEqual([])
})

it('shows the active request instead of offering to retry an old error', () => {
  const progress = reduceAnimationProgress([], event('new'))[0]
  render(<AnimationDiagnostics progress={progress} failure={failure} onRetry={vi.fn()} />)
  expect(screen.getByRole('status')).toHaveTextContent('Repairing animation code')
  expect(screen.getByText('67')).toBeVisible()
  expect(screen.getByText('0')).toBeVisible()
  expect(screen.queryByText('Retry')).toBeNull()
  expect(screen.queryByText(/exceeded/)).toBeNull()
  expect(screen.queryByText('org/repair-model')).toBeNull()
})

it('copies only known diagnostic values and offers the timeout shortcut and retry', async () => {
  const writeText = vi.fn().mockResolvedValue(undefined)
  const retry = vi.fn()
  Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true })
  try {
    render(<AnimationDiagnostics failure={failure} onRetry={retry} />)
    expect(screen.getByRole('link')).toHaveAttribute(
      'href',
      '/settings/capabilities?focus=repair-timeout'
    )
    expect(screen.queryByText('Reasoning characters')).toBeNull()
    expect(screen.getByText(/Layout check failed \(2\)/)).toBeVisible()
    fireEvent.click(screen.getByText('Diagnostics'))
    fireEvent.click(screen.getByText('Copy diagnostics'))
    expect(await screen.findByText('Copied')).toBeInTheDocument()
    expect(JSON.parse(writeText.mock.calls[0][0])).toEqual({
      cause: 'local_deadline',
      stage: 'code_repair',
      model: 'org/repair-model',
      attempt: 1,
      timeout_seconds: 180,
      trigger: 'Layout check failed (2 issues).',
    })
    fireEvent.click(screen.getByText('Retry'))
    expect(retry).toHaveBeenCalledOnce()
  } finally {
    Reflect.deleteProperty(navigator, 'clipboard')
  }
})

it('preserves the legacy error UI and does not classify every repair as a deadline', () => {
  const block: Block = {
    id: 'b',
    title: '',
    params: {},
    payload: {},
    source_anchors: [],
    error: '',
    created_at: 1,
    updated_at: 2,
    type: 'animation',
    status: 'error',
    metadata: { failure: { kind: 'timeout' } },
  }
  expect(repairFailure(block)).toBeUndefined()
  block.metadata.failure = { kind: 'provider_error', diagnostics: failure.data, retryable: false }
  render(<AnimationDiagnostics failure={repairFailure(block)} onRetry={vi.fn()} />)
  expect(screen.getByText('Animation code repair failed.')).toBeInTheDocument()
  expect(screen.getByText(/The provider returned an error/)).toBeVisible()
  expect(screen.queryByRole('link')).toBeNull()
  expect(screen.queryByText('Retry')).toBeNull()
  expect(
    JSON.stringify(
      repairDetails({
        model: 'https://example.org',
        trigger: 'private',
        output_chars: -1,
        last_activity: Infinity,
      })
    )
  ).toEqual('{"stage":"code_repair"}')
})

it('distinguishes a provider rate limit from a local deadline and does not display raw errors', () => {
  const block = {
    type: 'animation',
    status: 'error',
    metadata: {
      failure: {
        kind: 'rate_limit',
        message: 'private',
        diagnostics: { stage: 'code_repair', cause: 'rate_limit' },
      },
    },
  } as const
  render(<AnimationDiagnostics failure={repairFailure(block)} />)
  expect(screen.getByText(/rate-limiting/)).toBeVisible()
  expect(screen.queryByText(/private|exceeded/)).toBeNull()
})

it('keeps unclassified repair errors on the existing error path', () => {
  expect(
    repairFailure({
      type: 'animation',
      status: 'error',
      metadata: {
        failure: {
          kind: 'generator_error',
          message: 'Context limit exceeded',
          diagnostics: { stage: 'code_repair', cause: 'unknown' },
        },
      },
    })
  ).toBeUndefined()
})
