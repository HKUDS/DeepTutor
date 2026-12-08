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
  expect(await screen.findByLabelText('Practice.MP3')).toHaveAttribute('src', '/api/listening/sessions/audio-session/media?dt_workspace=')
  expect(replace).toHaveBeenCalledWith('/learning/language/listening/audio-session?dt_workspace=')
  expect(notifySessionsChanged).toHaveBeenCalledTimes(1)
  expect(api.mock.calls[0][0]).toBe('/api/listening/sessions')
  const audioBody = api.mock.calls[0][1]?.body as FormData
  expect(audioBody.get('file')).toBe(localAudio)
  expect(audioBody.get('kind')).toBe('audio')

  await user.click(screen.getByRole('button', { name: 'Change material' }))
  await user.upload(videoInput, new File(['video'], 'clip.mp4', { type: 'video/mp4' }))
  expect(await screen.findByLabelText('clip.mp4')).toHaveAttribute('src', '/api/listening/sessions/video-session/media?dt_workspace=')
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
