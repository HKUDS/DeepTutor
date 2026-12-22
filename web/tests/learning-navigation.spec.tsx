import { fireEvent, render, screen, within } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import { LearningNavigation } from '@/components/sidebar/LearningNavigation'
import OrganizedSessionList from '@/components/sessions/OrganizedSessionList'
import type { SessionSummary } from '@/lib/session-api'

vi.mock('next/navigation', () => ({ usePathname: () => '/learning', useSearchParams: () => new URLSearchParams() }))
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key, i18n: { language: 'en' } }) }))
vi.mock('@/components/learning/LearningCreateMenu', () => ({ LearningCreateMenu: () => <button>Create learning</button> }))
vi.mock('@/components/layout/AppShell', () => ({ useSidebarDrawer: () => null }))
const mastery = vi.hoisted(() => ({ topics: [] as unknown[] }))
const practice = vi.hoisted(() => ({
  rows: [
    { id: 1, question: 'Older material, recently studied', created_at: 100, updated_at: 900, content_workspace_id: 'physics' },
    { id: 2, question: 'Newly created material', created_at: 800, updated_at: 800, content_workspace_id: '' },
  ] as unknown[],
}))
vi.mock('@/hooks/useLearningIndex', () => ({ useLearningIndex: () => ({
  loading: false, failed: [], retry: vi.fn(), sources: {
    books: [], mastery: mastery.topics, reading: [], watching: [], practice: practice.rows,
  },
}) }))
beforeEach(() => {
  localStorage.clear()
  mastery.topics = []
  practice.rows = [
    { id: 1, question: 'Older material, recently studied', created_at: 100, updated_at: 900, content_workspace_id: 'physics' },
    { id: 2, question: 'Newly created material', created_at: 800, updated_at: 800, content_workspace_id: '' },
  ]
})

it('sorts by creation independently of activity and retains the preference', () => {
  const view = render(<LearningNavigation />)
  const records = () => within(screen.getByRole('region', { name: 'navigation.learningRecords' })).getAllByRole('link')
  expect(records()[0]).toHaveTextContent('Older material')
  fireEvent.click(screen.getByRole('button', { name: 'navigation.sortRecords' }))
  fireEvent.click(screen.getByRole('menuitemradio', { name: 'navigation.createdTime' }))
  expect(records()[0]).toHaveTextContent('Newly created material')
  expect(records()[1]).toHaveAttribute('href', '/learning/practice?question=1&dt_workspace=physics')
  view.unmount()
  render(<LearningNavigation />)
  expect(records()[0]).toHaveTextContent('Newly created material')
})

it('searches records without discarding the rest of the library', () => {
  render(<LearningNavigation />)
  fireEvent.click(screen.getByRole('button', { name: 'navigation.searchLearning' }))
  const input = screen.getByRole('searchbox', { name: 'navigation.searchLearning' })
  fireEvent.change(input, { target: { value: 'recently' } })
  const list = within(screen.getByRole('region', { name: 'navigation.learningRecords' }))
  expect(list.getAllByRole('link')).toHaveLength(1)
  expect(list.getByRole('link')).toHaveTextContent('Older material')
  fireEvent.keyDown(input, { key: 'Escape' })
  expect(list.getAllByRole('link')).toHaveLength(2)
})

it('labels listening history and filters it under language learning', () => {
  const listening: SessionSummary = {
    id: 'listening-1', session_id: 'listening-1', title: 'Bilibili · BV1PR',
    created_at: 1000, updated_at: 1000, message_count: 0, last_message: '',
    preferences: { listening_media: {
      provider: 'bilibili', video_id: 'BV1PR', page: 1, start_seconds: 0,
      original_url: 'https://www.bilibili.com/video/BV1PR/',
    } },
  }
  const onSelect = vi.fn()
  render(<LearningNavigation sessions={{
    rows: [listening],
    activeSessionId: null,
    render: rows => <OrganizedSessionList sessions={rows} activeSessionId={null}
      onSelect={onSelect} onRename={vi.fn()} onDelete={vi.fn()} onOrganize={vi.fn()} />,
  }} />)

  const row = screen.getByRole('button', { name: /languageLearning\.listening.*Bilibili/ })
  expect(row.querySelector('svg.lucide-headphones')).toBeInTheDocument()
  expect(within(row).getByText('Bilibili · BV1PR')).not.toHaveAttribute('aria-describedby')
  fireEvent.click(row)
  expect(onSelect).toHaveBeenCalledWith('listening-1')

  const filter = screen.getByRole('combobox', { name: 'Filter by type' })
  expect(within(filter).getByRole('option', { name: 'navigation.languageLearning' })).toHaveValue(
    'language'
  )
  fireEvent.change(filter, { target: { value: 'language' } })
  expect(screen.getByText('Bilibili · BV1PR')).toBeVisible()
  expect(screen.queryByText('Newly created material')).toBeNull()
  fireEvent.change(filter, { target: { value: 'practice' } })
  expect(screen.queryByText('Bilibili · BV1PR')).toBeNull()
  expect(screen.getByText('Newly created material')).toBeVisible()
  fireEvent.change(filter, { target: { value: 'all' } })

  fireEvent.click(screen.getByRole('button', { name: 'navigation.searchLearning' }))
  fireEvent.change(screen.getByRole('searchbox', { name: 'navigation.searchLearning' }), {
    target: { value: 'listening' },
  })
  expect(screen.getByText('Bilibili · BV1PR')).toBeVisible()
  expect(screen.queryByText('Newly created material')).toBeNull()
})

it('collapses one practice session into a row that expands to its questions', () => {
  practice.rows = [
    { id: 3, question: 'Q3', created_at: 1, updated_at: 30, session_id: 'set-1', session_title: 'Physics set', content_workspace_id: '' },
    { id: 2, question: 'Q2', created_at: 2, updated_at: 20, session_id: 'set-1', session_title: 'Physics set', content_workspace_id: '' },
    { id: 1, question: 'Loose question', created_at: 3, updated_at: 10, content_workspace_id: '' },
  ]
  render(<LearningNavigation />)
  const region = within(screen.getByRole('region', { name: 'navigation.learningRecords' }))
  // One row for the set, one for the entry without a session — the questions
  // themselves only appear once the set is opened.
  expect(region.getAllByRole('link').map(link => link.getAttribute('href'))).toEqual([
    '/learning/practice?dt_workspace=',
    '/learning/practice?question=1&dt_workspace=',
  ])
  expect(region.getAllByRole('link')[0]).toHaveTextContent('Physics set')
  expect(region.queryByText('Q3')).toBeNull()
  fireEvent.click(region.getByRole('button', { name: 'navigation.showPracticeQuestions' }))
  expect(region.getAllByRole('link').map(link => link.getAttribute('href'))).toEqual([
    '/learning/practice?dt_workspace=',
    '/learning/practice?question=3&dt_workspace=',
    '/learning/practice?question=2&dt_workspace=',
    '/learning/practice?question=1&dt_workspace=',
  ])
  expect(region.getByText('Q3')).toBeInTheDocument()
  fireEvent.click(region.getByRole('button', { name: 'navigation.hidePracticeQuestions' }))
  expect(region.queryByText('Q3')).toBeNull()
})

it('files a conversation under the record it was held in', () => {
  mastery.topics = [{
    path_id: 'p1', name: 'Vectors', updated_at: 50, content_workspace_id: '', reviews: [],
    metadata: { status: 'active', goal: 'Vectors', created_at: 10 },
    map: { counts: { total: 2, mastered: 1 } },
  }]
  const session = (id: string, title: string, updated: number, pathId = '') => ({
    session_id: id, title, created_at: updated, updated_at: updated, content_workspace_id: '',
    preferences: pathId ? { workspace_mode: 'mastery_path' as const, mastery_path_id: pathId } : { workspace_mode: 'mastery_path' as const, mastery_path_id: 'gone' },
  })
  const rows = [session('s1', 'Dot products', 990, 'p1'), session('s2', 'Old path chat', 20)]
  render(<LearningNavigation sessions={{
    rows: rows as never,
    activeSessionId: null,
    render: list => <ul>{list.map(row => <li key={row.session_id}>{row.title}</li>)}</ul>,
  }} />)
  const region = within(screen.getByRole('region', { name: 'navigation.learningRecords' }))
  // The path takes the time of its latest conversation and leads the list.
  expect(region.getAllByRole('link')[0]).toHaveTextContent('Vectors')
  expect(region.queryByText('Dot products')).toBeNull()
  // A conversation whose path is gone stands on its own.
  expect(region.getByText('Old path chat')).toBeInTheDocument()
  fireEvent.click(region.getByRole('button', { name: 'navigation.showRecordChats' }))
  expect(region.getByText('Dot products')).toBeInTheDocument()
  // Searching for a conversation finds it inside its record.
  fireEvent.click(region.getByRole('button', { name: 'navigation.hideRecordChats' }))
  fireEvent.click(screen.getByRole('button', { name: 'navigation.searchLearning' }))
  fireEvent.change(screen.getByRole('searchbox', { name: 'navigation.searchLearning' }), { target: { value: 'dot' } })
  expect(region.getByText('Dot products')).toBeInTheDocument()
  expect(region.queryByText('Old path chat')).toBeNull()
})
