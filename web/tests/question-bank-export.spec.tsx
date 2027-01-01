import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import BankExport from '@/components/space/question-bank/BankExport'
import type { ComponentProps } from 'react'
import { initI18n } from '@/i18n/init'
import { apiFetch } from '@/lib/api'
import { downloadBankExport } from '@/lib/practice-api'

vi.mock('@/lib/api', () => ({ apiFetch: vi.fn(), apiUrl: (path: string) => path }))
initI18n('en')

const bank = {
  scope: { kind: 'category', categoryId: 7 },
  reviewFilters: { source: 'manual', materialId: '', scoreTrend: '' },
  searchInput: '  oceans  ',
  sort: 'oldest',
  total: 145,
  selectedIds: new Set<number>(),
  loading: false,
  refreshing: false,
  error: '',
} satisfies ComponentProps<typeof BankExport>['bank']

const filenames: string[] = []
beforeEach(() => {
  vi.clearAllMocks()
  filenames.length = 0
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
    filenames.push(this.download)
  })
  vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:test')
})
afterEach(() => vi.restoreAllMocks())

it('exports matching results across pages and retries a failed request without losing filters', async () => {
  vi.mocked(apiFetch)
    .mockResolvedValueOnce(Response.json({ detail: 'Export unavailable' }, { status: 503 }))
    .mockResolvedValueOnce(new Response('[]'))
  render(<BankExport bank={bank} mistakesOnly={false} />)
  fireEvent.change(screen.getByLabelText('Export format'), { target: { value: 'json' } })
  const button = screen.getByRole('button', { name: 'Export results (145)' })
  fireEvent.click(button)
  expect(await screen.findByRole('alert')).toHaveTextContent('Export unavailable')
  expect(filenames).toEqual([])
  fireEvent.click(button)
  await waitFor(() => expect(filenames).toEqual(['question-bank.json']))
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  for (const [url, request] of vi.mocked(apiFetch).mock.calls) {
    expect(url).toBe('/api/question-notebook/practice/export')
    expect(request?.method).toBe('POST')
    expect(JSON.parse(String(request?.body))).toEqual({
      format: 'json', category_id: 7, source: 'manual', search: 'oceans',
      sort: 'oldest', mistakes_only: false,
    })
  }
})

it('narrows the mistakes filter to the selection and downloads Anki as text', async () => {
  vi.mocked(apiFetch).mockResolvedValueOnce(new Response('#separator:tab'))
  render(<BankExport bank={{ ...bank, selectedIds: new Set([4, 6]) }} mistakesOnly />)
  fireEvent.change(screen.getByLabelText('Export format'), { target: { value: 'anki' } })
  fireEvent.click(screen.getByRole('button', { name: 'Export selected (2)' }))
  await waitFor(() => expect(filenames).toEqual(['question-bank.txt']))
  expect(JSON.parse(String(vi.mocked(apiFetch).mock.calls[0][1]?.body))).toMatchObject({
    entry_ids: [4, 6], mistakes_only: true, format: 'anki', category_id: 7,
  })
})

it('strips pagination even when the caller passes both limit and offset', async () => {
  vi.mocked(apiFetch).mockResolvedValueOnce(new Response('question,answer'))
  await downloadBankExport('csv', { limit: 60, offset: 120, bookmarked: true })
  expect(JSON.parse(String(vi.mocked(apiFetch).mock.calls[0][1]?.body))).toEqual({
    format: 'csv', bookmarked: true,
  })
  expect(filenames).toEqual(['question-bank.csv'])
})

it.each([
  ['Excel (.xlsx)', 'xlsx'],
  ['Markdown', 'md'],
])('offers %s and saves it with its own extension', async (label, format) => {
  vi.mocked(apiFetch).mockResolvedValueOnce(new Response('file'))
  render(<BankExport bank={bank} mistakesOnly={false} />)
  expect(screen.getByRole('option', { name: label })).toHaveValue(format)
  fireEvent.change(screen.getByLabelText('Export format'), { target: { value: format } })
  fireEvent.click(screen.getByRole('button', { name: 'Export results (145)' }))
  await waitFor(() => expect(filenames).toEqual([`question-bank.${format}`]))
  expect(JSON.parse(String(vi.mocked(apiFetch).mock.calls[0][1]?.body)).format).toBe(format)
})
