import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import {
  ModuleCheckControls,
  ModuleCheckSession,
} from '@/components/space/learning/ModuleCheckPanel'
import { initI18n } from '@/i18n/init'
import type { MapModule, ModuleCheck } from '@/lib/learning-api'
import {
  changeModuleCheck,
  createModuleCheck,
  fetchModuleChecks,
} from '@/lib/mastery-module-checks'

const mocks = vi.hoisted(() => ({ push: vi.fn() }))
vi.mock('next/navigation', () => ({ useRouter: () => ({ push: mocks.push }) }))
vi.mock('@/lib/mastery-module-checks', () => ({
  changeModuleCheck: vi.fn(),
  createModuleCheck: vi.fn(),
  fetchModuleChecks: vi.fn(),
}))
initI18n('en')

const learnedModule = {
  id: 'm',
  name: 'Database tasks',
  mastered: 2,
  total: 2,
  knowledge_points: [
    { id: 'q', name: 'Queries' },
    { id: 't', name: 'Transactions' },
  ],
} as MapModule

const check: ModuleCheck = {
  run_id: 'run',
  module_id: 'm',
  module_name: 'Database tasks',
  session_id: 'session',
  status: 'in_progress',
  full_scope: true,
  path_revision: 2,
  created_at: 100,
  checked: 1,
  total: 2,
  independent_correct: 1,
  qualitative_correct: 0,
  has_pending_question: false,
  criteria: [
    {
      criterion_id: 'one',
      knowledge_point_id: 'q',
      name: 'Queries',
      kind: 'quiz',
      visual_task: '',
      result: 'independent_correct',
      question_ids: ['question'],
      evidence_ids: [],
    },
    {
      criterion_id: 'two',
      knowledge_point_id: 't',
      name: 'Transactions',
      kind: 'quiz',
      visual_task: '',
      result: 'unchecked',
      question_ids: [],
      evidence_ids: [],
    },
  ],
}

beforeEach(() => vi.clearAllMocks())

it('offers an optional check for a learned module and opens the bound review session with the selected scope', async () => {
  vi.mocked(fetchModuleChecks).mockResolvedValue({ checks: [], total: 0 })
  vi.mocked(createModuleCheck).mockResolvedValue(check)
  const view = render(
    <ModuleCheckControls pathId="p" module={{ ...learnedModule, mastered: 1 }} onSelect={vi.fn()} />
  )
  expect(screen.queryByRole('button', { name: 'Module application check' })).toBeNull()
  view.rerender(<ModuleCheckControls pathId="p" module={learnedModule} onSelect={vi.fn()} />)
  fireEvent.click(screen.getByRole('button', { name: 'Module application check' }))
  await waitFor(() => expect(screen.getByRole('button', { name: 'Start' })).toBeEnabled())
  fireEvent.click(screen.getByRole('checkbox', { name: 'Transactions' }))
  fireEvent.click(screen.getByRole('button', { name: 'Start' }))
  await waitFor(() =>
    expect(mocks.push).toHaveBeenCalledWith(expect.stringContaining('/mastery/p/sessions/session'))
  )
  expect(createModuleCheck).toHaveBeenCalledWith('p', 'm', expect.any(String), ['q'])
})

it('restores native results and refuses to finish while a question is pending', async () => {
  vi.mocked(fetchModuleChecks).mockResolvedValue({
    checks: [{ ...check, has_pending_question: true }],
    total: 1,
  })
  const continueCheck = vi.fn()
  render(
    <ModuleCheckSession
      pathId="p"
      sessionId="session"
      revision={2}
      disabled={false}
      onContinue={continueCheck}
    />
  )
  expect(await screen.findByText('Module application check · Database tasks')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Finish check' })).toBeDisabled()
  fireEvent.click(screen.getByRole('button', { name: 'Continue' }))
  expect(continueCheck).toHaveBeenCalledWith('Continue the module application check.')
  expect(changeModuleCheck).not.toHaveBeenCalled()
})

it('finishes a check without replacing its result rows', async () => {
  vi.mocked(fetchModuleChecks).mockResolvedValue({ checks: [check], total: 1 })
  vi.mocked(changeModuleCheck).mockResolvedValue({ ...check, status: 'finished' })
  const openChange = vi.fn()
  render(
    <ModuleCheckSession
      pathId="p"
      sessionId="session"
      revision={2}
      disabled={false}
      onContinue={vi.fn()}
      onOpenChange={openChange}
    />
  )
  fireEvent.click(await screen.findByRole('button', { name: 'Finish check' }))
  await waitFor(() => expect(screen.queryByRole('button', { name: 'Finish check' })).toBeNull())
  expect(changeModuleCheck).toHaveBeenCalledWith('p', 'run', 'finish')
  expect(screen.getByText(/1\/2 checks completed/)).toBeInTheDocument()
  // The conversation is reserved while the check is open and released with it.
  expect(openChange.mock.calls).toEqual([
    ['session', true],
    ['session', false],
  ])
})

it.each([
  ['paused', true],
  ['cancelled', false],
  ['stale', false],
] as const)('reports whether a %s check still reserves its conversation', async (status, open) => {
  vi.mocked(fetchModuleChecks).mockResolvedValue({ checks: [{ ...check, status }], total: 1 })
  const openChange = vi.fn()
  render(
    <ModuleCheckSession
      pathId="p"
      sessionId="session"
      revision={2}
      disabled={false}
      onContinue={vi.fn()}
      onOpenChange={openChange}
    />
  )
  await waitFor(() => expect(openChange).toHaveBeenCalledWith('session', open))
})
