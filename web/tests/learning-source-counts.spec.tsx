import { useState } from 'react'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import { SourcesStep } from '@/components/space/learning/TopicWizardSteps'
import { useTopicSourceLibrary } from '@/hooks/useTopicSourceLibrary'
import { initI18n } from '@/i18n/init'
import { apiFetch } from '@/lib/api'

vi.mock('@/lib/api', () => ({ apiUrl: (path: string) => path, apiFetch: vi.fn() }))
vi.mock('@/lib/partners-api', () => ({ listPartners: async () => [], getPartnerSessions: vi.fn() }))
vi.mock('@/lib/partner-groups-api', () => ({
  listPartnerGroups: async () => [],
  listPartnerGroupSessions: vi.fn(),
}))

initI18n('en')
const translate = (_cn: string, en: string) => en

interface QuestionRequest {
  search: string
  offset: number
  answer: (ids: string[], total?: number) => Promise<void>
  fail: () => Promise<void>
}
// Every question request waits here until the test answers it, in any order.
let requests: QuestionRequest[] = []

const json = (body: object) => new Response(JSON.stringify({ unavailable_workspaces: [], ...body }))

beforeEach(() => {
  requests = []
  vi.mocked(apiFetch).mockImplementation(async url => {
    const { pathname, searchParams } = new URL(String(url), 'http://localhost')
    if (pathname.endsWith('/source-library/practice')) {
      return new Promise<Response>((resolve, reject) => {
        requests.push({
          search: searchParams.get('search') ?? '',
          offset: Number(searchParams.get('offset') ?? 0),
          answer: (ids, total) =>
            act(async () =>
              resolve(json({ items: ids.map(id => ({ id, question: `Question ${id}` })), total }))
            ),
          fail: () => act(async () => reject(new Error('practice unavailable'))),
        })
      })
    }
    const names = pathname.endsWith('/source-library/notebooks') ? ['Algebra', 'Botany', 'Chemistry'] : []
    return json({ items: names.map(name => ({ id: name, name })) })
  })
})

function Picker() {
  const { library, loading, candidates, childLists, loadChildren } = useTopicSourceLibrary(translate)
  const [selected, setSelected] = useState(new Set<string>())
  return (
    <>
      <SourcesStep
        library={library}
        loading={loading}
        selected={selected}
        onToggle={key => setSelected(previous => new Set([...previous, key]))}
        childLists={childLists}
        onExpand={loadChildren}
      />
      <output data-testid="chosen">
        {candidates
          .filter(item => selected.has(item.key))
          .map(item => item.sourceId)
          .join()}
      </output>
    </>
  )
}

const bank = () => screen.getByRole('tab', { name: /^Question bank/ })
const favorites = () => screen.getByRole('tab', { name: /^Favorites/ })
const question = (id: string) => screen.queryByRole('button', { name: `Question ${id}` })
const search = (value: string) =>
  fireEvent.change(screen.getByLabelText('Search materials'), { target: { value } })
const asked = (count: number) => waitFor(() => expect(requests).toHaveLength(count))
// Longer than the pause before a search is sent.
const pastDebounce = () => act(() => new Promise<void>(resolve => setTimeout(resolve, 320)))

/** The bank tab open on its first page: two questions loaded out of 120. */
async function openBank() {
  render(<Picker />)
  await asked(1)
  await requests[0].answer(['1', '2'], 120)
  fireEvent.click(bank())
}

it('counts the whole bank, not the loaded page, while paging and searching', async () => {
  await openBank()
  expect(bank()).toHaveTextContent(/120$/)

  fireEvent.click(screen.getByRole('button', { name: 'Load more' }))
  await asked(2)
  expect(requests[1]).toMatchObject({ search: '', offset: 2 })
  await requests[1].answer(['3', '4'], 120)
  expect(question('4')).toBeInTheDocument()
  expect(bank()).toHaveTextContent(/120$/)

  search('graph')
  await asked(3)
  await requests[2].answer(['7'], 60)
  expect(bank()).toHaveTextContent(/120$/)
  // Every match counts, not just the one row loaded.
  expect(screen.getByText('60 of 120')).toBeInTheDocument()

  fireEvent.click(screen.getByRole('button', { name: 'Load more' }))
  await asked(4)
  expect(requests[3]).toMatchObject({ search: 'graph', offset: 1 })
})

it('says how many match in the other tabs without changing their totals', async () => {
  await openBank()
  fireEvent.click(favorites())
  expect(favorites()).toHaveTextContent(/3$/)
  search(' bot ')
  expect(screen.getByText('1 of 3')).toBeInTheDocument()
  search('nothing like this')
  expect(screen.getByText('No matching materials')).toBeInTheDocument()
  expect(screen.getByText('0 of 3')).toBeInTheDocument()
  expect(favorites()).toHaveTextContent(/3$/)
  search('  ')
  expect(screen.queryByText(/ of 3$/)).not.toBeInTheDocument()
  // Searching elsewhere never asks the question bank.
  await pastDebounce()
  expect(requests).toHaveLength(1)
})

it('catches up when the search was cleared in another tab', async () => {
  await openBank()
  search('graph')
  await asked(2)
  await requests[1].answer([], 0)
  expect(screen.getByText('0 of 120')).toBeInTheDocument()

  fireEvent.click(favorites())
  search('')
  expect(bank()).toHaveTextContent(/120$/)

  fireEvent.click(bank())
  // The empty result belonged to the old search.
  expect(screen.queryByText('No matching materials')).not.toBeInTheDocument()
  await asked(3)
  expect(requests[2]).toMatchObject({ search: '', offset: 0 })
  await requests[2].answer(['1', '2'], 121)
  expect(question('1')).toBeInTheDocument()
  expect(bank()).toHaveTextContent(/121$/)
})

it('keeps the loaded pages when the tab is reopened', async () => {
  await openBank()
  fireEvent.click(screen.getByRole('button', { name: 'Load more' }))
  await asked(2)
  await requests[1].answer(['3'], 120)
  fireEvent.click(favorites())
  fireEvent.click(bank())
  await pastDebounce()
  expect(requests).toHaveLength(2)
  expect(question('3')).toBeInTheDocument()
})

it('ignores an older search that answers last', async () => {
  await openBank()
  search('old')
  await asked(2)
  search('new')
  await asked(3)
  await requests[2].answer(['new'], 1)
  await requests[1].answer(['old'], 9)
  expect(question('new')).toBeInTheDocument()
  expect(question('old')).not.toBeInTheDocument()
  expect(screen.getByText('1 of 120')).toBeInTheDocument()
})

it.each(['answers', 'fails'])('keeps a search whose first page %s late', async outcome => {
  render(<Picker />)
  await asked(1)
  fireEvent.click(bank())
  search('graph')
  await asked(2)
  await requests[1].answer(['7'], 60)
  // Nothing has said how big the bank is yet, so no number is made up.
  expect(bank()).toHaveTextContent(/^Question bank$/)
  expect(screen.queryByText(/ of /)).not.toBeInTheDocument()

  if (outcome === 'answers') await requests[0].answer(['1', '2'], 120)
  else await requests[0].fail()
  expect(question('7')).toBeInTheDocument()
  expect(question('1')).not.toBeInTheDocument()
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  if (outcome === 'answers') expect(screen.getByText('60 of 120')).toBeInTheDocument()
  else expect(bank()).toHaveTextContent(/^Question bank$/)
})

it('shows no rows or count for a search that failed, and recovers', async () => {
  await openBank()
  search('graph')
  await asked(2)
  await requests[1].fail()
  expect(screen.getByRole('alert')).toBeInTheDocument()
  // The unsearched rows would read as matches, and "none" is not known either.
  expect(question('1')).not.toBeInTheDocument()
  expect(screen.queryByText('No matching materials')).not.toBeInTheDocument()
  expect(screen.queryByText(/ of 120$/)).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Load more' })).not.toBeInTheDocument()
  expect(bank()).toHaveTextContent(/120$/)

  search('')
  await asked(3)
  await requests[2].answer(['1', '2'], 120)
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  expect(question('1')).toBeInTheDocument()
})

it('keeps the rows when loading more fails, and retries the same page', async () => {
  await openBank()
  fireEvent.click(screen.getByRole('button', { name: 'Load more' }))
  await asked(2)
  await requests[1].fail()
  expect(screen.getByRole('alert')).toBeInTheDocument()
  expect(question('1')).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Load more' }))
  await asked(3)
  expect(requests[2]).toMatchObject({ search: '', offset: 2 })
})

it('keeps a chosen question through searches that no longer list it', async () => {
  await openBank()
  fireEvent.click(question('2')!)
  search('graph')
  await asked(2)
  await requests[1].answer(['7'], 1)
  fireEvent.click(question('7')!)
  search('')
  await asked(3)
  await requests[2].answer(['1', '2'], 120)
  expect(question('2')).toHaveAttribute('aria-pressed', 'true')
  expect(screen.getByText('2 selected')).toBeInTheDocument()
  expect(screen.getByTestId('chosen')).toHaveTextContent('2,7')
})
