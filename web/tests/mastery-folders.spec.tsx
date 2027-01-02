import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import type { ComponentProps } from 'react'
import { beforeEach, describe, expect, it, vi, type Mock } from 'vitest'

import { initI18n } from '@/i18n/init'
import { MasteryRequestError, type MasteryFolder, type MasteryTopic } from '@/lib/learning-api'
import { groupByFolder } from '@/lib/mastery-folders'
import { TopicAtlas } from '@/components/space/learning/TopicAtlas'
import { CreateTopicWizard } from '@/components/space/learning/CreateTopicWizard'
import MasteryPathPage from '@/app/(shell)/(workspace)/learning/mastery/page'
import { learningLibrary } from '@/lib/learning-library'
import MasteryTopicPage from '@/app/(shell)/(workspace)/learning/mastery/[pathId]/page'

initI18n('en')

const api = vi.hoisted(() => ({
  setMasteryTopicPinned: vi.fn(),
  createMasteryFolder: vi.fn(),
  renameMasteryFolder: vi.fn(),
  deleteMasteryFolder: vi.fn(),
  setMasteryTopicFolders: vi.fn(),
  fetchMasteryFolders: vi.fn(),
  createMasteryTopic: vi.fn(),
  setMasteryTopicArchived: vi.fn(),
  updateMasteryReviewSettings: vi.fn(),
}))

vi.mock('@/lib/learning-api', async original => ({
  ...(await original<typeof import('@/lib/learning-api')>()),
  ...api,
  fetchMasteryTopic: async () => detailTopic,
  fetchMasteryTopicSessions: async () => [],
  fetchMasteryReviewStrategies: async () => ({ strategies: [] }),
}))
vi.mock('@/lib/learning-library', async original => ({
  ...(await original<typeof import('@/lib/learning-library')>()),
  learningLibrary: vi.fn(),
}))
vi.mock('next/navigation', () => ({
  useParams: () => ({ pathId: 'algebra' }),
  useRouter: vi.fn().mockReturnValue({ push: vi.fn(), replace: vi.fn() }),
  usePathname: () => '/learning/mastery',
  useSearchParams: () => new URLSearchParams(),
}))
vi.mock('@/hooks/useMasteryPathActivity', () => ({
  useMasteryPathActivity: () => ({ revision: 1, refresh: vi.fn() }),
}))
vi.mock('@/components/layout/instance-crumbs', () => ({ MasteryPathCrumb: () => null }))
vi.mock('@/components/space/learning/SessionCamp', () => ({ SessionCamp: () => null }))
vi.mock('@/components/chat/home/ModelSelector', () => ({ default: () => null }))
vi.mock('@/hooks/useLLMOptions', () => ({
  useLLMOptions: () => ({
    options: [],
    activeDefault: null,
    loading: false,
    error: null,
    refresh: vi.fn(),
  }),
}))
vi.mock('@/hooks/useTopicSourceLibrary', async original => ({
  ...(await original<typeof import('@/hooks/useTopicSourceLibrary')>()),
  useTopicSourceLibrary: () => ({
    library: {
      books: [],
      notebooks: [],
      knowledgeBases: [],
      chats: [],
      questionSets: [],
      drafts: [],
      partners: [],
      failures: [],
    },
    loading: false,
    candidates: [],
    childLists: {},
    loadChildren: vi.fn(),
  }),
}))

function folder(id: string, name: string, count = 0): MasteryFolder {
  return { folder_id: id, name, created_at: 1, updated_at: 1, path_count: count }
}

function topic(id: string, name: string, folderId = ''): MasteryTopic {
  return {
    path_id: id,
    name,
    updated_at: 50,
    reviews: [],
    sources: [],
    path_revision: 3,
    learner_profile: null,
    session_count: 0,
    metadata: {
      path_id: id,
      status: 'active',
      goal: name,
      created_at: 10,
      updated_at: 50,
      description: '',
      emoji: '',
      map_seed: 1,
      folder_id: folderId,
    },
    map: {
      name,
      counts: { total: 2, mastered: 1, learning: 1, new: 0 },
      modules: [],
      due_reviews: 0,
      complete: false,
    },
  } as unknown as MasteryTopic
}

const detailTopic = {
  ...topic('algebra', 'Algebra', 'f-math'),
  next: { action: 'study', knowledge_point_name: 'Quadratics', session_id: '' },
  map: { counts: { total: 1, mastered: 0 }, modules: [] },
}

const folders = [folder('f-math', 'Math', 1), folder('f-art', 'Art', 0)]
const topics = [topic('p1', 'Vectors', 'f-math'), topic('p2', 'Loose path'), topic('p3', 'Ghost', 'gone')]

function atlas(props: Partial<ComponentProps<typeof TopicAtlas>> = {}) {
  return render(
    <TopicAtlas
      topics={topics}
      folders={folders}
      loading={false}
      error={null}
      onCreate={vi.fn()}
      onRetry={vi.fn()}
      onFoldersChanged={vi.fn()}
      {...props}
    />
  )
}

const section = (name: string) => screen.getByRole('region', { name })

beforeEach(() => {
  localStorage.clear()
  Object.values(api).forEach(fn => fn.mockReset())
})

describe('groupByFolder', () => {
  it('lists folders by name, keeps empty ones, and puts unknown folders under Uncategorized last', () => {
    const groups = groupByFolder(
      ['a', 'b', 'c', 'd'],
      item => ({ a: [{ id: 'z', name: 'zoo' }], b: [], c: [{ id: 'x', name: 'Apple' }], d: [{ id: 'z', name: 'zoo' }] })[item] ?? [],
      [{ id: 'm', name: 'middle' }]
    )
    expect(groups.map(group => [group.id, group.items])).toEqual([
      ['x', ['c']],
      ['m', []],
      ['z', ['a', 'd']],
      ['', ['b']],
    ])
  })
})

describe('finding topics in the atlas', () => {
  const select = (name: string, value: string) =>
    fireEvent.change(screen.getByRole('combobox', { name }), { target: { value } })
  const search = (value: string) =>
    fireEvent.change(screen.getByRole('searchbox', { name: 'Search topics' }), { target: { value } })
  const names = (region = 'Active learning topics') =>
    within(section(region)).getAllByRole('heading', { level: 3 }).map(node => node.textContent)

  it('combines search and status, keeps an empty outline new, and preserves the review queue', () => {
    const fresh = topic('a', 'Python basics')
    fresh.map.counts = { total: 0, learning: 0, new: 0, mastered: 0 }
    const done = topic('b', 'Python loops')
    done.map.complete = true
    done.map.counts = { total: 2, learning: 0, new: 0, mastered: 2 }
    done.metadata.pinned = true
    const other = topic('c', 'SQL')
    other.reviews = done.reviews = [{ due: true } as MasteryTopic['reviews'][number]]
    atlas({ folders: [], topics: [other, fresh, done, topic('d', 'My PYTHON project')] })
    const review = () => screen.getByRole('link', { name: 'Start review: SQL' })
    expect(review()).toBeVisible()
    search('  pYthon  ')
    select('Status', 'learning')
    expect(names()).toEqual(['My PYTHON project'])
    select('Status', 'new')
    expect(names()).toEqual(['Python basics'])
    select('Status', 'complete')
    expect(names()).toEqual(['Python loops'])
    search('missing')
    expect(screen.getByText('No matching topics')).toBeVisible()
    expect(review()).toBeVisible()
    expect(screen.getByText('2 reviews are due across 2 topics')).toBeVisible()
    fireEvent.click(screen.getByRole('button', { name: 'Clear filters' }))
    expect(names()).toEqual(['Python loops', 'SQL', 'Python basics', 'My PYTHON project'])
  })

  it('ranks pins first within each folder and sorts by updated, created, name or mastered fraction', () => {
    const a = topic('a', 'Alpha', 'f-math')
    a.map.counts = { total: 10, learning: 0, new: 7, mastered: 3 }
    const b = topic('b', 'Beta', 'f-math')
    b.updated_at = 60
    const c = topic('c', 'Gamma', 'f-math')
    c.metadata.created_at = 20
    c.map.counts = { total: 0, learning: 0, new: 0, mastered: 0 }
    const z = topic('z', 'Zulu', 'f-math')
    z.metadata.pinned = true
    atlas({ topics: [a, b, c, z, topic('art', 'Apple', 'f-art')] })
    expect(names('Math')).toEqual(['Zulu', 'Beta', 'Alpha', 'Gamma'])
    select('Sort by', 'created')
    expect(names('Math')).toEqual(['Zulu', 'Gamma', 'Alpha', 'Beta'])
    select('Sort by', 'name')
    expect(names('Math')).toEqual(['Zulu', 'Alpha', 'Beta', 'Gamma'])
    select('Sort by', 'progress')
    expect(names('Math')).toEqual(['Zulu', 'Beta', 'Alpha', 'Gamma'])
    expect(names('Art')).toEqual(['Apple'])
  })

  it('reveals matches in collapsed folders without changing the saved disclosure', () => {
    atlas()
    fireEvent.click(within(section('Math')).getByRole('button', { name: /^Math/ }))
    search('vectors')
    expect(names('Math')).toEqual(['Vectors'])
    expect(screen.queryByRole('region', { name: 'Art' })).toBeNull()
    search('')
    expect(within(section('Math')).queryByText('Vectors')).toBeNull()
  })

  it('saves pins in the source workspace and reports failures without changing the card', async () => {
    const item = topic('a', 'Algebra')
    item.content_workspace_id = 'school'
    vi.mocked(learningLibrary).mockResolvedValue({
      items: [topic('b', 'Biology'), item], unavailable_workspaces: [], can_create: true,
    })
    api.fetchMasteryFolders.mockResolvedValue([])
    api.setMasteryTopicPinned
      .mockRejectedValueOnce(new Error('Save failed'))
      .mockResolvedValueOnce({ pinned: true })
      .mockResolvedValueOnce({ pinned: false })
    render(<MasteryPathPage />)
    const button = await screen.findByRole('button', { name: 'Pin Algebra' })
    fireEvent.click(button)
    expect(await screen.findByRole('alert')).toHaveTextContent('Save failed')
    expect(names()).toEqual(['Biology', 'Algebra'])
    fireEvent.click(button)
    const unpin = await screen.findByRole('button', { name: 'Unpin Algebra' })
    expect(api.setMasteryTopicPinned).toHaveBeenLastCalledWith('a', true, 'school')
    expect(names()).toEqual(['Algebra', 'Biology'])
    expect(screen.queryByRole('alert')).toBeNull()
    fireEvent.click(unpin)
    await waitFor(() => expect(names()).toEqual(['Biology', 'Algebra']))
    expect(api.setMasteryTopicPinned).toHaveBeenLastCalledWith('a', false, 'school')
  })
})

describe('the atlas folders', () => {
  it('shows folder and global progress without treating an empty folder as complete', () => {
    atlas()
    expect(within(section('Math')).getByText('0/1 topics complete')).toBeVisible()
    expect(within(section('Math')).getByText('1/2 points mastered')).toBeVisible()
    expect(within(section('Art')).getByText('0/0 topics complete')).toBeVisible()
    expect(screen.getByText('3/6 points mastered')).toBeVisible()
    expect(screen.queryByRole('button', { name: 'Review this folder' })).toBeNull()
  })

  it('groups paths under their folders, shows empty folders, and puts Uncategorized last', () => {
    atlas()
    const sections = within(screen.getByRole('region', { name: 'Active learning topics' })).getAllByRole(
      'region'
    )
    expect(sections.map(node => node.getAttribute('aria-label'))).toEqual(['Art', 'Math', 'Uncategorized'])
    expect(within(section('Math')).getByRole('link', { name: /^Open Vectors/ })).toBeVisible()
    expect(within(section('Art')).getByText('No paths in this folder yet.')).toBeVisible()
    // A path whose folder no longer exists is not lost.
    expect(within(section('Uncategorized')).getByRole('link', { name: /^Open Loose path/ })).toBeVisible()
    expect(within(section('Uncategorized')).getByRole('link', { name: /^Open Ghost/ })).toBeVisible()
  })

  it('shows one path under both folders and once in All topics', () => {
    atlas({ topics: [{ ...topics[0], folders }] })
    for (const name of ['Math', 'Art']) {
      expect(within(section(name)).getByRole('link', { name: /^Open Vectors/ })).toBeVisible()
    }
    expect(screen.queryByRole('region', { name: 'Uncategorized' })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'All topics' }))
    expect(screen.getByRole('link', { name: /^Open Vectors/ })).toBeVisible()
    expect(screen.getByRole('button', { name: 'Edit folders for Vectors' })).toBeVisible()
  })

  it('keeps the flat grid when there are no folders', () => {
    atlas({ folders: [] })
    expect(screen.queryByRole('button', { name: /^Edit folders for .*/ })).toBeNull()
    expect(screen.queryByRole('button', { name: /Uncategorized/ })).toBeNull()
    expect(screen.getByRole('link', { name: /^Open Vectors/ })).toBeVisible()
  })

  it('remembers a collapsed folder across visits', () => {
    const view = atlas()
    fireEvent.click(within(section('Math')).getByRole('button', { name: /^Math/, expanded: true }))
    expect(within(section('Math')).queryByRole('link', { name: /^Open Vectors/ })).toBeNull()
    view.unmount()
    atlas()
    expect(within(section('Math')).getByRole('button', { name: /^Math/ })).toHaveAttribute(
      'aria-expanded',
      'false'
    )
    expect(within(section('Math')).queryByRole('link', { name: /^Open Vectors/ })).toBeNull()
    expect(within(section('Uncategorized')).getByRole('link', { name: /^Open Loose path/ })).toBeVisible()
  })

  it('creates a folder and reports a duplicate name', async () => {
    const changed = vi.fn()
    api.createMasteryFolder.mockRejectedValueOnce(
      new MasteryRequestError('Failed to create folder (409): exists', 409)
    )
    api.createMasteryFolder.mockResolvedValueOnce(folder('f-new', 'Physics'))
    atlas({ onFoldersChanged: changed })
    fireEvent.click(screen.getByRole('button', { name: 'New folder' }))
    const dialog = screen.getByRole('dialog', { name: 'New folder' })
    fireEvent.change(within(dialog).getByRole('textbox', { name: 'Folder name' }), {
      target: { value: '  math ' },
    })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Create' }))
    expect(await within(dialog).findByRole('alert')).toHaveTextContent(
      'A folder with this name already exists.'
    )
    expect(api.createMasteryFolder).toHaveBeenCalledWith('math')
    expect(changed).not.toHaveBeenCalled()
    fireEvent.change(within(dialog).getByRole('textbox', { name: 'Folder name' }), {
      target: { value: 'Physics' },
    })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Create' }))
    await waitFor(() => expect(changed).toHaveBeenCalledTimes(1))
    expect(screen.queryByRole('dialog')).toBeNull()
  })

  it('renames a folder from its menu', async () => {
    const changed = vi.fn()
    api.renameMasteryFolder.mockResolvedValue(folder('f-math', 'Maths'))
    atlas({ onFoldersChanged: changed })
    fireEvent.click(screen.getByRole('button', { name: 'Folder actions: Math' }))
    fireEvent.click(screen.getByRole('menuitem', { name: 'Rename' }))
    const dialog = screen.getByRole('dialog', { name: 'Rename folder' })
    const input = within(dialog).getByRole('textbox', { name: 'Folder name' })
    expect(input).toHaveValue('Math')
    fireEvent.change(input, { target: { value: 'Maths' } })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(changed).toHaveBeenCalledTimes(1))
    expect(api.renameMasteryFolder).toHaveBeenCalledWith('f-math', 'Maths')
  })

  it('confirms that deleting a folder preserves other memberships', async () => {
    const changed = vi.fn()
    api.deleteMasteryFolder.mockResolvedValue({ deleted: true })
    atlas({ onFoldersChanged: changed })
    fireEvent.click(screen.getByRole('button', { name: 'Folder actions: Math' }))
    fireEvent.click(screen.getByRole('menuitem', { name: 'Delete folder' }))
    const confirm = screen.getByRole('alertdialog', { name: 'Delete folder “Math”?' })
    expect(confirm).toHaveTextContent('Only this folder is removed. Paths keep their other folders, conversations and progress.')
    expect(api.deleteMasteryFolder).not.toHaveBeenCalled()
    fireEvent.click(within(confirm).getByRole('button', { name: 'Delete folder' }))
    await waitFor(() => expect(changed).toHaveBeenCalledTimes(1))
    expect(api.deleteMasteryFolder).toHaveBeenCalledWith('f-math')
  })

  it('starts a new topic in the folder it was asked from', () => {
    const create = vi.fn()
    atlas({ onCreate: create })
    fireEvent.click(screen.getByRole('button', { name: 'Folder actions: Art' }))
    fireEvent.click(screen.getByRole('menuitem', { name: 'New topic in this folder' }))
    expect(create).toHaveBeenCalledWith(expect.any(HTMLElement), 'f-art')
  })

  it('moves a path from its card back to Uncategorized', async () => {
    const changed = vi.fn()
    api.setMasteryTopicFolders.mockResolvedValue(topic('p1', 'Vectors'))
    atlas({ onFoldersChanged: changed })
    fireEvent.click(screen.getByRole('button', { name: 'Edit folders for Vectors' }))
    const dialog = screen.getByRole('dialog', { name: 'Edit folders for Vectors' })
    expect(within(dialog).getByRole('checkbox', { name: 'Math' })).toBeChecked()
    expect(within(dialog).getByRole('button', { name: 'Save' })).toBeDisabled()
    fireEvent.click(within(dialog).getByRole('checkbox', { name: 'Math' }))
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(changed).toHaveBeenCalledTimes(1))
    expect(api.setMasteryTopicFolders).toHaveBeenCalledWith('p1', [])
  })
})

describe('archiving and pausing topics', () => {
  it('keeps archived topics out of folders and the review queue', async () => {
    const archived = topic('vectors', 'Vectors', 'f-math')
    archived.metadata.status = 'archived'
    archived.reviews = [{ due: true }] as MasteryTopic['reviews']
    archived.map.due_reviews = 1
    const changed = vi.fn()
    atlas({ topics: [archived], onFoldersChanged: changed })
    expect(within(section('Math')).queryByRole('link')).toBeNull()
    expect(screen.queryByRole('link', { name: /Start review/ })).toBeNull()
    fireEvent.click(screen.getByText(/Archived topics/))
    expect(screen.getByRole('link', { name: /^Open Vectors/ })).toBeVisible()
    fireEvent.click(screen.getByRole('button', { name: 'Topic actions: Vectors' }))
    fireEvent.click(screen.getByRole('menuitem', { name:  'Restore' }))
    await waitFor(() => expect(changed).toHaveBeenCalledOnce())
    expect(api.setMasteryTopicArchived).toHaveBeenCalledWith('vectors', false)
    expect(api.updateMasteryReviewSettings).not.toHaveBeenCalled()
  })

  it('keeps paused reviews paused on archive and reports a failed resume', async () => {
    const paused = topic('vectors', 'Vectors')
    paused.review_settings = { paused: true, scope: 'path', desired_retention: 0.95 }
    const changed = vi.fn()
    atlas({ topics: [paused], folders: [], onFoldersChanged: changed })
    expect(screen.queryByRole('link', { name: /Start review/ })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Topic actions: Vectors' }))
    api.updateMasteryReviewSettings.mockRejectedValueOnce(new Error('Could not save.'))
    fireEvent.click(screen.getByRole('menuitem', { name: 'Resume reviews' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Could not save.')
    expect(api.updateMasteryReviewSettings).toHaveBeenCalledWith('vectors', { paused: false })
    expect(changed).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('menuitem', { name: /Archive.*Reviews will stay paused/ }))
    await waitFor(() => expect(changed).toHaveBeenCalledOnce())
    expect(api.setMasteryTopicArchived).toHaveBeenCalledWith('vectors', true)
    expect(api.updateMasteryReviewSettings).toHaveBeenCalledOnce()
  })

  it('pauses from the topic page without sending a new retention target', async () => {
    api.updateMasteryReviewSettings.mockResolvedValue({
      ...detailTopic,
      review_settings: { paused: true, scope: 'path', desired_retention: 0.9 },
    })
    render(<MasteryTopicPage />)
    fireEvent.click(await screen.findByRole('button', { name: 'Pause reviews' }))
    expect(await screen.findByRole('button', { name: 'Resume reviews' })).toBeVisible()
    expect(screen.getByText('Reviews paused')).toBeVisible()
    expect(api.updateMasteryReviewSettings).toHaveBeenCalledWith('algebra', { paused: true })
  })
})

describe('creating a path in a folder', () => {
  const create = async (props: Partial<ComponentProps<typeof CreateTopicWizard>>) => {
    api.createMasteryTopic.mockResolvedValue(topic('new', 'New'))
    const created = vi.fn()
    render(
      <CreateTopicWizard
        folders={folders}
        returnFocusRef={{ current: null }}
        onClose={vi.fn()}
        onCreated={created}
        {...props}
      />
    )
    return created
  }
  const finish = async (created: Mock) => {
    fireEvent.change(screen.getByLabelText('Learning goal'), { target: { value: 'Learn optics' } })
    fireEvent.click(screen.getByRole('button', { name: 'Choose sources' }))
    fireEvent.click(screen.getByRole('button', { name: 'Design the outline with the tutor' }))
    await waitFor(() => expect(created).toHaveBeenCalled())
    return api.createMasteryTopic.mock.calls[0][0]
  }

  it('preselects the folder in context and files the new path there', async () => {
    const created = await create({ initialFolderId: 'f-art' })
    expect(screen.getByRole('checkbox', { name: 'Art' })).toBeChecked()
    expect(await finish(created)).toMatchObject({ goal: 'Learn optics', folder_ids: ['f-art'] })
  })

  it('defaults to Uncategorized and lets the learner pick another folder', async () => {
    const created = await create({})
    expect(screen.getByText('Uncategorized')).toBeVisible()
    fireEvent.click(screen.getByRole('checkbox', { name: 'Math' }))
    fireEvent.click(screen.getByRole('checkbox', { name: 'Art' }))
    expect(await finish(created)).toMatchObject({ folder_ids: ['f-math', 'f-art'] })
  })
})

describe('the path page menu', () => {
  it('adds the path to another folder while keeping the first', async () => {
    api.fetchMasteryFolders.mockResolvedValue(folders)
    api.setMasteryTopicFolders.mockResolvedValue({ ...detailTopic, metadata: { ...detailTopic.metadata, folder_id: 'f-art' } })
    render(<MasteryTopicPage />)
    fireEvent.click(await screen.findByRole('button', { name: 'More actions' }))
    fireEvent.click(screen.getByRole('menuitem', { name: 'Folders' }))
    const dialog = screen.getByRole('dialog', { name: 'Edit folders for Algebra' })
    fireEvent.click(await within(dialog).findByRole('checkbox', { name: 'Art' }))
    expect(within(dialog).getByRole('checkbox', { name: 'Math' })).toBeChecked()
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(screen.queryByRole('dialog', { name: 'Edit folders for Algebra' })).toBeNull())
    expect(api.setMasteryTopicFolders).toHaveBeenCalledWith('algebra', ['f-math', 'f-art'])
  })
})
