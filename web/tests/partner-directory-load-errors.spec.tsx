import { fireEvent, render, screen, within } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import PartnersPage from '@/app/(shell)/(workspace)/partners/page'
import type { PartnerInfo } from '@/lib/partners-api'
import type { PartnerGroup } from '@/lib/partner-groups-api'

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key: string) => key, i18n: { language: 'en' } }),
}))
vi.mock('next/link', () => ({
  default: ({ href, children, ...props }: { href: string; children: React.ReactNode }) => (
    <a href={href} {...props}>
      {children}
    </a>
  ),
}))

const partner: PartnerInfo = {
  partner_id: 'study',
  name: 'Study partner',
  description: '',
  channels: [],
  running: false,
  started_at: null,
}
const group: PartnerGroup = {
  group_id: 'study-group',
  owner_id: 'fixture',
  name: 'Study group',
  description: '',
  member_ids: [partner.partner_id],
  members: [partner],
  discussion_mode: 'panel_parallel',
  shared_memory: 'whiteboard',
  emoji: '',
  color: '#000000',
  created_at: '',
  updated_at: '',
  version: 1,
}

function setup(partners: PartnerInfo[] | null, groups: PartnerGroup[] | null) {
  const fixture = { partners, groups }
  const fetchSpy = vi.spyOn(globalThis, 'fetch').mockImplementation(async input => {
    const { pathname } = new URL(String(input), window.location.origin)
    if (pathname !== '/api/partners' && pathname !== '/api/partner-groups') {
      throw new Error(`Unexpected request: ${pathname}`)
    }
    const rows = pathname === '/api/partners' ? fixture.partners : fixture.groups
    return rows === null
      ? Response.json({ detail: 'Service unavailable' }, { status: 503 })
      : Response.json(rows)
  })
  return { fixture, fetchSpy }
}

it('does not show an empty directory when both lists fail', async () => {
  setup(null, null)
  render(<PartnersPage />)
  expect(await screen.findByText('Could not load partners')).toBeInTheDocument()
  expect(await screen.findByText('Could not load groups')).toBeInTheDocument()
  expect(screen.queryByText('No partners yet')).not.toBeInTheDocument()
  expect(screen.queryByText('Create your first partner')).not.toBeInTheDocument()
})

it('keeps a loaded group visible and retries only the failed partners list', async () => {
  const { fixture, fetchSpy } = setup(null, [group])
  render(<PartnersPage />)
  const error = await screen.findByText('Could not load partners')
  expect(await screen.findByText(group.name)).toBeInTheDocument()
  fixture.partners = [partner]
  fireEvent.click(within(error.closest('[role="alert"]')!).getByRole('button', { name: 'Retry' }))
  expect(await screen.findByText(partner.name)).toBeInTheDocument()
  expect(screen.getByText(group.name)).toBeInTheDocument()
  expect(screen.queryByText('Could not load partners')).not.toBeInTheDocument()
  expect(
    fetchSpy.mock.calls.filter(([input]) => new URL(String(input), window.location.origin).pathname === '/api/partner-groups')
  ).toHaveLength(1)
})

it('keeps a loaded partner visible and retries only the failed groups list', async () => {
  const { fixture, fetchSpy } = setup([partner], null)
  render(<PartnersPage />)
  const error = await screen.findByText('Could not load groups')
  expect(screen.getByText(partner.name)).toBeInTheDocument()
  expect(
    screen.queryByText('Create one more Partner to form your first group.')
  ).not.toBeInTheDocument()
  fixture.groups = [group]
  fireEvent.click(within(error.closest('[role="alert"]')!).getByRole('button', { name: 'Retry' }))
  expect(await screen.findByText(group.name)).toBeInTheDocument()
  expect(screen.getByText(partner.name)).toBeInTheDocument()
  expect(screen.queryByText('Could not load groups')).not.toBeInTheDocument()
  expect(
    fetchSpy.mock.calls.filter(([input]) => new URL(String(input), window.location.origin).pathname === '/api/partners')
  ).toHaveLength(1)
})

it('still shows the empty directory when both lists load successfully', async () => {
  setup([], [])
  render(<PartnersPage />)
  expect(await screen.findByText('No partners yet')).toBeInTheDocument()
  expect(screen.getByText('Create your first partner')).toBeInTheDocument()
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
})
