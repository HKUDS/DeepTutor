import React from 'react'
import { within, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import { ChatGPTPlanCard } from '@/components/settings/ChatGPTPlanCard'
import { ChatGPTPlanSearchCard } from '@/components/settings/ChatGPTPlanSearchCard'
const mock = vi.hoisted(() => ({ request: vi.fn() }))
vi.mock('@/lib/chatgpt-plan', () => ({
  CHATGPT_PLAN_MODELS_URL: '/models',
  CHATGPT_PLAN_USAGE_URL: '/usage',
  CHATGPT_PLAN_LABEL: 'ChatGPT Plan',
  requestChatGPTPlan: (...args: unknown[]) => mock.request(...args),
}))
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (s: string) => s }) }))
const account = {
  connected: true,
  sharing: true,
  pending: false,
  active_account_id: 'fixture',
  web_search_enabled: false,
}
beforeEach(() => mock.request.mockReset())
it('only enables and tests native search on an explicit account-scoped action', async () => {
  mock.request
    .mockResolvedValueOnce(account)
    .mockResolvedValueOnce({ ...account, web_search_enabled: true })
    .mockResolvedValueOnce({
      citations: [
        { title: 'Source', url: 'https://example.org' },
        { title: 'Invalid', url: 'javascript:alert(1)' },
      ],
    })
  render(<ChatGPTPlanSearchCard />)
  const toggle = await screen.findByRole('checkbox')
  expect((toggle as HTMLInputElement).checked).toBe(false)
  expect(mock.request).toHaveBeenCalledTimes(1)
  fireEvent.click(toggle)
  await screen.findByRole('button', { name: 'Test connection' })
  expect(mock.request).toHaveBeenNthCalledWith(2, 'web-search', 'POST', undefined, {
    account_id: 'fixture',
    enabled: true,
  })
  fireEvent.change(screen.getByRole('textbox', { name: 'Search' }), {
    target: { value: 'public facts' },
  })
  fireEvent.click(screen.getByRole('button', { name: 'Test connection' }))
  await screen.findByRole('link', { name: 'Source' })
  expect(screen.queryByRole('link', { name: 'Invalid' })).toBeNull()
  expect(mock.request.mock.calls[2][3]).toEqual({ account_id: 'fixture', query: 'public facts' })
})
it('does not expose a search control for an unauthenticated desktop session', async () => {
  mock.request.mockRejectedValueOnce(new Error('desktop_required'))
  render(<ChatGPTPlanSearchCard />)
  await waitFor(() => expect(mock.request).toHaveBeenCalledTimes(1))
  expect(screen.queryByRole('checkbox')).toBeNull()
})

it('disconnects a saved registration without switching the active account', async () => {
  const saved = { id: 'other', label: 'Personal', connected: true, revocation_pending: false }
  mock.request
    .mockResolvedValueOnce({ ...account, accounts: [saved, { ...saved, id: 'fixture', label: 'Work' }] })
    .mockResolvedValueOnce({ revoked: true })
    .mockResolvedValueOnce({ ...account, accounts: [{ ...saved, connected: false }] })
  render(<ChatGPTPlanCard />)
  const row = (await screen.findByText('Personal')).closest('li')!
  fireEvent.click(within(row).getByRole('button', { name: 'Disconnect account' }))
  await waitFor(() => expect(mock.request).toHaveBeenNthCalledWith(2, 'disconnect', 'POST', undefined, { account_id: 'other' }))
})
