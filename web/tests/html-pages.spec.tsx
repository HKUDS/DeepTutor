import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import { CreationDraftCard } from '@/components/chat/home/CreationDraftCard'
import { HtmlPagesSection } from '@/components/space/HtmlPagesSection'
import type { CreationDraftData } from '@/lib/creation-draft'

vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }))

const html = '<!doctype html><html><head><title>Wave lab</title></head><body>hi</body></html>'
const page = { name: 'wave-lab', title: 'Wave lab', description: 'Waves', updated_at: '2026' }
let pages = [page]

beforeEach(() => {
  pages = [page]
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: string, init?: RequestInit) => {
      if (init?.method === 'DELETE') pages = []
      const path = new URL(input, 'http://localhost').pathname
      const body = path.endsWith('/pages') ? { pages } : { ...page, html }
      return new Response(JSON.stringify(body), {
        headers: { 'content-type': 'application/json' },
      })
    })
  )
})

const expectSandboxed = (frame: HTMLElement) => {
  expect(frame).toHaveAttribute('sandbox', 'allow-scripts')
  expect(frame.getAttribute('srcdoc')).toContain("default-src 'none'")
}

it('opens a saved page in a sandbox and deletes it after a confirmation', async () => {
  const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false)
  render(<HtmlPagesSection />)
  fireEvent.click(await screen.findByRole('button', { name: 'Open' }))
  expectSandboxed(await screen.findByTitle('Wave lab'))
  fireEvent.click(screen.getByRole('button', { name: 'Close' }))

  fireEvent.click(screen.getByRole('button', { name: 'Delete' }))
  expect(pages).toHaveLength(1)
  confirm.mockReturnValue(true)
  fireEvent.click(screen.getByRole('button', { name: 'Delete' }))
  await waitFor(() => expect(screen.getByText('htmlPages.empty')).toBeVisible())
})

it('runs an HTML draft inside its card', async () => {
  const data = {
    draft_id: 'a'.repeat(32),
    kind: 'html',
    name: 'wave-lab',
    description: 'Waves',
    content: html,
    tags: [],
    references: [],
    status: 'pending',
  } as unknown as CreationDraftData
  render(<CreationDraftCard data={data} />)
  expectSandboxed(await screen.findByTitle('wave-lab'))
  expect(screen.getByText('composer.create.draft.headerHtml')).toBeVisible()
})
