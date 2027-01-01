import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, expect, it, vi } from 'vitest'
import ListeningPage from '@/app/(shell)/(workspace)/learning/language/listening/page'
import { ListeningCaptionList } from '@/app/(shell)/(workspace)/learning/language/listening/ListeningCaptionList'
import { ListeningWorkspace } from '@/app/(shell)/(workspace)/learning/language/listening/ListeningWorkspace'
import { initI18n } from '@/i18n/init'
import { sessionRoute } from '@/lib/mastery-session'
import { getSessionOrganization, type SessionSummary } from '@/lib/session-api'
import { notifySessionsChanged } from '@/lib/session-events'
import { requestJson, requestVoid } from '@/shared/api/client'
import type { YouTubeNamespace } from '@/lib/youtube-iframe-api'

vi.mock('@/shared/api/client', () => ({ requestJson: vi.fn(), requestVoid: vi.fn() }))
vi.mock('@/lib/session-api', async importOriginal => ({
  ...await importOriginal<typeof import('@/lib/session-api')>(), getSessionOrganization: vi.fn(),
}))
vi.mock('@/lib/session-events', async importOriginal => ({
  ...await importOriginal<typeof import('@/lib/session-events')>(), notifySessionsChanged: vi.fn(),
}))
const replace = vi.hoisted(() => vi.fn())
vi.mock('next/navigation', () => ({ useRouter: () => ({ replace }) }))

initI18n('en')

beforeEach(() => {
  vi.mocked(requestJson).mockReset().mockResolvedValue(null)
  vi.mocked(requestVoid).mockReset().mockResolvedValue(undefined)
})

it('persists local audio and opens a listening session', async () => {
  const api = vi.mocked(requestJson)
  api.mockResolvedValueOnce({
    session_id: 'audio-session', media: { provider: 'local', kind: 'audio', name: 'Practice.MP3' },
  })
  const user = userEvent.setup()
  const { container } = render(<ListeningPage />)
  const audioInput = container.querySelector<HTMLInputElement>('input[accept^="audio/"]')!
  const localAudio = new File(['audio'], 'Practice.MP3')

  await user.upload(audioInput, localAudio)
  const importedAudio = await screen.findByLabelText<HTMLAudioElement>('Practice.MP3')
  expect(importedAudio).toHaveAttribute('src', '/api/listening/sessions/audio-session/media?dt_workspace=')
  expect(screen.getByRole('heading', { level: 1, name: 'Practice.MP3' })).toBeVisible()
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
  expect(screen.queryByRole('textbox', { name: 'Listening material link' })).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Change material' })).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'More actions' })).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Mask embedded subtitles' })).not.toBeInTheDocument()
})

it('opens a new listening session from a local video', async () => {
  const api = vi.mocked(requestJson)
  api.mockResolvedValueOnce({
    session_id: 'video-session', media: { provider: 'local', kind: 'video', name: 'clip.mp4' },
  })
  const user = userEvent.setup()
  const { container } = render(<ListeningPage />)
  const videoInput = container.querySelector<HTMLInputElement>('input[accept^="video/"]')!
  const file = new File(['video'], 'clip.mp4', { type: 'video/mp4' })

  await user.upload(videoInput, file)
  expect(await screen.findByLabelText('clip.mp4')).toHaveAttribute('src', '/api/listening/sessions/video-session/media?dt_workspace=')
  expect(screen.getByRole('slider', { name: 'Playback position' })).toBeDisabled()
  expect(screen.getByRole('slider', { name: 'Playback position' })).toHaveAttribute('aria-valuetext', '0:00')
  expect(replace).toHaveBeenCalledWith('/learning/language/listening/video-session?dt_workspace=')
  expect(notifySessionsChanged).toHaveBeenCalledOnce()
  const videoBody = api.mock.calls[0][1]?.body as FormData
  expect(videoBody.get('file')).toBe(file)
  expect(videoBody.get('kind')).toBe('video')
})

it('moves and resizes the video subtitle mask within the player and keeps its position when toggled', async () => {
  const preferences: SessionSummary['preferences'] = {
    listening_media: { provider: 'local', kind: 'video', name: 'Captioned.mp4', media_type: 'video/mp4', attachment_id: 'file' },
  }
  vi.mocked(getSessionOrganization).mockResolvedValue({ preferences } as SessionSummary)
  const user = userEvent.setup()
  render(<ListeningWorkspace sessionId="video-mask" />)

  const toggle = await screen.findByRole('button', { name: 'Mask embedded subtitles' })
  const controls = screen.getByRole('group', { name: 'Playback controls' })
  expect(controls).toContainElement(toggle)
  const skipGaps = screen.getByRole('button', { name: 'Skip gaps' })
  expect(toggle.parentElement?.parentElement).toContainElement(skipGaps)
  expect(skipGaps).toBeDisabled()
  expect(toggle.parentElement?.parentElement).toContainElement(screen.getByRole('button', { name: 'Playback speed 1×' }))
  expect(screen.getByLabelText('Captioned.mp4').parentElement?.nextElementSibling).toBe(controls)
  expect(toggle).toHaveAttribute('aria-pressed', 'false')
  await user.click(toggle)
  expect(toggle).toHaveAttribute('aria-pressed', 'true')

  const move = screen.getByRole('button', { name: 'Move subtitle mask' })
  const resize = screen.getByRole('button', { name: 'Resize subtitle mask' })
  const mask = move.parentElement!
  vi.spyOn(mask.parentElement!, 'getBoundingClientRect').mockReturnValue(new DOMRect(0, 0, 400, 200))
  Object.defineProperty(move, 'setPointerCapture', { value: vi.fn() })
  Object.defineProperty(resize, 'setPointerCapture', { value: vi.fn() })

  fireEvent.pointerDown(move, { pointerId: 1, button: 0, clientX: 100, clientY: 160 })
  fireEvent.pointerMove(move, { pointerId: 1, clientX: 140, clientY: 140 })
  fireEvent.pointerUp(move, { pointerId: 1 })
  expect(mask).toHaveStyle({ left: '24%', top: '62%' })

  fireEvent.pointerDown(resize, { pointerId: 1, button: 0, clientX: 384, clientY: 156 })
  fireEvent.pointerMove(resize, { pointerId: 1, clientX: 304, clientY: 176 })
  fireEvent.pointerUp(resize, { pointerId: 1 })
  expect(mask).toHaveStyle({ width: '52%', height: '26%' })

  fireEvent.keyDown(move, { key: 'ArrowRight', shiftKey: true })
  fireEvent.keyDown(resize, { key: 'ArrowDown', shiftKey: true })
  expect(mask).toHaveStyle({ left: '29%', height: '31%' })

  fireEvent.pointerDown(move, { pointerId: 2, button: 0, clientX: 140, clientY: 140 })
  fireEvent.pointerMove(move, { pointerId: 2, clientX: 500, clientY: 500 })
  fireEvent.pointerCancel(move, { pointerId: 2 })
  expect(mask).toHaveStyle({ left: '48%', top: '69%' })

  await user.click(toggle)
  expect(screen.queryByRole('button', { name: 'Move subtitle mask' })).not.toBeInTheDocument()
  await user.click(toggle)
  expect(screen.getByRole('button', { name: 'Move subtitle mask' }).parentElement).toHaveStyle({
    left: '48%', top: '69%', width: '52%', height: '31%',
  })
})

it('shows video captions and opens the original site from the listening header menu', async () => {
  const api = vi.mocked(requestJson)
  const videoUrl = 'https://www.bilibili.com/video/BV1ab411C7mD/'
  const video = {
    provider: 'bilibili', video_id: 'BV1ab411C7mD', original_url: videoUrl, page: 1, start_seconds: 0,
  }
  api.mockResolvedValueOnce(video).mockResolvedValueOnce({
    session_id: 'video', media: video,
  }).mockResolvedValueOnce(null).mockResolvedValueOnce({
    language: 'en', cues: [{ start_seconds: 2, text: 'Video caption' }],
  })
  const user = userEvent.setup()
  render(<ListeningPage />)

  fireEvent.change(screen.getByRole('textbox', { name: 'Listening material link' }), { target: { value: videoUrl } })
  await user.click(screen.getByRole('button', { name: 'Import link' }))
  expect(await screen.findByText('Video caption')).toBeInTheDocument()
  const maskToggle = screen.getByRole('button', { name: 'Mask embedded subtitles' })
  expect(maskToggle).toBeEnabled()
  const embedStage = screen.getByTitle('Video player').parentElement
  expect(embedStage?.nextElementSibling).toContainElement(maskToggle)
  expect(api).toHaveBeenCalledTimes(6)
  expect(api.mock.calls[4][0]).toBe('/api/listening/sessions/video/speech-analyses')
  expect(api.mock.calls[5][0]).toBe('/api/listening/sessions/video/translations?target_language=zh')
  expect(screen.queryByRole('heading', { name: 'Video player' })).not.toBeInTheDocument()
  expect(screen.queryByRole('link', { name: 'Open on original site' })).not.toBeInTheDocument()
  const menu = screen.getByRole('button', { name: 'More actions' })
  await user.click(menu)
  const original = screen.getByRole('menuitem', { name: 'Open on original site' })
  expect(original).toHaveFocus()
  expect(original).toHaveAttribute('href', videoUrl)
  expect(original).toHaveAttribute('target', '_blank')
  await user.keyboard('{Escape}')
  expect(menu).toHaveFocus()
  expect(menu).toHaveAttribute('aria-expanded', 'false')
})

it('imports a direct audio link and reports playback errors', async () => {
  const audioUrl = 'https://example.com/English%20Practice.M4A?token=sample'
  vi.mocked(requestJson).mockResolvedValueOnce({
    session_id: 'audio', media: { provider: 'audio-link', name: 'English Practice.M4A', url: audioUrl },
  })
  const user = userEvent.setup()
  render(<ListeningPage />)
  fireEvent.change(screen.getByRole('textbox', { name: 'Listening material link' }), { target: { value: audioUrl } })
  await user.click(screen.getByRole('button', { name: 'Import link' }))
  const audio = await screen.findByLabelText('English Practice.M4A')
  expect(audio).toHaveAttribute('src', audioUrl)
  expect(vi.mocked(requestJson).mock.calls.map(([path]) => path)).toEqual([
    '/api/listening/sessions',
    '/api/listening/sessions/audio/captions',
    '/api/listening/sessions/audio/captions/transcribe',
  ])
  fireEvent.error(audio)
  expect(screen.getByRole('alert')).toHaveTextContent('Could not play this audio')
})

it('keeps imported subtitles within the open listening session', async () => {
  vi.mocked(getSessionOrganization).mockImplementation(async id => ({
    preferences: { listening_media: { provider: 'audio-link', name: `${id}.mp3`, url: `https://example.com/${id}.mp3` } },
  }) as SessionSummary)
  const savedTracks = new Map<string, unknown>()
  vi.mocked(requestJson).mockImplementation(async path => savedTracks.get(String(path)) ?? null)
  vi.mocked(requestVoid).mockImplementation(async (path, options) => {
    if (options?.method === 'PUT') savedTracks.set(String(path), JSON.parse(String(options.body)))
    if (options?.method === 'DELETE') savedTracks.delete(String(path))
  })
  const user = userEvent.setup()
  const { container, rerender } = render(<ListeningWorkspace key="first" sessionId="first" />)
  await screen.findByLabelText('first.mp3')
  const subtitleInput = container.querySelector<HTMLInputElement>('input[accept=".vtt,.srt"]')!
  const file = new File(['WEBVTT\n\n00:01.000 --> 00:03.000\nFirst audio caption.'], 'first.vtt')
  await waitFor(() => expect(screen.getByRole('button', { name: 'Import captions' })).toBeEnabled())
  await user.upload(subtitleInput, file)
  expect(await screen.findByText('First audio caption.')).toBeInTheDocument()
  expect(savedTracks.get('/api/listening/sessions/first/captions')).toEqual({
    name: 'first.vtt',
    cues: [{ start_seconds: 1, end_seconds: 3, text: 'First audio caption.' }],
    offset_seconds: 0,
  })

  const buffer = await file.arrayBuffer()
  let finishRead!: (value: ArrayBuffer) => void
  const pendingRead = new Promise<ArrayBuffer>(resolve => { finishRead = resolve })
  vi.spyOn(file, 'arrayBuffer').mockReturnValue(pendingRead)
  await user.upload(subtitleInput, file)
  expect(screen.getByRole('status')).toHaveTextContent('Importing…')
  await user.click(screen.getByRole('button', { name: 'Caption options' }))
  expect(screen.getByRole('menuitem', { name: 'Replace captions' })).toHaveAttribute('aria-disabled', 'true')

  rerender(<ListeningWorkspace key="second" sessionId="second" />)
  await screen.findByLabelText('second.mp3')
  await act(async () => finishRead(buffer))

  expect(screen.queryByText('First audio caption.')).not.toBeInTheDocument()
  expect(screen.getByRole('status')).toHaveTextContent('No captions for this audio yet.')
  expect(requestVoid).toHaveBeenCalledOnce()

  rerender(<ListeningWorkspace key="first" sessionId="first" />)
  expect(await screen.findByText('First audio caption.')).toBeInTheDocument()
  vi.mocked(requestVoid).mockRejectedValueOnce(new Error('Unable to save'))
  await user.click(screen.getByRole('button', { name: 'Caption options' }))
  await user.click(screen.getByRole('menuitem', { name: 'Remove captions' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Could not save subtitle changes. Try again.')
  expect(screen.getByText('First audio caption.')).toBeInTheDocument()
  await user.click(screen.getByRole('button', { name: 'Caption options' }))
  await user.click(screen.getByRole('menuitem', { name: 'Remove captions' }))
  await waitFor(() => expect(screen.queryByText('First audio caption.')).not.toBeInTheDocument())
  rerender(<ListeningWorkspace key="first-reopened" sessionId="first" />)
  expect(await screen.findByText('No captions for this audio yet.')).toBeInTheDocument()
  expect(screen.queryByText('First audio caption.')).not.toBeInTheDocument()
})

it('opens the scoped listening material from a conversation in history', async () => {
  const preferences: SessionSummary['preferences'] = {
    listening_media: { provider: 'local', kind: 'audio', name: 'Review.wav', media_type: 'audio/wav', attachment_id: 'file' },
  }
  vi.mocked(getSessionOrganization).mockResolvedValue({ title: 'Morning review', preferences } as SessionSummary)
  const history = { session_id: 'listening-id', content_workspace_id: 'english', preferences } as SessionSummary
  expect(sessionRoute(history)).toBe('/learning/language/listening/listening-id?dt_workspace=english')

  render(<ListeningWorkspace sessionId="listening-id" />)
  expect(await screen.findByLabelText('Review.wav')).toHaveAttribute('src', '/api/listening/sessions/listening-id/media?dt_workspace=')
  expect(screen.getByRole('heading', { level: 1, name: 'Morning review' })).toBeVisible()
  expect(screen.queryByRole('link', { name: 'Open chat session' })).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Change material' })).not.toBeInTheDocument()
  expect(getSessionOrganization).toHaveBeenCalledWith('listening-id', undefined, expect.any(AbortSignal))
  expect(requestJson).toHaveBeenCalledWith('/api/listening/sessions/listening-id/captions', expect.objectContaining({ cache: 'no-store' }))
})

it('controls audio playback and follows changes made in the native player', async () => {
  const preferences: SessionSummary['preferences'] = {
    listening_media: { provider: 'audio-link', name: 'Practice', url: 'https://example.com/practice.wav' },
  }
  vi.mocked(getSessionOrganization).mockResolvedValue({ preferences } as SessionSummary)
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
  expect(progress.style.getPropertyValue('--playback-progress')).toBe('5%')
  expect(screen.getByText('0:03').parentElement).toHaveTextContent('0:03/ 1:00')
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
  expect(progress.style.getPropertyValue('--playback-progress')).toBe('70%')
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

it('follows video time and seeks only from caption timestamps without toggling playback', async () => {
  const preferences: SessionSummary['preferences'] = {
    listening_media: { provider: 'local', kind: 'video', name: 'Dialogue.mp4', media_type: 'video/mp4', attachment_id: 'file' },
  }
  vi.mocked(getSessionOrganization).mockResolvedValue({ preferences } as SessionSummary)
  vi.mocked(requestJson).mockResolvedValueOnce({
    name: 'dialogue.srt',
    cues: [
      { start_seconds: 1.25, end_seconds: 4, text: 'First line.\n第一句。' },
      { start_seconds: 8, end_seconds: 11, text: 'Second line.' },
      { start_seconds: 15, end_seconds: 18, text: 'Near the edge.' },
      { start_seconds: 19, end_seconds: 22, text: 'After scrolling.' },
      { start_seconds: 39.5, end_seconds: 46, text: 'Last line.' },
    ],
  })
  const user = userEvent.setup()
  render(<ListeningWorkspace sessionId="video-captions" />)
  const video = await screen.findByLabelText<HTMLVideoElement>('Dialogue.mp4')
  const original = await screen.findByText('First line.')
  const translation = screen.getByText('第一句。')
  const first = original.closest('li')!
  const second = screen.getByText('Second line.').closest('li')!
  const nearEdge = screen.getByText('Near the edge.').closest('li')!
  const afterScroll = screen.getByText('After scrolling.').closest('li')!
  const last = screen.getByText('Last line.').closest('li')!
  const captions = first.parentElement!
  const scrollTo = vi.fn(({ top }) => { captions.scrollTop = Math.min(top, captions.scrollHeight - captions.clientHeight) })
  Object.defineProperties(captions, {
    clientHeight: { value: 200 },
    scrollHeight: { get: () => 360 + (Number.parseFloat(captions.style.getPropertyValue('--caption-scroll-tail')) || 0) },
    scrollTo: { value: scrollTo },
  })
  const rowPositions = [[first, 55], [second, 135], [nearEdge, 155], [afterScroll, 195], [last, 320]] as const
  for (const [row, offset] of rowPositions) {
    vi.spyOn(row, 'getBoundingClientRect').mockImplementation(() => new DOMRect(0, offset - captions.scrollTop, 300, 40))
  }
  const play = vi.spyOn(video, 'play').mockResolvedValue(undefined)
  const pause = vi.spyOn(video, 'pause').mockImplementation(() => {})
  Object.defineProperties(video, { duration: { value: 60 }, paused: { value: true, writable: true } })
  fireEvent.loadedMetadata(video)

  await user.click(screen.getByText('First line.'))
  expect(video.currentTime).toBe(0)
  await user.click(screen.getByRole('button', { name: 'Jump to 0:01' }))
  expect(video.currentTime).toBe(1.25)
  fireEvent.seeked(video)
  expect(first).toHaveAttribute('aria-current', 'true')
  expect(captions.style.getPropertyValue('--caption-progress')).toBe('0')
  expect(scrollTo).not.toHaveBeenCalled()

  await user.hover(screen.getByRole('button', { name: 'Hide captions' }))
  await user.click(screen.getByRole('menuitemradio', { name: 'Hide original' }))
  expect(original).toHaveClass('blur-[5px]', 'group-hover/caption:blur-none')
  expect(original).toHaveAttribute('aria-hidden', 'true')
  expect(translation).not.toHaveClass('blur-[5px]')

  await user.hover(screen.getByRole('button', { name: 'Show captions' }))
  await user.click(screen.getByRole('menuitemradio', { name: 'Hide translation' }))
  expect(original).not.toHaveClass('blur-[5px]')
  expect(translation).toHaveClass('blur-[5px]', 'group-hover/caption:blur-none')
  expect(translation).toHaveAttribute('aria-hidden', 'true')

  await user.hover(screen.getByRole('button', { name: 'Show captions' }))
  await user.click(screen.getByRole('menuitemradio', { name: 'Hide all' }))
  expect(original.parentElement).toHaveClass('blur-[5px]', 'group-hover/caption:blur-none')
  expect(original.parentElement).toHaveAttribute('aria-hidden', 'true')
  expect(translation.parentElement).toBe(original.parentElement)
  expect(first).not.toHaveClass('blur-[5px]')
  expect(screen.getByRole('button', { name: 'Jump to 0:01' })).toBeEnabled()
  expect(captions.style.getPropertyValue('--caption-progress')).toBe('0')

  // Clicking the eye button directly restores all captions in one click.
  await user.click(screen.getByRole('button', { name: 'Show captions' }))
  expect(original.parentElement).not.toHaveClass('blur-[5px]')
  expect(original.parentElement).not.toHaveAttribute('aria-hidden')
  expect(original).not.toHaveClass('blur-[5px]')
  expect(translation).not.toHaveClass('blur-[5px]')

  const requestFrame = vi.spyOn(window, 'requestAnimationFrame').mockReturnValue(42)
  const cancelFrame = vi.spyOn(window, 'cancelAnimationFrame')
  Object.defineProperty(video, 'paused', { value: false })
  fireEvent.play(video)
  const fill = first.querySelector<HTMLElement>('[aria-hidden="true"]')!
  video.currentTime = 2.625
  requestFrame.mock.lastCall![0](100)
  expect(fill.style.getPropertyValue('--caption-progress')).toBe('0.5')
  expect(captions.style.getPropertyValue('--caption-progress')).toBe('0')
  Object.defineProperty(video, 'paused', { value: true })
  fireEvent.pause(video)
  expect(cancelFrame).toHaveBeenCalledWith(42)
  expect(fill.style.getPropertyValue('--caption-progress')).toBe('')
  expect(captions.style.getPropertyValue('--caption-progress')).toBe('0.5')
  requestFrame.mockRestore()

  Object.defineProperty(video, 'paused', { value: false })
  video.currentTime = 3
  fireEvent.timeUpdate(video)
  await user.click(screen.getByRole('button', { name: 'Go forward 5 seconds' }))
  fireEvent.seeked(video)
  expect(second).toHaveAttribute('aria-current', 'true')
  await user.click(screen.getByRole('button', { name: 'Go back 5 seconds' }))
  fireEvent.seeked(video)
  expect(first).toHaveAttribute('aria-current', 'true')
  expect(scrollTo).not.toHaveBeenCalled()

  video.currentTime = 15
  fireEvent.timeUpdate(video)
  expect(nearEdge).toHaveAttribute('aria-current', 'true')
  expect(scrollTo).toHaveBeenCalledExactlyOnceWith({ top: 155, behavior: 'smooth' })

  video.currentTime = 19
  fireEvent.timeUpdate(video)
  expect(afterScroll).toHaveAttribute('aria-current', 'true')
  expect(scrollTo).toHaveBeenCalledTimes(1)

  const progress = screen.getByRole('slider', { name: 'Playback position' })
  Object.defineProperty(progress, 'setPointerCapture', { value: vi.fn() })
  fireEvent.pointerDown(progress, { button: 0, pointerId: 1 })
  fireEvent.change(progress, { target: { value: '42' } })
  fireEvent.pointerUp(progress, { button: 0, pointerId: 1 })
  fireEvent.seeked(video)
  expect(last).toHaveAttribute('aria-current', 'true')
  expect(scrollTo).toHaveBeenCalledTimes(2)
  expect(scrollTo).toHaveBeenLastCalledWith({ top: 320, behavior: 'smooth' })
  expect(last.getBoundingClientRect().top).toBe(0)

  await user.click(screen.getByRole('button', { name: 'Jump to 0:39' }))
  expect(video.currentTime).toBe(39.5)
  fireEvent.seeked(video)
  expect(captions.style.getPropertyValue('--caption-progress')).toBe('0')
  expect(play).not.toHaveBeenCalled()
  expect(pause).not.toHaveBeenCalled()
  video.currentTime = 46
  fireEvent.timeUpdate(video)
  expect(last).not.toHaveAttribute('aria-current')
  expect(captions.style.getPropertyValue('--caption-progress')).toBe('')

  video.currentTime = 8
  fireEvent.seeked(video)
  expect(second).toHaveAttribute('aria-current', 'true')
  expect(scrollTo).toHaveBeenLastCalledWith({ top: 135, behavior: 'smooth' })
})

it('lets manual caption scrolling take over and follows the latest cue after three idle seconds', () => {
  vi.useFakeTimers()
  try {
    const cues = [
      { start_seconds: 1, end_seconds: 4, text: 'First line' },
      { start_seconds: 8, end_seconds: 11, text: 'Second line' },
      { start_seconds: 15, end_seconds: 18, text: 'Third line' },
    ]
    const captionsAt = (time: number) => <ListeningCaptionList cues={cues} time={time} duration={18} textHidden={false} />
    const { rerender } = render(captionsAt(1))
    const list = screen.getByRole('list')
    const scrollTo = vi.fn()
    Object.defineProperties(list, {
      clientHeight: { value: 200 },
      scrollHeight: { value: 600 },
      scrollTo: { value: scrollTo },
    })
    for (const [index, row] of screen.getAllByRole('listitem').entries()) {
      const offset = [20, 220, 340][index]
      vi.spyOn(row, 'getBoundingClientRect').mockImplementation(() => new DOMRect(0, offset - list.scrollTop, 300, 40))
    }

    rerender(captionsAt(8))
    expect(scrollTo).toHaveBeenCalledExactlyOnceWith({ top: 220, behavior: 'smooth' })
    list.scrollTop = 100
    fireEvent.scroll(list)
    list.scrollTop = 180
    fireEvent.scroll(list)

    fireEvent.wheel(list, { deltaY: -100 })
    expect(scrollTo).toHaveBeenLastCalledWith({ top: 180, behavior: 'instant' })
    scrollTo.mockClear()
    rerender(captionsAt(15))
    expect(screen.getByText('Third line').closest('li')).toHaveAttribute('aria-current', 'true')
    act(() => vi.advanceTimersByTime(2_000))
    expect(scrollTo).not.toHaveBeenCalled()

    list.scrollTop = 90
    fireEvent.scroll(list)
    act(() => vi.advanceTimersByTime(2_999))
    expect(scrollTo).not.toHaveBeenCalled()

    rerender(captionsAt(8))
    act(() => vi.advanceTimersByTime(1))
    expect(scrollTo).toHaveBeenCalledExactlyOnceWith({ top: 220, behavior: 'smooth' })
    list.scrollTop = 220
    fireEvent.scroll(list)

    rerender(captionsAt(1))
    expect(scrollTo).toHaveBeenLastCalledWith({ top: 20, behavior: 'smooth' })
  } finally {
    vi.useRealTimers()
  }
})

it('loops the selected caption through its end, including at the end of the video', async () => {
  const preferences: SessionSummary['preferences'] = {
    listening_media: { provider: 'local', kind: 'video', name: 'Repeat.mp4', media_type: 'video/mp4', attachment_id: 'file' },
  }
  vi.mocked(getSessionOrganization).mockResolvedValue({ preferences } as SessionSummary)
  vi.mocked(requestJson).mockResolvedValueOnce({
    name: 'repeat.srt',
    cues: [
      { start_seconds: 3.25, end_seconds: 5.5, text: 'Repeat this line.' },
      { start_seconds: 6, end_seconds: 8, text: 'Repeat the last line.' },
    ],
  })
  const pendingFrames = new Map<number, FrameRequestCallback>()
  let frameId = 0
  vi.spyOn(window, 'requestAnimationFrame').mockImplementation(callback => {
    pendingFrames.set(++frameId, callback)
    return frameId
  })
  vi.spyOn(window, 'cancelAnimationFrame').mockImplementation(id => { pendingFrames.delete(id) })
  const drawFrame = () => {
    const callbacks = [...pendingFrames.values()]
    pendingFrames.clear()
    act(() => { for (const callback of callbacks) callback(100) })
  }

  const user = userEvent.setup()
  render(<ListeningWorkspace sessionId="repeat-video" />)
  const video = await screen.findByLabelText<HTMLVideoElement>('Repeat.mp4')
  const repeat = await screen.findByRole('button', { name: 'Repeat current sentence' })
  expect(repeat).toBeDisabled()
  Object.defineProperties(video, { duration: { value: 8 }, paused: { value: true, writable: true }, ended: { value: false, writable: true } })
  const play = vi.spyOn(video, 'play').mockResolvedValue(undefined)
  video.currentTime = 4
  fireEvent.loadedMetadata(video)

  await user.click(repeat)
  expect(repeat).toHaveAttribute('aria-pressed', 'true')
  expect(video.currentTime).toBe(3.25)
  expect(play).toHaveBeenCalledOnce()
  fireEvent.seeking(video)
  Object.defineProperty(video, 'paused', { value: false })
  fireEvent.play(video)
  for (const time of [5.5, 5.6]) {
    video.currentTime = time
    drawFrame()
    expect(video.currentTime).toBe(3.25)
    fireEvent.seeking(video)
    expect(repeat).toHaveAttribute('aria-pressed', 'true')
  }

  Object.defineProperty(video, 'paused', { value: true })
  fireEvent.pause(video)
  expect(repeat).toHaveAttribute('aria-pressed', 'true')
  expect(pendingFrames.size).toBe(0)
  await user.click(repeat)
  expect(repeat).toHaveAttribute('aria-pressed', 'false')

  video.currentTime = 7
  fireEvent.seeked(video)
  Object.defineProperty(video, 'paused', { value: false })
  fireEvent.play(video)
  await user.click(repeat)
  expect(video.currentTime).toBe(6)
  fireEvent.seeking(video)
  video.currentTime = 8
  Object.defineProperties(video, { paused: { value: true }, ended: { value: true } })
  fireEvent.ended(video)
  expect(video.currentTime).toBe(6)
  expect(play).toHaveBeenCalledTimes(2)

  await user.click(screen.getByRole('button', { name: 'Jump to 0:03' }))
  expect(repeat).toHaveAttribute('aria-pressed', 'false')
  expect(video.currentTime).toBe(3.25)

  Object.defineProperties(video, { paused: { value: false }, ended: { value: false } })
  fireEvent.play(video)
  await user.click(repeat)
  expect(repeat).toHaveAttribute('aria-pressed', 'true')
  const rangeRepeat = screen.getByRole('button', { name: 'A–B repeat' })
  await user.click(rangeRepeat)
  await user.click(screen.getByRole('button', { name: 'A · 0:03' }))
  await user.click(screen.getByRole('button', { name: 'B · 0:06' }))
  expect(rangeRepeat).toHaveAttribute('data-active', 'true')
  expect(repeat).toHaveAttribute('aria-pressed', 'false')
  await user.click(repeat)
  expect(rangeRepeat).toHaveAttribute('data-active', 'false')
  expect(repeat).toHaveAttribute('aria-pressed', 'true')
})

it('repeats from the start of the first selected subtitle through the end of the last', async () => {
  const preferences: SessionSummary['preferences'] = {
    listening_media: { provider: 'local', kind: 'video', name: 'Range.mp4', media_type: 'video/mp4', attachment_id: 'file' },
  }
  vi.mocked(getSessionOrganization).mockResolvedValue({ preferences } as SessionSummary)
  vi.mocked(requestJson).mockResolvedValueOnce({
    name: 'range.srt',
    cues: [
      { start_seconds: 2, end_seconds: 4, text: 'Before the range.' },
      { start_seconds: 8, end_seconds: 9.5, text: 'First selected subtitle.' },
      { start_seconds: 11, end_seconds: 12.5, text: 'Last selected subtitle.' },
      { start_seconds: 15, end_seconds: 17, text: 'After the range.' },
    ],
  })
  const user = userEvent.setup()
  render(<ListeningWorkspace sessionId="range-repeat" />)
  const video = await screen.findByLabelText<HTMLVideoElement>('Range.mp4')
  const trigger = await screen.findByRole('button', { name: 'A–B repeat' })
  const captions = screen.getByRole('region', { name: 'Captions' })
  expect(captions).toContainElement(trigger)
  expect(screen.getByRole('group', { name: 'Playback controls' })).not.toContainElement(trigger)
  Object.defineProperties(video, { duration: { value: 40 }, paused: { value: true, writable: true } })
  const play = vi.spyOn(video, 'play').mockResolvedValue(undefined)
  const pause = vi.spyOn(video, 'pause').mockImplementation(() => {})
  const requestFrame = vi.spyOn(window, 'requestAnimationFrame').mockReturnValue(7)
  video.currentTime = 5
  fireEvent.loadedMetadata(video)

  await user.click(trigger)
  expect(screen.getByRole('button', { name: 'Cancel' })).toBeInTheDocument()
  expect(screen.getAllByRole('slider')).toHaveLength(1)
  await user.click(screen.getByRole('button', { name: 'A · 0:08' }))
  expect(screen.getByRole('button', { name: 'B · 0:02' })).toBeEnabled()

  const endCandidate = screen.getByRole('button', { name: 'B · 0:11' })
  await user.hover(endCandidate)
  expect(endCandidate.closest('li')).toHaveAttribute('data-preview-range', 'true')

  await user.click(endCandidate)
  expect(trigger).toHaveAttribute('aria-expanded', 'false')
  expect(trigger).toHaveAttribute('data-active', 'true')
  expect(video.currentTime).toBe(8)
  expect(play).toHaveBeenCalledOnce()
  fireEvent.seeking(video)

  expect(screen.getByRole('button', { name: 'A · Start subtitle' })).toHaveTextContent('0:08')
  expect(screen.getByRole('button', { name: 'B · End subtitle' })).toHaveTextContent('0:12')

  await user.click(screen.getByRole('button', { name: 'Skip gaps' }))
  Object.defineProperty(video, 'paused', { value: false })
  fireEvent.play(video)
  video.currentTime = 9.5
  act(() => requestFrame.mock.lastCall![0](100))
  expect(video.currentTime).toBe(11)
  video.currentTime = 12.5
  act(() => requestFrame.mock.lastCall![0](120))
  expect(video.currentTime).toBe(8)
  fireEvent.seeking(video)

  await user.click(screen.getByRole('button', { name: 'B · End subtitle' }))
  await user.click(screen.getByRole('button', { name: 'B · 0:02' }))
  expect(video.currentTime).toBe(2)
  expect(screen.getByRole('button', { name: 'A · Start subtitle' })).toHaveTextContent('0:02')
  expect(screen.getByRole('button', { name: 'B · End subtitle' })).toHaveTextContent('0:09')

  await user.click(screen.getByRole('button', { name: 'Stop repeat' }))
  expect(trigger).toHaveAttribute('data-active', 'false')
  expect(pause).not.toHaveBeenCalled()
})

it('skips long subtitle gaps while playing and leaves overlapping cues and short gaps alone', async () => {
  const preferences: SessionSummary['preferences'] = {
    listening_media: { provider: 'local', kind: 'video', name: 'Skip gaps.mp4', media_type: 'video/mp4', attachment_id: 'file' },
  }
  vi.mocked(getSessionOrganization).mockResolvedValue({ preferences } as SessionSummary)
  vi.mocked(requestJson).mockResolvedValueOnce({
    name: 'gaps.srt',
    cues: [
      { start_seconds: 3, end_seconds: 5, text: 'First subtitle.' },
      { start_seconds: 8, end_seconds: 12, text: 'Second subtitle.' },
      { start_seconds: 10, end_seconds: 13, text: 'Overlapping subtitle.' },
      { start_seconds: 14.25, end_seconds: 16, text: 'After a short gap.' },
      { start_seconds: 19, end_seconds: 22, text: 'Final subtitle.' },
    ],
  })
  const user = userEvent.setup()
  render(<ListeningWorkspace sessionId="skip-gaps" />)
  const video = await screen.findByLabelText<HTMLVideoElement>('Skip gaps.mp4')
  const skip = screen.getByRole('button', { name: 'Skip gaps' })
  await screen.findByText('First subtitle.')
  Object.defineProperties(video, { duration: { value: 25 }, paused: { value: true, writable: true } })
  fireEvent.loadedMetadata(video)
  const play = vi.spyOn(video, 'play').mockResolvedValue(undefined)
  const requestFrame = vi.spyOn(window, 'requestAnimationFrame').mockReturnValue(7)

  await user.click(skip)
  expect(skip).toHaveAttribute('aria-pressed', 'true')
  expect(video.currentTime).toBe(0)
  expect(play).not.toHaveBeenCalled()
  Object.defineProperty(video, 'paused', { value: false })
  fireEvent.play(video)

  for (const [before, after] of [[0, 3], [4.9, 4.9], [5, 8], [12.5, 12.5], [13.1, 13.1], [16, 19], [22, 22]]) {
    video.currentTime = before
    act(() => requestFrame.mock.lastCall![0](100))
    expect(video.currentTime).toBe(after)
  }

  await user.click(skip)
  expect(skip).toHaveAttribute('aria-pressed', 'false')
  video.currentTime = 6
  fireEvent.timeUpdate(video)
  expect(video.currentTime).toBe(6)
})

it('navigates to adjacent captions through gaps and exits a loop when jumping into an overlapping cue', async () => {
  const preferences: SessionSummary['preferences'] = {
    listening_media: { provider: 'local', kind: 'video', name: 'Adjacent.mp4', media_type: 'video/mp4', attachment_id: 'file' },
  }
  vi.mocked(getSessionOrganization).mockResolvedValue({ preferences } as SessionSummary)
  vi.mocked(requestJson).mockResolvedValueOnce({
    name: 'adjacent.srt',
    cues: [
      { start_seconds: 2, end_seconds: 4, text: 'First sentence.' },
      { start_seconds: 9, end_seconds: 12, text: 'Second sentence.' },
      { start_seconds: 11, end_seconds: 13, text: 'Last playable sentence.' },
      { start_seconds: 18, end_seconds: 20, text: 'Outside the video.' },
    ],
  })
  const user = userEvent.setup()
  render(<ListeningWorkspace sessionId="adjacent-captions" />)
  const video = await screen.findByLabelText<HTMLVideoElement>('Adjacent.mp4')
  Object.defineProperty(video, 'duration', { value: 15 })
  fireEvent.loadedMetadata(video)
  const play = vi.spyOn(video, 'play').mockResolvedValue(undefined)
  const previous = await screen.findByRole('button', { name: 'Previous sentence' })
  const next = screen.getByRole('button', { name: 'Next sentence' })
  const controls = screen.getByRole('group', { name: 'Playback controls' })
  const captions = screen.getByRole('region', { name: 'Captions' })
  expect(controls).toContainElement(previous)
  expect(controls).toContainElement(next)
  expect(captions).not.toContainElement(next)
  const playButton = screen.getByRole('button', { name: 'Play' })
  expect(previous.parentElement?.parentElement).toBe(playButton.parentElement?.parentElement)
  expect(next.parentElement?.parentElement).toBe(playButton.parentElement?.parentElement)
  expect(previous.compareDocumentPosition(playButton) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  expect(playButton.compareDocumentPosition(next) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()

  expect(previous).toBeDisabled()
  await user.click(next)
  expect(video.currentTime).toBe(2)
  fireEvent.seeked(video)
  expect(previous).toBeDisabled()

  video.currentTime = 7
  fireEvent.timeUpdate(video)
  await user.click(previous)
  expect(video.currentTime).toBe(2)
  fireEvent.seeked(video)

  video.currentTime = 7
  fireEvent.timeUpdate(video)
  await user.click(next)
  expect(video.currentTime).toBe(9)
  fireEvent.seeked(video)
  await user.click(previous)
  expect(video.currentTime).toBe(2)
  fireEvent.seeked(video)
  expect(play).not.toHaveBeenCalled()

  video.currentTime = 9
  fireEvent.seeked(video)
  const repeat = screen.getByRole('button', { name: 'Repeat current sentence' })
  await user.click(repeat)
  expect(repeat).toHaveAttribute('aria-pressed', 'true')
  await user.click(next)
  expect(repeat).toHaveAttribute('aria-pressed', 'false')
  expect(video.currentTime).toBe(11)
  fireEvent.seeked(video)
  expect(next).toBeDisabled()
  expect(play).toHaveBeenCalledOnce()
})

it('uses the YouTube player state, time and available playback rates', async () => {
  const preferences: SessionSummary['preferences'] = {
    listening_media: { provider: 'youtube', video_id: 'example0000', original_url: 'https://youtu.be/example0000', page: 1, start_seconds: 0 },
  }
  vi.mocked(getSessionOrganization).mockResolvedValue({ preferences } as SessionSummary)
  vi.mocked(requestJson).mockResolvedValueOnce(null).mockResolvedValueOnce({
    language: 'en', cues: [
      { start_seconds: 5, end_seconds: 9, text: 'Early cue.' },
      { start_seconds: 20, end_seconds: 23, text: 'Current cue.' },
      { start_seconds: 32, end_seconds: 35, text: 'Later cue.' },
      { start_seconds: 45, end_seconds: 48, text: 'Last cue.' },
    ],
  })
  const player = {
    getCurrentTime: vi.fn(() => 20),
    getDuration: () => 60,
    getPlaybackRate: vi.fn(() => 1),
    getAvailablePlaybackRates: () => [0.5, 1, 1.5],
    cueVideoById: vi.fn(),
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
    expect((await screen.findByText('Current cue.')).closest('li')).toHaveAttribute('aria-current', 'true')
    await user.click(screen.getByRole('button', { name: 'Jump to 0:05' }))
    expect(player.cueVideoById).toHaveBeenCalledWith('example0000', 5)
    expect(player.seekTo).not.toHaveBeenCalled()
    expect(progress).toHaveAttribute('aria-valuetext', '0:05')
    expect(screen.getByText('Early cue.').closest('li')).toHaveAttribute('aria-current', 'true')
    expect(player.playVideo).not.toHaveBeenCalled()

    player.getCurrentTime.mockReturnValue(5)
    act(() => events.onStateChange?.({ data: 2 }))
    await user.click(screen.getByRole('button', { name: 'Jump to 0:20' }))
    expect(player.seekTo).toHaveBeenCalledWith(20, true)
    expect(player.playVideo).not.toHaveBeenCalled()

    player.getCurrentTime.mockReturnValue(20)
    act(() => events.onStateChange?.({ data: 2 }))
    const next = screen.getByRole('button', { name: 'Next sentence' })
    await user.click(next)
    expect(player.seekTo).toHaveBeenLastCalledWith(32, true)
    await user.click(next)
    expect(player.seekTo).toHaveBeenLastCalledWith(45, true)
    expect(player.playVideo).not.toHaveBeenCalled()

    const speed = screen.getByRole('button', { name: 'Playback speed 1×' })
    await user.click(speed)
    expect(screen.queryByRole('menuitemradio', { name: '0.75×' })).toBeNull()
    await user.click(screen.getByRole('menuitemradio', { name: '1.5×' }))
    expect(player.setPlaybackRate).toHaveBeenCalledWith(1.5)
    player.getPlaybackRate.mockReturnValue(1.5)
    act(() => events.onPlaybackRateChange?.({ data: 1.5 }))
    expect(speed).toHaveAccessibleName('Playback speed 1.5×')

    const requestFrame = vi.spyOn(window, 'requestAnimationFrame').mockReturnValue(42)
    const clock = vi.spyOn(performance, 'now').mockReturnValue(1_000)
    player.getCurrentTime.mockReturnValue(20)
    act(() => events.onStateChange?.({ data: 1 }))
    const fill = screen.getByText('Current cue.').closest('li')!.querySelector<HTMLElement>('[aria-hidden="true"]')!
    clock.mockReturnValue(1_120)
    requestFrame.mock.lastCall![0](1_120)
    expect(Number(fill.style.getPropertyValue('--caption-progress'))).toBeCloseTo(0.06)
    act(() => events.onStateChange?.({ data: 3 }))
    requestFrame.mock.lastCall![0](1_120)
    expect(fill.style.getPropertyValue('--caption-progress')).toBe('0')
    clock.mockRestore()

    act(() => events.onStateChange?.({ data: 1 }))
    const repeat = screen.getByRole('button', { name: 'Repeat current sentence' })
    await user.click(repeat)
    expect(repeat).toHaveAttribute('aria-pressed', 'true')
    player.seekTo.mockClear()
    player.getCurrentTime.mockReturnValue(23)
    requestFrame.mock.lastCall![0](1_200)
    requestFrame.mock.lastCall![0](1_220)
    expect(player.seekTo).toHaveBeenCalledExactlyOnceWith(20, true)
    player.getCurrentTime.mockReturnValue(20)
    requestFrame.mock.lastCall![0](1_240)
    player.getCurrentTime.mockReturnValue(23)
    requestFrame.mock.lastCall![0](1_260)
    expect(player.seekTo).toHaveBeenCalledTimes(2)
    await user.click(repeat)
    expect(repeat).toHaveAttribute('aria-pressed', 'false')
    requestFrame.mockRestore()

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

it('shifts imported caption timing in 0.5s steps, syncs playback, and persists the offset', async () => {
  const preferences: SessionSummary['preferences'] = {
    listening_media: { provider: 'local', kind: 'audio', name: 'Offset.mp3', media_type: 'audio/mpeg', attachment_id: 'file' },
  }
  vi.mocked(getSessionOrganization).mockResolvedValue({ preferences } as SessionSummary)
  const savedTracks = new Map<string, unknown>([[
    '/api/listening/sessions/offset-session/captions',
    {
      name: 'offset.srt',
      offset_seconds: 0,
      cues: [
        { start_seconds: 0.25, end_seconds: 2.0, text: 'Opening line.' },
        { start_seconds: 5.0, end_seconds: 8.0, text: 'Second line.' },
      ],
    },
  ]])
  vi.mocked(requestJson).mockImplementation(async path => savedTracks.get(String(path)) ?? null)
  vi.mocked(requestVoid).mockImplementation(async (path, options) => {
    if (options?.method === 'PUT') savedTracks.set(String(path), JSON.parse(String(options.body)))
  })

  const user = userEvent.setup()
  const { rerender } = render(<ListeningWorkspace key="first" sessionId="offset-session" />)
  const audio = await screen.findByLabelText<HTMLAudioElement>('Offset.mp3')
  await screen.findByText('Second line.')
  Object.defineProperties(audio, { duration: { value: 30 }, paused: { value: true, writable: true } })
  audio.currentTime = 5.5
  fireEvent.loadedMetadata(audio)

  const captionsRegion = screen.getByRole('region', { name: 'Captions' })
  const secondRow = within(captionsRegion).getByText('Second line.').closest('li')!
  expect(secondRow).toHaveAttribute('aria-current', 'true')

  const trigger = screen.getByRole('button', { name: 'Subtitle timing offset' })
  expect(trigger).toHaveAttribute('data-active', 'false')
  await user.click(trigger)
  expect(trigger).toHaveAttribute('aria-expanded', 'true')
  expect(screen.getByRole('dialog', { name: 'Subtitle timing offset' })).toBeInTheDocument()
  const slider = screen.getByRole<HTMLInputElement>('slider', { name: 'Subtitle timing offset' })
  expect(slider).toHaveValue('0')
  expect(slider).toHaveAttribute('aria-valuetext', '0.0s')
  expect(screen.getByRole('status')).toHaveTextContent('0.0s')
  expect(screen.getByRole('button', { name: 'Reset timing offset' })).toBeDisabled()

  // Dragging the slider updates the offset immediately, and +0.5s / -0.5s buttons fine-tune it.
  fireEvent.change(slider, { target: { value: '1.5' } })
  expect(screen.getByRole('status')).toHaveTextContent('+1.5s')
  await user.click(screen.getByRole('button', { name: 'Shift subtitles earlier by 0.5 seconds' }))
  expect(screen.getByRole('status')).toHaveTextContent('+1.0s')
  expect(slider).toHaveValue('1')
  expect(trigger).toHaveAttribute('data-active', 'true')
  expect(trigger).toHaveTextContent('+1.0s')
  expect(secondRow).not.toHaveAttribute('aria-current')

  // Clicking outside closes the popover; clicking the shifted timestamp seeks to 6.0s.
  fireEvent.pointerDown(document.body)
  expect(screen.queryByRole('dialog', { name: 'Subtitle timing offset' })).not.toBeInTheDocument()
  await user.click(screen.getByRole('button', { name: 'Jump to 0:06' }))
  expect(audio.currentTime).toBe(6)
  fireEvent.seeked(audio)
  expect(secondRow).toHaveAttribute('aria-current', 'true')

  // Debounced persistence saves the updated offset_seconds.
  await waitFor(() => expect(savedTracks.get('/api/listening/sessions/offset-session/captions')).toEqual({
    name: 'offset.srt',
    offset_seconds: 1,
    cues: [
      { start_seconds: 0.25, end_seconds: 2.0, text: 'Opening line.' },
      { start_seconds: 5.0, end_seconds: 8.0, text: 'Second line.' },
    ],
  }))

  // Reopening the session restores the persisted offset.
  rerender(<ListeningWorkspace key="reopened" sessionId="offset-session" />)
  const reopenedAudio = await screen.findByLabelText<HTMLAudioElement>('Offset.mp3')
  await screen.findByText('Second line.')
  Object.defineProperty(reopenedAudio, 'duration', { value: 30 })
  fireEvent.loadedMetadata(reopenedAudio)
  const reopenedTrigger = screen.getByRole('button', { name: 'Subtitle timing offset' })
  expect(reopenedTrigger).toHaveAttribute('data-active', 'true')
  expect(reopenedTrigger).toHaveTextContent('+1.0s')
  expect(screen.getByRole('button', { name: 'Jump to 0:06' })).toBeInTheDocument()

  // Shift earlier past zero: Opening line clamps to 0:00, and resetting restores original 0.25s.
  await user.click(reopenedTrigger)
  const reopenedSlider = screen.getByRole<HTMLInputElement>('slider', { name: 'Subtitle timing offset' })
  fireEvent.change(reopenedSlider, { target: { value: '-0.5' } })
  expect(screen.getByRole('status')).toHaveTextContent('-0.5s')
  await user.click(screen.getByRole('button', { name: 'Jump to 0:00' }))
  expect(reopenedAudio.currentTime).toBe(0)

  await user.click(reopenedTrigger)
  await user.click(screen.getByRole('button', { name: 'Reset timing offset' }))
  expect(screen.getByRole('status')).toHaveTextContent('0.0s')
  expect(reopenedTrigger).toHaveAttribute('data-active', 'false')

  // Escape closes the popover and returns focus to the trigger.
  await user.keyboard('{Escape}')
  expect(reopenedTrigger).toHaveFocus()
  expect(reopenedTrigger).toHaveAttribute('aria-expanded', 'false')
  expect(screen.queryByRole('dialog', { name: 'Subtitle timing offset' })).not.toBeInTheDocument()

  await user.click(screen.getByRole('button', { name: 'Jump to 0:00' }))
  expect(reopenedAudio.currentTime).toBe(0.25)
})

it('analyzes connected speech inline, caches per session, and hides controls in blind mode', async () => {
  const preferences: SessionSummary['preferences'] = {
    listening_media: { provider: 'audio-link', name: 'Speech.mp3', url: 'https://example.com/speech.mp3' },
  }
  vi.mocked(getSessionOrganization).mockResolvedValue({ preferences } as SessionSummary)

  const cachedAnalyses: Record<string, unknown> = {}
  const analyzePosts: Array<Record<string, unknown>> = []
  vi.mocked(requestJson).mockImplementation(async (url, options) => {
    if (url === '/api/listening/sessions/speech-session/captions') {
      return {
        name: 'speech.srt',
        offset_seconds: 0,
        cues: [
          { start_seconds: 0, end_seconds: 2, text: 'Wait a minute.' },
          { start_seconds: 2, end_seconds: 5, text: "I'm gonna get a cup of coffee.\n我要去买杯咖啡。" },
        ],
      }
    }
    if (url === '/api/listening/sessions/speech-session/speech-analyses' && !options?.method) {
      return { analyses: { ...cachedAnalyses } }
    }
    if (url === '/api/listening/sessions/speech-session/speech-analyses' && options?.method === 'POST') {
      const body = JSON.parse(String(options.body)) as Record<string, unknown>
      analyzePosts.push(body)
      const analysis = {
        sentence: "I'm gonna get a cup of coffee.",
        annotated_text: "I'm ˘gonna ˈge~t‿˘a ˈcup‿˘o(f) ˈcoffee.",
        items: [
          {
            kind: 'linking',
            target: 'get a',
            pronunciation: '/ˈɡedə/',
            explanation: 't links into a and flaps to a light d.',
          },
        ],
        note: '',
        accent: 'en-US',
        language: 'en',
        analyzed_at: '2026-12-10T00:00:00Z',
      }
      cachedAnalyses["I'm gonna get a cup of coffee."] = analysis
      return { key: "I'm gonna get a cup of coffee.", analysis, cached: false }
    }
    return null
  })

  const user = userEvent.setup()
  render(<ListeningWorkspace sessionId="speech-session" />)
  const captionsRegion = await screen.findByRole('region', { name: 'Captions' })
  await within(captionsRegion).findByText("I'm gonna get a cup of coffee.")

  const trigger = screen.getByRole('button', { name: 'AI pronunciation guide · 0:02' })
  await user.click(trigger)

  expect(await screen.findByText('t links into a and flaps to a light d.')).toBeVisible()
  expect(analyzePosts).toHaveLength(1)
  expect(analyzePosts[0]).toMatchObject({
    sentence: "I'm gonna get a cup of coffee.",
    previous_sentences: ['Wait a minute.'],
    next_sentences: [],
    force: false,
  })

  // Collapsing and reopening reuses the cached analysis without another POST, while keeping symbols on the original caption.
  const captionRow = screen.getByRole('button', { name: 'Hide pronunciation guide · 0:02' }).closest('li')!
  expect(captionRow).toHaveTextContent("I'm ˘gonna ˈge~t‿˘a ˈcup‿˘o(f) ˈcoffee.")
  await user.click(screen.getByRole('button', { name: 'Hide pronunciation guide · 0:02' }))
  expect(screen.queryByRole('region', { name: 'Pronunciation guide' })).not.toBeInTheDocument()
  expect(captionRow).toHaveTextContent("I'm ˘gonna ˈge~t‿˘a ˈcup‿˘o(f) ˈcoffee.")
  await user.click(screen.getByRole('button', { name: 'Show pronunciation guide · 0:02' }))
  expect(screen.getByRole('region', { name: 'Pronunciation guide' })).toBeVisible()
  expect(analyzePosts).toHaveLength(1)

  // Re-analyze triggers a forced POST request.
  await user.click(screen.getByRole('button', { name: 'Re-analyze' }))
  await waitFor(() => expect(analyzePosts).toHaveLength(2))
  expect(analyzePosts[1]?.force).toBe(true)

  // Hiding captions hides both inline analyze triggers and expanded analysis cards.
  await user.click(screen.getByRole('button', { name: 'Hide captions' }))
  expect(screen.queryByRole('region', { name: 'Pronunciation guide' })).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: /pronunciation guide/i })).not.toBeInTheDocument()
})

it('shows detected link source badges and supports drag-and-drop media import', async () => {
  const api = vi.mocked(requestJson)
  api.mockResolvedValueOnce({
    session_id: 'dropped-video', media: { provider: 'local', kind: 'video', name: 'lesson.mp4' },
  })
  const { container } = render(<ListeningPage />)
  const linkInput = screen.getByRole('textbox', { name: 'Listening material link' })

  fireEvent.change(linkInput, { target: { value: 'https://youtu.be/dQw4w9WgXcQ' } })
  expect(screen.getByText('YouTube')).toBeVisible()

  fireEvent.change(linkInput, { target: { value: 'https://www.bilibili.com/video/BV1ab411C7mD/' } })
  expect(screen.getByText('Bilibili')).toBeVisible()

  fireEvent.change(linkInput, { target: { value: 'https://example.com/podcast.mp3' } })
  expect(screen.getByText('Audio link')).toBeVisible()

  const dropzone = container.querySelector<HTMLElement>('[data-dragging]')!
  const invalidFile = new File(['hello'], 'notes.txt', { type: 'text/plain' })
  fireEvent.drop(dropzone, { dataTransfer: { files: [invalidFile] } })
  expect(screen.getByRole('alert')).toHaveTextContent('Choose a supported audio or video file')

  const droppedVideo = new File(['video'], 'lesson.mp4', { type: 'video/mp4' })
  fireEvent.dragEnter(dropzone, { dataTransfer: { files: [droppedVideo] } })
  expect(dropzone).toHaveAttribute('data-dragging', 'true')
  fireEvent.drop(dropzone, { dataTransfer: { files: [droppedVideo] } })
  expect(await screen.findByLabelText('lesson.mp4')).toBeInTheDocument()
  const body = api.mock.calls[0][1]?.body as FormData
  expect(body.get('file')).toBe(droppedVideo)
  expect(body.get('kind')).toBe('video')
})

it('renders the focused sentence prompter, respects blind mode, and controls audio volume', async () => {
  const preferences: SessionSummary['preferences'] = {
    listening_media: { provider: 'local', kind: 'audio', name: 'Podcast.mp3', media_type: 'audio/mpeg', attachment_id: 'file' },
  }
  vi.mocked(getSessionOrganization).mockResolvedValue({ preferences } as SessionSummary)
  vi.mocked(requestJson).mockImplementation(async path => {
    if (path === '/api/listening/sessions/audio-prompter/captions') {
      return {
        name: 'podcast.srt',
        offset_seconds: 0,
        cues: [
          { start_seconds: 1, end_seconds: 4, text: 'Hello everyone.\n大家好。' },
          { start_seconds: 5, end_seconds: 9, text: 'Welcome to the show.\n欢迎来到节目。' },
        ],
      }
    }
    return null
  })

  const user = userEvent.setup()
  render(<ListeningWorkspace sessionId="audio-prompter" />)
  const audio = await screen.findByLabelText<HTMLAudioElement>('Podcast.mp3')
  expect(audio).not.toHaveAttribute('controls')

  const playerRegion = screen.getByRole('region', { name: 'Audio player' })
  Object.defineProperties(audio, { duration: { value: 30 }, paused: { value: true, writable: true } })
  audio.currentTime = 6
  fireEvent.loadedMetadata(audio)

  expect(within(playerRegion).getByText('Podcast')).toBeVisible()
  expect(within(playerRegion).getByText('MP3')).toBeVisible()
  expect(within(playerRegion).getByText('2 / 2')).toBeVisible()
  expect(within(playerRegion).queryByText('Welcome to the show.')).not.toBeInTheDocument()

  // Clicking the compact cover button toggles playback.
  const play = vi.spyOn(audio, 'play').mockResolvedValue(undefined)
  await user.click(within(playerRegion).getByRole('button', { name: 'Play or pause audio' }))
  expect(play).toHaveBeenCalledOnce()

  // Volume popover adjusts volume and toggles mute.
  const volumeTrigger = screen.getByRole('button', { name: 'Volume 100%' })
  await user.click(volumeTrigger)
  const volumeSlider = screen.getByRole<HTMLInputElement>('slider', { name: 'Volume' })
  fireEvent.change(volumeSlider, { target: { value: '0.4' } })
  expect(audio.volume).toBeCloseTo(0.4)
  await user.click(screen.getByRole('button', { name: 'Mute' }))
  expect(audio.muted).toBe(true)
  expect(volumeTrigger).toHaveAccessibleName('Volume 0%')
})

it('restores a manual video track without fetching platform captions', async () => {
  const media = {
    provider: 'bilibili', video_id: 'BV1ab411C7mD', page: 1, start_seconds: 0,
    original_url: 'https://www.bilibili.com/video/BV1ab411C7mD/',
  }
  vi.mocked(getSessionOrganization).mockResolvedValue({ preferences: { listening_media: media } } as SessionSummary)
  vi.mocked(requestJson).mockResolvedValueOnce({
    name: 'lesson.vtt', cues: [{ start_seconds: 1, end_seconds: 2, text: 'Saved line' }],
  })
  render(<ListeningWorkspace sessionId="manual-video" />)
  expect(await screen.findByText('Saved line')).toBeVisible()
  expect(requestJson).not.toHaveBeenCalledWith('/api/listening/captions', expect.anything())
})

it('retries unavailable platform captions with the same session id', async () => {
  const media = {
    provider: 'bilibili', video_id: 'BV1ab411C7mD', page: 1, start_seconds: 0,
    original_url: 'https://www.bilibili.com/video/BV1ab411C7mD/',
  }
  vi.mocked(getSessionOrganization).mockResolvedValue({ preferences: { listening_media: media } } as SessionSummary)
  const api = vi.mocked(requestJson)
  api.mockResolvedValueOnce(null).mockRejectedValueOnce(new Error('502')).mockResolvedValueOnce(null).mockResolvedValueOnce({
    language: 'en', cues: [{ start_seconds: 2, text: 'Recovered line' }],
  })
  render(<ListeningWorkspace sessionId="retry-video" />)
  await userEvent.setup().click(await screen.findByRole('button', { name: 'Retry' }))
  expect(await screen.findByText('Recovered line')).toBeVisible()
  expect(api.mock.calls.filter(([path]) => path === '/api/listening/captions')
    .map(([, options]) => JSON.parse(String(options?.body)))).toEqual(
    Array(2).fill({ session_id: 'retry-video', url: media.original_url }),
  )
})

it('retries a failed audio subtitle restore without regenerating the track', async () => {
  const preferences: SessionSummary['preferences'] = {
    listening_media: { provider: 'local', kind: 'audio', name: 'Practice.mp3', media_type: 'audio/mpeg', attachment_id: 'file' },
  }
  vi.mocked(getSessionOrganization).mockResolvedValue({ preferences } as SessionSummary)
  const path = '/api/listening/sessions/restore-audio/captions'
  let attempts = 0
  vi.mocked(requestJson).mockImplementation(async url => {
    if (url !== path) return null
    if (++attempts === 1) throw new Error('Failed to load')
    return { name: 'audio.vtt', cues: [{ start_seconds: 1, end_seconds: 3, text: 'Audio line' }] }
  })
  render(<ListeningWorkspace sessionId="restore-audio" />)
  await userEvent.setup().click(await screen.findByRole('button', { name: 'Retry' }))
  expect(await screen.findByText('Audio line')).toBeVisible()
  expect(attempts).toBe(2)
  expect(requestVoid).not.toHaveBeenCalled()
})

it('does not fetch platform captions when restoring a video track fails, and recovers on retry', async () => {
  const media = {
    provider: 'bilibili', video_id: 'BV1ab411C7mD', page: 1, start_seconds: 0,
    original_url: 'https://www.bilibili.com/video/BV1ab411C7mD/',
  }
  vi.mocked(getSessionOrganization).mockResolvedValue({ preferences: { listening_media: media } } as SessionSummary)
  const trackPath = '/api/listening/sessions/restore-video/captions'
  let attempts = 0
  vi.mocked(requestJson).mockImplementation(async url => {
    if (url !== trackPath) throw new Error(`Unexpected request to ${url}`)
    if (++attempts === 1) throw new Error('Failed to load')
    return { name: 'lesson.vtt', cues: [{ start_seconds: 1, end_seconds: 2, text: 'Restored manual line' }] }
  })
  render(<ListeningWorkspace sessionId="restore-video" />)
  const retryButton = await screen.findByRole('button', { name: 'Retry' })
  expect(requestJson).not.toHaveBeenCalledWith('/api/listening/captions', expect.anything())
  expect(screen.getByRole('alert')).toBeVisible()
  await userEvent.setup().click(retryButton)
  expect(await screen.findByText('Restored manual line')).toBeVisible()
  expect(attempts).toBe(2)
  expect(requestJson).not.toHaveBeenCalledWith('/api/listening/captions', expect.anything())
})
