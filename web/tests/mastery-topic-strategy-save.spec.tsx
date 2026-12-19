import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import MasteryTopicPage from '@/app/(shell)/(workspace)/learning/mastery/[pathId]/page'
import { initI18n } from '@/i18n/init'

const api = vi.hoisted(() => ({ create: vi.fn(), update: vi.fn(), bind: vi.fn(), list: vi.fn() }))
initI18n('en')
const next = { action: 'review', knowledge_point_name: 'Quadratics', session_id: '' }
const topic = {
  path_id: 'algebra',
  name: 'Algebra',
  metadata: { goal: 'Algebra' },
  sources: [],

  map: { counts: { total: 1, mastered: 1 }, modules: [] },
  session_count: 1,
  reviews: [],
}
vi.mock('next/navigation', () => ({
  useParams: () => ({ pathId: 'algebra' }),
  useRouter: () => ({}),
  usePathname: () => '/learning/mastery/algebra',
}))
vi.mock('@/lib/learning-api', async original => ({
  ...(await original<typeof import('@/lib/learning-api')>()),
  createMasteryReviewStrategy: api.create,
  updateMasteryReviewStrategy: api.update,
  bindMasteryReviewStrategy: api.bind,
  fetchMasteryTopic: async () => ({ ...topic, next }),
  fetchMasteryTopicSessions: async () => [],
  fetchMasteryReviewStrategies: api.list,
}))
vi.mock('@/hooks/useMasteryPathActivity', () => ({
  useMasteryPathActivity: () => ({ revision: 1, refresh: vi.fn() }),
}))
vi.mock('@/components/layout/instance-crumbs', () => ({ MasteryPathCrumb: () => null }))
vi.mock('@/components/space/learning/SessionCamp', () => ({ SessionCamp: () => null }))

beforeEach(() => {
  api.list.mockReset().mockResolvedValue({ strategies: [] })
  api.create.mockReset().mockImplementation(async input => ({ ...input, template_id: 'custom-1' }))
  api.update
    .mockReset()
    .mockImplementation(async (_id, input) => ({ ...input, template_id: 'custom-1' }))
  api.bind
    .mockReset()
    .mockRejectedValueOnce(new Error('Could not bind (409)'))
    .mockResolvedValue({
      ...topic,
      next,
      review_settings: { strategy: { template_id: 'custom-1' } },
    })
})

it.each([false, true])(
  'reuses the saved template after a binding failure (edit before retry: %s)',
  async edit => {
    render(<MasteryTopicPage />)
    fireEvent.click(await screen.findByRole('button', { name: 'Edit strategy' }))
    fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'My intervals' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save as custom' }))
    await waitFor(() => expect(api.bind).toHaveBeenCalledTimes(1))
    expect(await screen.findByRole('alert')).toHaveTextContent('Could not save review strategy')
    expect(screen.getByLabelText('Name')).toHaveValue('My intervals')
    if (edit)
      fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'Edited intervals' } })
    fireEvent.click(screen.getByRole('button', { name: /^(Save|Save as custom)$/ }))
    await waitFor(() => expect(screen.queryByLabelText('Name')).not.toBeInTheDocument())
    expect(
      screen.getByRole('option', { name: edit ? 'Edited intervals' : 'My intervals' })
    ).toBeInTheDocument()
    expect(api.create).toHaveBeenCalledTimes(1)
    expect(api.update).toHaveBeenCalledTimes(edit ? 1 : 0)
    if (edit)
      expect(api.update).toHaveBeenCalledWith(
        'custom-1',
        expect.objectContaining({ name: 'Edited intervals' })
      )
    expect(api.bind.mock.calls).toEqual([
      ['algebra', 'custom-1'],
      ['algebra', 'custom-1'],
    ])
  }
)

it('can bind and retry the saved template while a catalog refresh is unavailable', async () => {
  api.list.mockResolvedValueOnce({ strategies: [] }).mockReturnValue(new Promise(() => {}))
  render(<MasteryTopicPage />)
  fireEvent.click(await screen.findByRole('button', { name: 'Edit strategy' }))
  fireEvent.click(screen.getByRole('button', { name: 'Save as custom' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Could not save review strategy')
  fireEvent.click(screen.getByRole('button', { name: 'Save' }))
  await waitFor(() => expect(screen.queryByLabelText('Name')).not.toBeInTheDocument())
  expect(api.create).toHaveBeenCalledTimes(1)
  expect(api.bind.mock.calls).toEqual([
    ['algebra', 'custom-1'],
    ['algebra', 'custom-1'],
  ])
})
