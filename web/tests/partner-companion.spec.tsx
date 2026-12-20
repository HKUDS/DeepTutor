import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import StudyCompanion from '@/components/partners/StudyCompanion'

const api = vi.hoisted(() => ({
  open: vi.fn(),
  state: vi.fn(),
  read: vi.fn(),
  saveSettings: vi.fn(),
  change: vi.fn(),
  grantAttention: vi.fn(),
  changeAttention: vi.fn(),
  allowOnce: vi.fn(),
  revokeOnce: vi.fn(),
  createChannel: vi.fn(),
  editChannel: vi.fn(),
}))
vi.mock('@/lib/companion-api', () => ({ companionApi: api }))
vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (s: string) => s, i18n: { language: 'en' } }),
}))
vi.mock('@/components/partners/PartnerChat', () => ({
  default: ({ partnerId, sessionKey }: { partnerId: string; sessionKey: string }) => (
    <div>
      {partnerId}/{sessionKey}
    </div>
  ),
}))
const contact = {
  daily_cap: 5,
  timezone: 'Asia/Shanghai',
  quiet_start: '22:00',
  quiet_end: '07:00',
  paused: false,
}
const example = {
  companion_id: 'study',
  main_session_key: 'companion:main',
  name: 'Buddy',
  unread_count: 1,
  latest_unread: 'cmp1',
  agreements: [
    {
      agreement_id: 'a1',
      source: 'chat',
      status: 'active',
      frequency: 'daily',
      content: 'Matrix rank',
      timezone: 'Asia/Shanghai',
      at: '20:00',
      next_run: '2099-06-02T20:00:00+08:00',
      weekdays: [],
    },
  ],
  settings: { ...contact, history_search: true },
  last_delivery: { im_status: 'unknown', web_at_ms: 1 },
}
beforeEach(() => {
  vi.clearAllMocks()
  api.open.mockResolvedValue(example)
  api.state.mockResolvedValue(example)
  api.change.mockResolvedValue({ status: 'paused' })
  api.saveSettings.mockResolvedValue(example)
})

it('waits for first activation before refreshing on focus', async () => {
  let finish!: (value: typeof example) => void
  api.open.mockReturnValueOnce(new Promise<typeof example>(resolve => { finish = resolve }))
  api.state.mockResolvedValueOnce({ companion_id: null, unread_count: 0 })
  render(<StudyCompanion />)
  await act(async () => { window.dispatchEvent(new Event('focus')) })
  await act(async () => { finish(example) })
  expect(await screen.findByText('study/companion:main')).toBeInTheDocument()
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  expect(api.state).not.toHaveBeenCalled()
  api.state.mockReset().mockResolvedValue(example)
  await act(async () => { window.dispatchEvent(new Event('focus')) })
  expect(api.state).toHaveBeenCalledOnce()
})

it('shows the private history and only reports a confirmed delivery', async () => {
  render(<StudyCompanion />)
  expect(await screen.findByText('study/companion:main')).toBeInTheDocument()
  expect(api.read).not.toHaveBeenCalled()
  expect(screen.getByText('Matrix rank')).toBeInTheDocument()
  expect(screen.getByText('IM delivery unknown')).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Pause' }))
  await waitFor(() => expect(api.change).toHaveBeenCalledWith('pause', { agreement_id: 'a1' }))
})

it('saves a multi-step agreement using only its instructions and schedule', async () => {
  render(<StudyCompanion />)
  fireEvent.click(await screen.findByRole('button', { name: 'New agreement' }))
  expect(screen.queryByLabelText('Type')).not.toBeInTheDocument()
  const content = 'Review my progress, then give me two exercises.'
  fireEvent.change(screen.getByLabelText('Study task'), { target: { value: content } })
  fireEvent.click(screen.getByRole('button', { name: 'Save agreement' }))
  await waitFor(() =>
    expect(api.change).toHaveBeenCalledWith('create', {
      content,
      frequency: 'daily',
      at: '20:00',
      timezone: 'Asia/Shanghai',
      weekdays: [],
    })
  )
})

it('links to channel settings and leaves schedule edits available after a conflict', async () => {
  api.change.mockRejectedValueOnce(new Error('409'))
  render(<StudyCompanion />)
  fireEvent.click(await screen.findByRole('button', { name: 'Edit' }))
  fireEvent.click(screen.getByRole('button', { name: 'Save agreement' }))
  expect(await screen.findByRole('alert')).toHaveTextContent(
    'An existing scheduled task already covers this agreement.'
  )
  expect(screen.getByDisplayValue('Matrix rank')).toBeInTheDocument()
  expect(screen.getByText('companion.channels.title').closest('a')?.href).toContain('tab=channels')
  fireEvent.click(screen.getByRole('button', { name: 'Save settings' }))
  await waitFor(() =>
    expect(api.saveSettings).toHaveBeenCalledWith({
      ...contact,
    })
  )
})

it('turns off history search for all channels without submitting contact preferences', async () => {
  const updated = { ...example, settings: { ...example.settings, history_search: false } }
  api.state.mockResolvedValue(updated)
  api.saveSettings.mockResolvedValue(updated)
  render(<StudyCompanion />)
  const toggle = await screen.findByRole('switch', { name: 'Search past conversations' })
  expect(toggle).toBeChecked()
  fireEvent.change(screen.getByLabelText('Time zone'), { target: { value: 'Asia/Tokyo' } })
  fireEvent.click(toggle)
  await waitFor(() => expect(api.saveSettings).toHaveBeenCalledWith({ history_search: false }))
  await waitFor(() => expect(toggle).not.toBeChecked())
  expect(screen.getByLabelText('Time zone')).toHaveValue('Asia/Tokyo')
})

it('keeps channel notes, agreements and chat together, with a global view at home', async () => {
  window.sessionStorage.clear()
  const channels = [
    { topic: 'companion:main', name: '', notes: '', unread_count: 0 },
    {
      topic: 'companion:math',
      name: 'Math',
      notes: 'Matrices',
      unread_count: 1,
      latest_unread: 'cmp1',
    },
    { topic: 'companion:thesis', name: 'Thesis', notes: 'Outline', unread_count: 0 },
  ]
  const view = {
    ...example,
    channels,
    agreements: [{ ...example.agreements[0], topic: channels[1].topic }],
    tasks: [{ id: 'job', name: 'Run experiment', topic: channels[2].topic, enabled: true }],
  }
  api.open.mockResolvedValue(view)
  api.state.mockResolvedValue(view)
  const first = render(<StudyCompanion />)
  expect(await screen.findByText('Matrix rank')).toBeInTheDocument()
  expect(screen.getByText('Run experiment')).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Open Thesis' }))
  expect(screen.getByText('study/companion:thesis')).toBeInTheDocument()
  expect(screen.queryByText('Matrix rank')).not.toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: /^Math/ }))
  expect(screen.getByDisplayValue('Matrices')).toBeInTheDocument()
  expect(screen.queryByText('Run experiment')).not.toBeInTheDocument()
  first.unmount()
  render(<StudyCompanion />)
  expect(await screen.findByText('study/companion:math')).toBeInTheDocument()
  window.sessionStorage.clear()
})

it('opens a channel link ahead of the saved tab and remembers the next selection', async () => {
  const channels = [
    { topic: 'companion:main', name: '', notes: '', unread_count: 0 },
    { topic: 'companion:math', name: 'Math', notes: 'Matrices', unread_count: 0 },
  ]
  api.open.mockResolvedValue({ ...example, channels })
  window.sessionStorage.setItem('companion:study', 'companion:main')
  const original = window.location.href
  window.history.replaceState(null, '', '?session=companion_math')
  try {
    const view = render(<StudyCompanion />)
    expect(await screen.findByText('study/companion:math')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Main channel' }))
    view.unmount()
    render(<StudyCompanion />)
    expect(await screen.findByText('study/companion:main')).toBeInTheDocument()
  } finally {
    window.history.replaceState(null, '', original)
    window.sessionStorage.clear()
  }
})

it('authorizes check-ins for a single channel and revokes that version', async () => {
  const channel = {
    topic: 'companion:main',
    name: '',
    notes: '',
    archived: false,
    unread_count: 0,
    latest_unread: null,
  }
  const grant = {
    topic: channel.topic,
    content: 'Track the draft',
    at: '09:00',
    timezone: 'Asia/Shanghai',
    until: '2099-07-02T15:00',
  }
  const saved = {
    ...grant,
    status: 'active',
    revision: 2,
    id: 'attention:1',
    until_ms: 4086662400000,
  }
  api.open.mockResolvedValue({ ...example, channels: [channel], attention: [] })
  api.state.mockResolvedValue({ ...example, channels: [channel], attention: [saved] })
  render(<StudyCompanion />)
  fireEvent.click(await screen.findByRole('button', { name: 'New check-in' }))
  fireEvent.change(screen.getByLabelText('What should I keep an eye on?'), {
    target: { value: grant.content },
  })
  fireEvent.change(screen.getByLabelText('Permission ends'), { target: { value: grant.until } })
  expect(api.grantAttention).not.toHaveBeenCalled()
  fireEvent.click(screen.getByRole('button', { name: 'Allow check-ins' }))
  await waitFor(() => expect(api.grantAttention).toHaveBeenCalledWith(grant))
  fireEvent.click(await screen.findByRole('button', { name: 'Revoke permission' }))
  await waitFor(() => expect(api.changeAttention).toHaveBeenCalledWith(saved, 'revoke'))
})

it('sends conditional delivery only when the user selects it', async () => {
  render(<StudyCompanion />)
  fireEvent.click(await screen.findByRole('button', { name: 'New agreement' }))
  fireEvent.change(screen.getByLabelText('Study task'), { target: { value: 'Review' } })
  fireEvent.click(screen.getByLabelText('Notify only when needed'))
  fireEvent.click(screen.getByRole('button', { name: 'Save agreement' }))
  await waitFor(() =>
    expect(api.change).toHaveBeenCalledWith(
      'create',
      expect.objectContaining({ content: 'Review', delivery: 'conditional' })
    )
  )
})

it('only offers a follow-up on the confirmed occurrence in its channel', async () => {
  const a = {
    ...example.agreements[0],
    topic: example.main_session_key,
    revision: 3,
    can_authorize_once: true,
  }
  const once = { topic: a.topic, content: a.content, source: 'one', check_at_ms: null }
  api.open.mockResolvedValue({ ...example, agreements: [a] })
  api.state.mockResolvedValue({
    ...example,
    agreements: [{ ...a, can_authorize_once: false }],
    follow_ups: [once],
  })
  render(<StudyCompanion />)
  fireEvent.click(await screen.findByRole('button', { name: 'Allow one follow-up next time' }))
  await screen.findByText('One follow-up')
  expect(api.allowOnce).toHaveBeenCalledWith(a)
  expect(screen.queryByRole('button', { name: 'Allow one follow-up next time' })).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Revoke permission' }))
  await waitFor(() => expect(api.revokeOnce).toHaveBeenCalledWith(once))
})
