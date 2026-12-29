import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import { CollectionReview } from '@/components/space/learning/CollectionReview'
import { collectionOverview, type CollectionTopic } from '@/lib/mastery-collection'
import { consumePendingPrompt } from '@/lib/pending-prompt'
import { masteryOpeningScope } from '@/lib/mastery-mode'
import { initI18n } from '@/i18n/init'
import { manualTopic } from './fixtures/mastery-manual'

initI18n('en')
const api = vi.hoisted(() => ({ push: vi.fn(), library: vi.fn(), workspace: 'school' }))
vi.mock('next/navigation', () => ({ useRouter: () => ({ push: api.push }) }))
vi.mock('@/lib/learning-library', () => ({ learningLibrary: api.library }))
vi.mock('@/lib/workspace-scope', async original => ({
  ...(await original<typeof import('@/lib/workspace-scope')>()),
  activeWorkspaceId: () => api.workspace,
}))

function topic(path: string, folders = ['a', 'b'], due = ['one', 'two']): CollectionTopic {
  return {
    ...manualTopic, path_id: path, content_workspace_id: 'school',
    metadata: { ...manualTopic.metadata, path_id: path, folder_id: 'legacy' },
    folders: folders.map(folder_id => ({ folder_id, name: folder_id })),
    map: { ...manualTopic.map, counts: { mastered: 6, total: 10, learning: 2, new: 2 } },
    reviews: [...due, 'future'].map(id => ({
      id, knowledge_point_id: id, knowledge_point_name: path + '-' + id, due: id !== 'future',
      knowledge_type: 'concept', due_at: 1, priority: 1, forgetting_risk: 0, reason: '',
      stability: 1, retrievability: 1, desired_retention: 0.9, lapse_count: 0, recent_failure: false,
    })),
  }
}

beforeEach(() => {
  api.workspace = 'school'
  api.push.mockReset()
  api.library.mockReset()
  sessionStorage.clear()
})

it('counts a shared path once per collection and once overall, with per-path review identities', () => {
  const shared = topic('shared', ['a', 'b', 'a'], ['one', 'one', 'two'])
  const other = topic('other', ['b'], ['one'])
  other.map.complete = true
  other.map.counts.mastered = 10
  const foreign = { ...topic('foreign'), content_workspace_id: 'elsewhere' }
  const { all, folders } = collectionOverview([foreign, shared, shared, other], 'school')
  expect(folders.get('a')).toMatchObject({ topics: 1, completed: 0, mastered: 6, points: 10, due: 2 })
  expect(folders.get('b')).toMatchObject({ topics: 2, completed: 1, mastered: 16, points: 20, due: 3 })
  expect(all).toEqual(folders.get('b'))
  expect(folders.has('legacy')).toBe(false)
  const after = collectionOverview([topic('shared', ['a', 'b'], [])], 'school')
  expect([after.all.due, after.folders.get('a')?.due, after.folders.get('b')?.due]).toEqual([0, 0, 0])
})

it('includes archived reviews, excludes paused items and respects a cleared membership', () => {
  const archived = topic('old')
  archived.metadata.status = 'archived'
  const paused = topic('paused')
  paused.review_settings = { desired_retention: 0.9, scope: 'path', paused: true }
  const legacy = topic('legacy')
  delete legacy.folders
  const { all, folders } = collectionOverview([archived, paused, legacy, topic('loose', [])], 'school')
  expect(all).toMatchObject({ topics: 4, due: 6 })
  expect(folders.get('a')).toMatchObject({ topics: 2, due: 2 })
  expect(folders.get('legacy')?.topics).toBe(1)
  expect(folders.get('b')?.queue[0].topic.path_id).toBe('old')
})

it('checks the live queue on entry and again before advancing, preserving scope and the review prompt', async () => {
  const first = topic('first')
  api.library.mockResolvedValueOnce({ items: [first, topic('finished')] })
  const view = render(<CollectionReview folderId="a" name="Math" />)
  fireEvent.click(screen.getByRole('button', { name: 'Review this folder' }))
  await waitFor(() => expect(api.push).toHaveBeenCalledWith('/learning/mastery/first/sessions?mode=review&review_folder=a&dt_workspace=school'))
  expect(consumePendingPrompt(masteryOpeningScope('first', 'review', 'school'))).toContain('first-one')
  view.rerender(<CollectionReview folderId="a" name="Math" currentPath="first" />)
  const next = screen.getByRole('button', { name: 'Next topic' })
  api.library.mockResolvedValueOnce({ items: [first] })
  fireEvent.click(next)
  expect(await screen.findByRole('status')).toHaveTextContent('Still due in this topic: 2')
  expect(api.push).toHaveBeenCalledTimes(1)
  api.library.mockResolvedValueOnce({ items: [
    topic('first', ['a'], []), topic('finished', ['a'], []), topic('moved', ['b']),
    { ...topic('other'), content_workspace_id: 'another' }, topic('last', ['a'], ['same', 'same']),
  ] })
  fireEvent.click(next)
  await waitFor(() => expect(api.push).toHaveBeenLastCalledWith('/learning/mastery/last/sessions?mode=review&review_folder=a&dt_workspace=school'))
  const prompt = consumePendingPrompt(masteryOpeningScope('last', 'review', 'school'))
  expect(prompt.match(/last-same/g)).toHaveLength(1)
  expect(prompt).not.toContain('Later')
  expect(api.library).toHaveBeenCalledTimes(3)
})

it('stays put on failure or completion and ignores a response after switching workspaces', async () => {
  api.library.mockRejectedValueOnce(new Error('offline')).mockResolvedValueOnce({ items: [] })
  const view = render(<CollectionReview folderId="a" name="Math" currentPath="p" disabled />)
  const button = screen.getByRole('button', { name: 'Next topic' })
  expect(button).toBeDisabled()
  view.rerender(<CollectionReview folderId="a" name="Math" currentPath="p" />)
  fireEvent.click(button)
  expect(await screen.findByRole('status')).toHaveTextContent('Could not refresh')
  fireEvent.click(button)
  expect(await screen.findByRole('status')).toHaveTextContent('No more reviews')
  let finish!: (response: unknown) => void
  api.library.mockReturnValueOnce(new Promise(resolve => { finish = resolve }))
  fireEvent.click(button)
  fireEvent.click(button)
  api.workspace = 'other'
  await act(async () => finish({ items: [topic('stale')] }))
  expect(api.library).toHaveBeenCalledTimes(3)
  expect(api.push).not.toHaveBeenCalled()
})
