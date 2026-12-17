import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ListeningWorkspace } from '@/app/(workspace)/learning/language/listening/ListeningWorkspace'
import { initI18n } from '@/i18n/init'
import { getSessionOrganization, type SessionSummary } from '@/lib/session-api'
import { requestJson, requestVoid } from '@/shared/api/client'

vi.mock('@/shared/api/client', () => ({ requestJson: vi.fn(), requestVoid: vi.fn() }))
vi.mock('@/lib/session-api', async importOriginal => ({
  ...await importOriginal<typeof import('@/lib/session-api')>(),
  getSessionOrganization: vi.fn(),
}))
vi.mock('@/lib/session-events', async importOriginal => ({
  ...await importOriginal<typeof import('@/lib/session-events')>(),
  notifySessionsChanged: vi.fn(),
}))
vi.mock('next/navigation', () => ({ useRouter: () => ({ replace: vi.fn() }) }))

initI18n('en')

const SAMPLE_CUES = [
  { start_seconds: 0, end_seconds: 5, text: 'First sentence.' },
  { start_seconds: 8, end_seconds: 13, text: 'Second sentence.' },
  { start_seconds: 16, end_seconds: 22, text: 'Third sentence.' },
]

function setupMockMediaElement(media: HTMLMediaElement, duration = 60) {
  let paused = true
  let currentTime = 0
  let playbackRate = 1
  const playMock = vi.fn(() => {
    paused = false
    fireEvent.play(media)
    return Promise.resolve()
  })
  const pauseMock = vi.fn(() => {
    paused = true
    fireEvent.pause(media)
  })

  Object.defineProperty(media, 'duration', { configurable: true, get: () => duration })
  Object.defineProperty(media, 'paused', { configurable: true, get: () => paused })
  Object.defineProperty(media, 'ended', { configurable: true, get: () => false })
  Object.defineProperty(media, 'currentTime', {
    configurable: true,
    get: () => currentTime,
    set: (value: number) => {
      currentTime = value
      fireEvent.timeUpdate(media)
    },
  })
  Object.defineProperty(media, 'playbackRate', {
    configurable: true,
    get: () => playbackRate,
    set: (value: number) => {
      playbackRate = value
      fireEvent.rateChange(media)
    },
  })
  Object.defineProperty(media, 'play', { configurable: true, value: playMock })
  Object.defineProperty(media, 'pause', { configurable: true, value: pauseMock })

  fireEvent.loadedMetadata(media)
  return { playMock, pauseMock, getCurrentTime: () => currentTime, getPlaybackRate: () => playbackRate }
}

async function renderListeningSession(options: { withCaptions?: boolean; kind?: 'audio' | 'video' } = {}) {
  const { withCaptions = true, kind = 'audio' } = options
  const preferences: SessionSummary['preferences'] = {
    listening_media: {
      provider: 'local',
      kind,
      name: kind === 'audio' ? 'Practice.mp3' : 'Lesson.mp4',
      media_type: kind === 'audio' ? 'audio/mpeg' : 'video/mp4',
      attachment_id: 'file-1',
    },
  }
  vi.mocked(getSessionOrganization).mockResolvedValue({ preferences } as SessionSummary)
  vi.mocked(requestJson).mockImplementation(async (input) => {
    const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
    if (url.includes('/captions')) {
      return withCaptions ? { name: 'lesson.srt', cues: SAMPLE_CUES, offset_seconds: 0 } : null
    }
    if (url.includes('/speech-analysis')) {
      return { analyses: {} }
    }
    return null
  })

  render(<ListeningWorkspace sessionId="shortcuts-session" />)
  const media = await screen.findByLabelText<HTMLMediaElement>(kind === 'audio' ? 'Practice.mp3' : 'Lesson.mp4')
  const controls = setupMockMediaElement(media)
  if (withCaptions) {
    const captionsRegion = screen.getByRole('region', { name: 'Captions' })
    await within(captionsRegion).findByText('First sentence.')
  }
  return { media, ...controls }
}

beforeEach(() => {
  vi.mocked(requestJson).mockReset().mockResolvedValue(null)
  vi.mocked(requestVoid).mockReset().mockResolvedValue(undefined)
  vi.mocked(getSessionOrganization).mockReset()
})

describe('listening global shortcuts', () => {
  it('supports Space, arrows, R, L, H, [ / ], and A / B / Esc with captions', async () => {
    const { media, playMock, pauseMock, getCurrentTime, getPlaybackRate } = await renderListeningSession({ withCaptions: true })

    // Space toggles play / pause
    fireEvent.keyDown(window, { key: ' ', code: 'Space' })
    expect(playMock).toHaveBeenCalledTimes(1)
    fireEvent.keyDown(window, { key: ' ', code: 'Space' })
    expect(pauseMock).toHaveBeenCalledTimes(1)

    // ArrowRight / ArrowLeft jump between captions
    fireEvent.keyDown(window, { key: 'ArrowRight', code: 'ArrowRight' })
    expect(getCurrentTime()).toBe(8)
    fireEvent.keyDown(window, { key: 'ArrowRight', code: 'ArrowRight' })
    expect(getCurrentTime()).toBe(16)
    fireEvent.keyDown(window, { key: 'ArrowLeft', code: 'ArrowLeft' })
    expect(getCurrentTime()).toBe(8)

    // R replays current caption (also works from gap after a caption) and resumes playback
    media.currentTime = 14.5
    fireEvent.keyDown(window, { key: 'r', code: 'KeyR' })
    expect(getCurrentTime()).toBe(8)
    expect(playMock).toHaveBeenCalledTimes(2)

    // L toggles single-caption loop
    const loopButton = screen.getByRole('button', { name: 'Repeat current sentence' })
    expect(loopButton).toHaveAttribute('aria-pressed', 'false')
    fireEvent.keyDown(window, { key: 'l', code: 'KeyL' })
    expect(loopButton).toHaveAttribute('aria-pressed', 'true')
    fireEvent.keyDown(window, { key: 'l', code: 'KeyL' })
    expect(loopButton).toHaveAttribute('aria-pressed', 'false')

    // H toggles caption visibility
    expect(screen.getByRole('button', { name: 'Hide captions' })).toBeInTheDocument()
    fireEvent.keyDown(window, { key: 'h', code: 'KeyH' })
    expect(screen.getByRole('button', { name: 'Show captions' })).toBeInTheDocument()
    fireEvent.keyDown(window, { key: 'h', code: 'KeyH' })
    expect(screen.getByRole('button', { name: 'Hide captions' })).toBeInTheDocument()

    // [ and ] decrease / increase playback speed
    fireEvent.keyDown(window, { key: '[', code: 'BracketLeft' })
    expect(getPlaybackRate()).toBe(0.75)
    fireEvent.keyDown(window, { key: ']', code: 'BracketRight' })
    expect(getPlaybackRate()).toBe(1)
    fireEvent.keyDown(window, { key: ']', code: 'BracketRight' })
    expect(getPlaybackRate()).toBe(1.25)

    // A / B set range repeat endpoints and Esc exits range repeat
    media.currentTime = 1
    fireEvent.keyDown(window, { key: 'a', code: 'KeyA' })
    expect(screen.getByRole('group', { name: 'A–B repeat' })).toHaveAttribute('data-picking', 'end')

    media.currentTime = 17
    fireEvent.keyDown(window, { key: 'b', code: 'KeyB' })
    expect(screen.getByRole('group', { name: 'A–B repeat' })).not.toHaveAttribute('data-picking')
    expect(screen.getByRole('button', { name: 'A–B repeat' })).toHaveAttribute('data-active', 'true')
    expect(getCurrentTime()).toBe(0)

    fireEvent.keyDown(window, { key: 'Escape', code: 'Escape' })
    expect(screen.getByRole('button', { name: 'A–B repeat' })).toHaveAttribute('data-active', 'false')
  })

  it('falls back to ±5s skip on ArrowLeft / ArrowRight when there are no captions', async () => {
    const { media, getCurrentTime } = await renderListeningSession({ withCaptions: false })

    media.currentTime = 12
    fireEvent.keyDown(window, { key: 'ArrowRight', code: 'ArrowRight' })
    expect(getCurrentTime()).toBe(17)

    fireEvent.keyDown(window, { key: 'ArrowLeft', code: 'ArrowLeft' })
    expect(getCurrentTime()).toBe(12)
  })

  it('shows the shortcuts floating popover on hover and ? without blocking playback shortcuts', async () => {
    const user = userEvent.setup()
    const { playMock } = await renderListeningSession({ withCaptions: true })

    const trigger = screen.getByRole('button', { name: 'Keyboard shortcuts' })
    expect(screen.queryByRole('region', { name: 'Keyboard shortcuts' })).not.toBeInTheDocument()

    // Hover opens the floating popover without clicking
    await user.hover(trigger)
    const popover = screen.getByRole('region', { name: 'Keyboard shortcuts' })
    expect(popover).toBeVisible()
    expect(popover).toHaveTextContent('Space')
    expect(popover).toHaveTextContent('Play / pause')
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()

    // Playback shortcuts still work while viewing the floating popover
    fireEvent.keyDown(window, { key: ' ', code: 'Space' })
    expect(playMock).toHaveBeenCalledTimes(1)

    await user.unhover(trigger)
    await waitFor(() => {
      expect(screen.queryByRole('region', { name: 'Keyboard shortcuts' })).not.toBeInTheDocument()
    })

    // ? pins the floating popover and Escape closes it
    fireEvent.keyDown(window, { key: '?', code: 'Slash', shiftKey: true })
    expect(screen.getByRole('region', { name: 'Keyboard shortcuts' })).toBeVisible()

    fireEvent.keyDown(window, { key: 'Escape', code: 'Escape' })
    await waitFor(() => {
      expect(screen.queryByRole('region', { name: 'Keyboard shortcuts' })).not.toBeInTheDocument()
    })
  })

  it('does not hijack Space on buttons or Arrow keys on video subtitle mask handles', async () => {
    const user = userEvent.setup()
    const { playMock, getCurrentTime } = await renderListeningSession({ withCaptions: true, kind: 'video' })

    const loopButton = screen.getByRole('button', { name: 'Repeat current sentence' })
    fireEvent.keyDown(loopButton, { key: ' ', code: 'Space' })
    expect(playMock).not.toHaveBeenCalled()

    await user.click(screen.getByRole('button', { name: 'Mask embedded subtitles' }))
    const moveHandle = screen.getByRole('button', { name: 'Move subtitle mask' })
    fireEvent.keyDown(moveHandle, { key: 'ArrowRight', code: 'ArrowRight' })
    expect(getCurrentTime()).toBe(0)
  })
})

describe('dictation', () => {
  it('plays one cue and grades only on submit, without disclosing the answer', async () => {
    const { media, pauseMock, playMock } = await renderListeningSession()
    fireEvent.click(screen.getByRole('button', { name: 'Dictation' }))
    const fields = screen.getAllByRole('textbox') as HTMLInputElement[]
    expect(fields).toHaveLength(2)
    expect(fields.every(field => !field.value && !field.placeholder)).toBe(true)
    expect(fields[0]).toHaveFocus()
    expect(playMock).toHaveBeenCalled()
    media.currentTime = 1
    await new Promise(resolve => setTimeout(resolve, 40))
    media.currentTime = 5
    await waitFor(() => expect(pauseMock).toHaveBeenCalled())
    fireEvent.change(fields[0], { target: { value: 'Bad' } })
    fireEvent.change(fields[1], { target: { value: 'sentence' } })
    expect(screen.queryByRole('status')).toBeNull()
    fireEvent.keyDown(fields[1], { key: 'Enter' })
    expect(screen.getByRole('status')).toHaveTextContent('50%')
    expect(screen.queryByText('First sentence.')).toBeNull()
    fireEvent.keyDown(fields[0], { key: 'Tab' })
    expect(media.currentTime).toBe(0)
    expect(fields[0]).toHaveValue('Bad')
    expect(fields[1]).toHaveValue('sentence')
    fireEvent.change(fields[0], { target: { value: 'first' } })
    fireEvent.keyDown(fields[0], { key: 'Enter' })
    expect(screen.getByRole('status')).toHaveTextContent('100%')
    fireEvent.keyDown(fields[0], { key: 'Enter' })
    expect(media.currentTime).toBe(8)
    const secondFields = screen.getAllByRole('textbox') as HTMLInputElement[]
    expect(secondFields[0]).toHaveFocus()
    fireEvent.change(secondFields[0], { target: { value: 'Second' } })
    fireEvent.keyDown(secondFields[0], { key: 'Enter' })
    expect(screen.getByRole('status')).toHaveTextContent('50%')
    fireEvent.click(screen.getByRole('button', { name: 'Show answer' }))
    expect(screen.getAllByText('Second sentence.').length).toBeGreaterThan(0)
    expect(secondFields[0]).toHaveValue('Second')
    fireEvent.click(screen.getAllByRole('button', { name: 'Next sentence' })[0])
    await waitFor(() => expect(media.currentTime).toBe(16))
    fireEvent.click(screen.getByRole('button', { name: 'Listen and read' }))
    await waitFor(() => expect(requestVoid).toHaveBeenCalledWith('/api/listening/sessions/shortcuts-session/dictation',
      expect.objectContaining({ body: expect.stringContaining('"current":2') })))
    expect(screen.queryAllByRole('textbox')).toHaveLength(0)
  })
})

it('restores the selected cue and draft after reopening a listening session', async () => {
  const { media } = await renderListeningSession()
  fireEvent.click(screen.getByRole('button', { name: 'Dictation' }))
  fireEvent.click(screen.getAllByRole('button', { name: 'Next sentence' })[0])
  fireEvent.change(screen.getAllByRole('textbox')[0], { target: { value: 'unfinished' } })
  fireEvent.click(screen.getByRole('button', { name: 'Listen and read' }))
  await waitFor(() => expect(requestVoid).toHaveBeenCalled())
  const saved = JSON.parse(String(vi.mocked(requestVoid).mock.calls.at(-1)?.[1]?.body))
  const summary = await getSessionOrganization('shortcuts-session')
  vi.mocked(getSessionOrganization).mockResolvedValue({
    ...summary, preferences: { ...summary.preferences, listening_dictation: saved },
  })
  const reopened = render(<ListeningWorkspace sessionId="shortcuts-session" />)
  const view = within(reopened.container)
  const player = await view.findByLabelText<HTMLMediaElement>('Practice.mp3')
  expect(player).not.toBe(media)
  setupMockMediaElement(player)
  fireEvent.click(await view.findByRole('button', { name: 'Dictation' }))
  expect(view.getAllByRole('textbox')[0]).toHaveValue('unfinished')
  expect(view.getAllByRole('textbox')[1]).toHaveFocus()
  expect(player.currentTime).toBe(8)
})
