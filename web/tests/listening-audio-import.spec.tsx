import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, it, vi } from 'vitest'
import ListeningPage from '@/app/(workspace)/learning/language/listening/page'
import { ListeningWorkspace } from '@/app/(workspace)/learning/language/listening/ListeningWorkspace'
import { initI18n } from '@/i18n/init'
import { sessionRoute } from '@/lib/mastery-session'
import { getSession, type SessionDetail, type SessionSummary } from '@/lib/session-api'
import { notifySessionsChanged } from '@/lib/session-events'
import { requestJson } from '@/shared/api/client'
import type { YouTubeNamespace } from '@/lib/youtube-iframe-api'

vi.mock('@/shared/api/client', () => ({ requestJson: vi.fn() }))
vi.mock('@/lib/session-api', async importOriginal => ({
  ...await importOriginal<typeof import('@/lib/session-api')>(), getSession: vi.fn(),
}))
vi.mock('@/lib/session-events', async importOriginal => ({
  ...await importOriginal<typeof import('@/lib/session-events')>(), notifySessionsChanged: vi.fn(),
}))
const replace = vi.hoisted(() => vi.fn())
vi.mock('next/navigation', () => ({ useRouter: () => ({ replace }) }))

initI18n('en')

it('persists local audio and creates a separate conversation for a replacement video', async () => {
  const api = vi.mocked(requestJson)
  api.mockResolvedValueOnce({
    session_id: 'audio-session', media: { provider: 'local', kind: 'audio', name: 'Practice.MP3' },
  }).mockResolvedValueOnce({
    session_id: 'video-session', media: { provider: 'local', kind: 'video', name: 'clip.mp4' },
  })
  const user = userEvent.setup()
  const { container } = render(<ListeningPage />)
  const audioInput = container.querySelector<HTMLInputElement>('input[accept^="audio/"]')!
  const videoInput = container.querySelector<HTMLInputElement>('input[accept^="video/"]')!
  const localAudio = new File(['audio'], 'Practice.MP3')

  await user.upload(audioInput, localAudio)
  const importedAudio = await screen.findByLabelText<HTMLAudioElement>('Practice.MP3')
  expect(importedAudio).toHaveAttribute('src', '/api/listening/sessions/audio-session/media?dt_workspace=')
  Object.defineProperty(importedAudio, 'duration', { value: 60 })
  importedAudio.currentTime = 10
  fireEvent.loadedMetadata(importedAudio)
  expect(screen.getByRole('slider', { name: 'Playback position' })).toHaveAttribute('aria-valuetext', '0:10')
  expect(replace).toHaveBeenCalledWith('/learning/language/listening/audio-session?dt_workspace=')
  expect(notifySessionsChanged).toHaveBeenCalledTimes(1)
  expect(api.mock.calls[0][0]).toBe('/api/listening/sessions')
  const audioBody = api.mock.calls[0][1]?.body as FormData
  expect(audioBody.get('file')).toBe(localAudio)
  expect(audioBody.get('kind')).toBe('audio')

  await user.click(screen.getByRole('button', { name: 'Change material' }))
  await user.upload(videoInput, new File(['video'], 'clip.mp4', { type: 'video/mp4' }))
  expect(await screen.findByLabelText('clip.mp4')).toHaveAttribute('src', '/api/listening/sessions/video-session/media?dt_workspace=')
  expect(screen.getByRole('slider', { name: 'Playback position' })).toBeDisabled()
  expect(screen.getByRole('slider', { name: 'Playback position' })).toHaveAttribute('aria-valuetext', '0:00')
  expect(container.querySelector('audio')).toBeNull()
  expect(replace).toHaveBeenLastCalledWith('/learning/language/listening/video-session?dt_workspace=')
  expect(notifySessionsChanged).toHaveBeenCalledTimes(2)
  const videoBody = api.mock.calls[1][1]?.body as FormData
  expect(videoBody.get('request_id')).not.toBe(audioBody.get('request_id'))
})

it('switches from video captions to an audio link and lets the user retry playback', async () => {
  const api = vi.mocked(requestJson)
  const videoUrl = 'https://www.bilibili.com/video/BV1ab411C7mD/'
  const video = {
    provider: 'bilibili', video_id: 'BV1ab411C7mD', original_url: videoUrl, page: 1, start_seconds: 0,
  }
  const audioUrl = 'https://example.com/English%20Practice.M4A?token=sample'
  const audio = { provider: 'audio-link', name: 'English Practice.M4A', url: audioUrl }
  api.mockResolvedValueOnce(video).mockResolvedValueOnce({
    session_id: 'video', media: video,
  }).mockResolvedValueOnce({
    language: 'en', cues: [{ start_seconds: 2, text: 'Video caption' }],
  }).mockResolvedValueOnce({
    session_id: 'audio', media: audio,
  }).mockResolvedValueOnce({
    session_id: 'audio-retry', media: audio,
  })
  const user = userEvent.setup()
  const { container } = render(<ListeningPage />)

  async function importLink(url: string) {
    fireEvent.change(screen.getByRole('textbox', { name: 'Listening material link' }), { target: { value: url } })
    await user.click(screen.getByRole('button', { name: 'Import link' }))
  }

  await importLink(videoUrl)
  expect(await screen.findByText('Video caption')).toBeInTheDocument()
  expect(api).toHaveBeenCalledTimes(3)

  await user.click(screen.getByRole('button', { name: 'Change material' }))
  await importLink(audioUrl)
  expect(container.querySelector('audio')).toHaveAttribute('src', audioUrl)
  expect(screen.getByText('English Practice.M4A')).toBeInTheDocument()
  expect(screen.queryByText('Video caption')).not.toBeInTheDocument()
  expect(api).toHaveBeenCalledTimes(4)

  fireEvent.error(container.querySelector('audio')!)
  expect(screen.getByRole('alert')).toHaveTextContent('Could not play this audio')
  await user.click(screen.getByRole('button', { name: 'Change material' }))
  await importLink(audioUrl)
  await waitFor(() => expect(container.querySelector('audio')).toHaveAttribute('src', audioUrl))
  expect(replace).toHaveBeenLastCalledWith('/learning/language/listening/audio-retry?dt_workspace=')
})

it('clears imported subtitles when changing audio, even if a replacement file is still being read', async () => {
  vi.mocked(requestJson).mockResolvedValueOnce({
    session_id: 'first', media: { provider: 'audio-link', name: 'first.mp3', url: 'https://example.com/first.mp3' },
  }).mockResolvedValueOnce({
    session_id: 'second', media: { provider: 'audio-link', name: 'second.mp3', url: 'https://example.com/second.mp3' },
  })
  const user = userEvent.setup()
  const { container } = render(<ListeningPage />)

  async function importAudio(url: string) {
    fireEvent.change(screen.getByRole('textbox', { name: 'Listening material link' }), { target: { value: url } })
    await user.click(screen.getByRole('button', { name: 'Import link' }))
  }

  await importAudio('https://example.com/first.mp3')
  const subtitleInput = container.querySelector<HTMLInputElement>('input[accept=".vtt,.srt"]')!
  const file = new File(['WEBVTT\n\n00:01.000 --> 00:03.000\nFirst audio caption.'], 'first.vtt')
  await user.upload(subtitleInput, file)
  expect(await screen.findByText('First audio caption.')).toBeInTheDocument()

  const buffer = await file.arrayBuffer()
  let finishRead!: (value: ArrayBuffer) => void
  const pendingRead = new Promise<ArrayBuffer>(resolve => { finishRead = resolve })
  vi.spyOn(file, 'arrayBuffer').mockReturnValue(pendingRead)
  await user.upload(subtitleInput, file)
  expect(screen.getByRole('button', { name: 'Importing…' })).toBeDisabled()

  await user.click(screen.getByRole('button', { name: 'Change material' }))
  await importAudio('https://example.com/second.mp3')
  await act(async () => finishRead(buffer))

  expect(screen.queryByText('First audio caption.')).not.toBeInTheDocument()
  expect(screen.getByRole('status')).toHaveTextContent('No captions for this audio yet.')
  expect(requestJson).toHaveBeenCalledTimes(2)
})

it('opens the scoped listening material from a conversation in history', async () => {
  const preferences: SessionDetail['preferences'] = {
    listening_media: { provider: 'local', kind: 'audio', name: 'Review.wav', media_type: 'audio/wav', attachment_id: 'file' },
  }
  vi.mocked(getSession).mockResolvedValue({ preferences } as SessionDetail)
  const history = { session_id: 'listening-id', content_workspace_id: 'english', preferences } as SessionSummary
  expect(sessionRoute(history)).toBe('/learning/language/listening/listening-id?dt_workspace=english')

  render(<ListeningWorkspace sessionId="listening-id" />)
  expect(await screen.findByLabelText('Review.wav')).toHaveAttribute('src', '/api/listening/sessions/listening-id/media?dt_workspace=')
  expect(screen.getByRole('link', { name: 'Open chat session' })).toHaveAttribute('href', '/chat/listening-id?dt_workspace=')
  expect(getSession).toHaveBeenCalledWith('listening-id', expect.any(AbortSignal))
  expect(requestJson).not.toHaveBeenCalled()
})

it('controls audio playback and follows changes made in the native player', async () => {
  const preferences: SessionDetail['preferences'] = {
    listening_media: { provider: 'audio-link', name: 'Practice', url: 'https://example.com/practice.wav' },
  }
  vi.mocked(getSession).mockResolvedValue({ preferences } as SessionDetail)
  const user = userEvent.setup()
  render(<ListeningWorkspace sessionId="audio-controls" />)
  const audio = await screen.findByLabelText<HTMLAudioElement>('Practice')
  const progress = screen.getByRole<HTMLInputElement>('slider', { name: 'Playback position' })

  const play = vi.spyOn(audio, 'play').mockResolvedValue(undefined)
  const pause = vi.spyOn(audio, 'pause').mockImplementation(() => {})
  await user.click(screen.getByRole('button', { name: 'Play' }))
  expect(play).toHaveBeenCalledOnce()
  expect(progress).toBeDisabled()

  Object.defineProperties(audio, { duration: { value: 60 }, paused: { value: false } })
  audio.currentTime = 3
  fireEvent.play(audio)
  expect(progress).toHaveAttribute('aria-valuetext', '0:03')
  expect(progress).toHaveAttribute('max', '60')
  await user.click(screen.getByRole('button', { name: 'Pause' }))
  expect(pause).toHaveBeenCalledOnce()

  await user.click(screen.getByRole('button', { name: 'Go back 5 seconds' }))
  expect(audio.currentTime).toBe(0)
  fireEvent.seeked(audio)
  await user.click(screen.getByRole('button', { name: 'Go forward 5 seconds' }))
  expect(audio.currentTime).toBe(5)
  fireEvent.seeked(audio)

  Object.defineProperty(progress, 'setPointerCapture', { value: vi.fn() })
  fireEvent.pointerDown(progress, { button: 0, pointerId: 1 })
  fireEvent.change(progress, { target: { value: '42' } })
  expect(progress).toHaveAttribute('aria-valuetext', '0:42')
  expect(audio.currentTime).toBe(5)
  fireEvent.pointerUp(progress, { button: 0, pointerId: 1 })
  expect(audio.currentTime).toBe(42)

  const speed = screen.getByRole('button', { name: 'Playback speed 1×' })
  await user.click(speed)
  expect(screen.getByRole('menuitemradio', { name: '1×', checked: true })).toHaveFocus()
  await user.keyboard('{ArrowUp}{Enter}')
  expect(audio.playbackRate).toBe(0.75)
  expect(speed).toHaveFocus()
  expect(speed).toHaveAccessibleName('Playback speed 0.75×')
  expect(screen.queryByRole('menu', { name: 'Playback speed' })).not.toBeInTheDocument()
  act(() => { audio.playbackRate = 1.5 })
  expect(speed).toHaveAccessibleName('Playback speed 1.5×')
  await user.click(speed)
  expect(screen.getByRole('menuitemradio', { name: '1.5×', checked: true })).toHaveFocus()
  await user.keyboard('{Escape}')
  expect(speed).toHaveFocus()
  expect(speed).toHaveAttribute('aria-expanded', 'false')
})

it('uses the YouTube player state, time and available playback rates', async () => {
  const preferences: SessionDetail['preferences'] = {
    listening_media: { provider: 'youtube', video_id: 'example0000', original_url: 'https://youtu.be/example0000', page: 1, start_seconds: 0 },
  }
  vi.mocked(getSession).mockResolvedValue({ preferences } as SessionDetail)
  vi.mocked(requestJson).mockResolvedValue({ language: 'en', cues: [] })
  const player = {
    getCurrentTime: vi.fn(() => 20),
    getDuration: () => 60,
    getPlaybackRate: vi.fn(() => 1),
    getAvailablePlaybackRates: () => [0.5, 1, 1.5],
    seekTo: vi.fn(),
    setPlaybackRate: vi.fn(),
    playVideo: vi.fn(),
    pauseVideo: vi.fn(),
    destroy: vi.fn(),
  }
  const mount = vi.fn(function (_element: HTMLElement, _options: ConstructorParameters<YouTubeNamespace['Player']>[1]) {
    return player
  })
  vi.stubGlobal('YT', { Player: mount })

  try {
    const user = userEvent.setup()
    const { unmount } = render(<ListeningWorkspace sessionId="youtube-controls" />)
    await waitFor(() => expect(mount).toHaveBeenCalledOnce())
    const { events } = mount.mock.calls[0][1]
    act(() => events.onReady({ target: player }))

    const progress = screen.getByRole('slider', { name: 'Playback position' })
    expect(progress).toHaveAttribute('aria-valuetext', '0:20')
    const speed = screen.getByRole('button', { name: 'Playback speed 1×' })
    await user.click(speed)
    expect(screen.queryByRole('menuitemradio', { name: '0.75×' })).toBeNull()
    await user.click(screen.getByRole('menuitemradio', { name: '1.5×' }))
    expect(player.setPlaybackRate).toHaveBeenCalledWith(1.5)
    player.getPlaybackRate.mockReturnValue(1.5)
    act(() => events.onPlaybackRateChange?.({ data: 1.5 }))
    expect(speed).toHaveAccessibleName('Playback speed 1.5×')

    player.getCurrentTime.mockReturnValue(58)
    act(() => events.onStateChange?.({ data: 1 }))
    await user.click(screen.getByRole('button', { name: 'Go forward 5 seconds' }))
    expect(player.seekTo).toHaveBeenCalledWith(60, true)
    await user.click(screen.getByRole('button', { name: 'Pause' }))
    expect(player.pauseVideo).toHaveBeenCalledOnce()
    unmount()
    expect(player.destroy).toHaveBeenCalledOnce()
  } finally {
    vi.unstubAllGlobals()
  }
})
