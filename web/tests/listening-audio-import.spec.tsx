import { act, fireEvent, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, expect, it, vi } from 'vitest'
import ListeningPage from '@/app/(workspace)/learning/language/listening/page'
import { initI18n } from '@/i18n/init'
import { requestJson } from '@/shared/api/client'

vi.mock('@/shared/api/client', () => ({ requestJson: vi.fn() }))

initI18n('en')

afterEach(() => vi.unstubAllGlobals())

it('plays local audio and releases its object URL when switching to a local video', async () => {
  const createObjectURL = vi.fn().mockReturnValueOnce('blob:audio').mockReturnValueOnce('blob:video')
  const revokeObjectURL = vi.fn()
  vi.stubGlobal('URL', class extends URL {
    static createObjectURL = createObjectURL
    static revokeObjectURL = revokeObjectURL
  })
  const user = userEvent.setup()
  const { container, unmount } = render(<ListeningPage />)
  const audioInput = container.querySelector<HTMLInputElement>('input[accept^="audio/"]')!
  const videoInput = container.querySelector<HTMLInputElement>('input[accept^="video/"]')!
  const localAudio = new File(['audio'], 'Practice.MP3')

  await user.upload(audioInput, localAudio)
  expect(createObjectURL).toHaveBeenCalledWith(localAudio)
  expect(container.querySelector('audio')).toHaveAttribute('src', 'blob:audio')
  expect(screen.getByText('Practice.MP3')).toBeInTheDocument()

  await user.click(screen.getByRole('button', { name: 'Change material' }))
  await user.upload(videoInput, new File(['video'], 'clip.mp4', { type: 'video/mp4' }))
  expect(container.querySelector('audio')).toBeNull()
  expect(container.querySelector('video')).toHaveAttribute('src', 'blob:video')
  expect(revokeObjectURL).toHaveBeenCalledWith('blob:audio')
  expect(requestJson).not.toHaveBeenCalled()

  unmount()
  expect(revokeObjectURL).toHaveBeenCalledWith('blob:video')
})

it('switches from video captions to an audio link and lets the user retry playback', async () => {
  const api = vi.mocked(requestJson)
  const videoUrl = 'https://www.bilibili.com/video/BV1ab411C7mD/'
  api.mockResolvedValueOnce({
    provider: 'bilibili', video_id: 'BV1ab411C7mD', original_url: videoUrl, page: 1, start_seconds: 0,
  }).mockResolvedValueOnce({
    language: 'en', cues: [{ start_seconds: 2, text: 'Video caption' }],
  })
  const user = userEvent.setup()
  const { container } = render(<ListeningPage />)

  async function importLink(url: string) {
    fireEvent.change(screen.getByRole('textbox', { name: 'Listening material link' }), { target: { value: url } })
    await user.click(screen.getByRole('button', { name: 'Import link' }))
  }

  await importLink(videoUrl)
  expect(await screen.findByText('Video caption')).toBeInTheDocument()
  expect(api).toHaveBeenCalledTimes(2)

  const audioUrl = 'https://example.com/English%20Practice.M4A?token=sample'
  await user.click(screen.getByRole('button', { name: 'Change material' }))
  await importLink(audioUrl)
  expect(container.querySelector('audio')).toHaveAttribute('src', audioUrl)
  expect(screen.getByText('English Practice.M4A')).toBeInTheDocument()
  expect(screen.queryByText('Video caption')).not.toBeInTheDocument()
  expect(api).toHaveBeenCalledTimes(2)

  fireEvent.error(container.querySelector('audio')!)
  expect(screen.getByRole('alert')).toHaveTextContent('Could not play this audio')
  await user.click(screen.getByRole('button', { name: 'Change material' }))
  await importLink(audioUrl)
  expect(container.querySelector('audio')).toHaveAttribute('src', audioUrl)
})

it('clears imported subtitles when changing audio, even if a replacement file is still being read', async () => {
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
  expect(requestJson).not.toHaveBeenCalled()
})
