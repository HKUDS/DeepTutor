import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeAll, beforeEach, expect, it, vi } from 'vitest'
import LanguageLearningPage from '@/app/(workspace)/learning/language/page'
import ListeningPage from '@/app/(workspace)/learning/language/listening/page'
import { ListeningWorkspace } from '@/app/(workspace)/learning/language/listening/ListeningWorkspace'
import SpeakingPage from '@/app/(workspace)/learning/language/speaking/page'
import ReadingPage from '@/app/(workspace)/learning/language/reading/page'
import WritingPage from '@/app/(workspace)/learning/language/writing/page'
import { PageBar } from '@/components/sidebar/PageBar'
import { ensureLanguage, initI18n } from '@/i18n/init'
import { readingApi } from '@/lib/language-reading-api'
import { updateSessionTitle } from '@/lib/session-api'
import { loadYouTubeApi, type YouTubeNamespace } from '@/lib/youtube-iframe-api'

vi.mock('@/lib/language-reading-api', () => ({
  notifyReadingChanged: vi.fn(),
  readingApi: {
    documents: vi.fn(),
    upload: vi.fn(),
    remove: vi.fn(),
    library: vi.fn(),
    importUrl: vi.fn(),
    importText: vi.fn(),
    importLibrary: vi.fn(),
  },
}))

const navigation = vi.hoisted(() => ({ pathname: vi.fn(), push: vi.fn() }))
vi.mock('next/navigation', () => ({
  usePathname: navigation.pathname,
  useRouter: () => ({ push: navigation.push, replace: vi.fn() }),
}))
vi.mock('@/hooks/useAuthStatus', () => ({ useAuthStatus: () => ({ learningPolicy: null }) }))
vi.mock('@/hooks/useDevice', () => ({ useDevice: () => ({ isMobile: false }) }))
vi.mock('@/lib/youtube-iframe-api', () => ({ loadYouTubeApi: vi.fn() }))
vi.mock('@/features/capabilities/useCapabilityCatalog', () => ({
  useCapabilityFilter: () => null,
}))

const routes = [
  { slug: 'listening', label: '听力', Page: ListeningPage },
  { slug: 'speaking', label: '口语', Page: SpeakingPage },
  { slug: 'reading', label: '阅读', Page: ReadingPage },
  { slug: 'writing', label: '写作', Page: WritingPage },
]

beforeAll(async () => {
  const i18n = initI18n('zh')
  await ensureLanguage('zh')
  await i18n.changeLanguage('zh')
})

beforeEach(() => {
  navigation.pathname.mockReturnValue('/learning/language')
  navigation.push.mockClear()
})

it('links from language learning to all four modules and back to new learning', () => {
  render(<LanguageLearningPage />)
  expect(screen.getByRole('heading', { level: 1, name: '语言学习' })).toBeVisible()
  expect(screen.getByRole('link', { name: '新建学习' })).toHaveAttribute('href', '/learning/new')
  for (const { slug, label } of routes) {
    expect(screen.getByRole('link', { name: label })).toHaveAttribute(
      'href',
      `/learning/language/${slug}`
    )
  }
})

it('shows Language Learning as the active feature in the page bar', () => {
  render(<PageBar />)
  expect(screen.getAllByRole('button')).toHaveLength(1)
  fireEvent.click(screen.getByRole('button', { name: '语言学习' }))
  expect(screen.getByRole('menuitem', { name: '语言学习' })).toHaveAttribute('aria-current', 'page')
  expect(screen.getByRole('menuitem', { name: '全部学习' })).toHaveAttribute('href', '/learning')
})

it.each(routes)('shows the $slug module in the page bar', ({ slug, label }) => {
  navigation.pathname.mockReturnValue(`/learning/language/${slug}`)
  render(<PageBar />)
  expect(screen.getByRole('button', { name: '语言学习' })).toBeVisible()
  expect(screen.getByRole('button', { name: label })).toBeVisible()
})

it('shows Listening on a saved session and switches to a sibling module', async () => {
  navigation.pathname.mockReturnValue('/learning/language/listening/session-1')
  render(<PageBar />)
  fireEvent.click(screen.getByRole('button', { name: '听力' }))
  expect(await screen.findByRole('menuitem', { name: '听力' })).toHaveAttribute('aria-current', 'page')
  fireEvent.click(screen.getByRole('menuitem', { name: '口语' }))
  expect(navigation.push).toHaveBeenCalledWith('/learning/language/speaking')
})

it.each(routes.filter(route => route.slug !== 'reading'))('opens $slug as a standalone page with a return to the chooser', ({ slug, label, Page }) => {
  render(<Page />)
  expect(screen.getByRole('heading', { level: 1, name: label })).toBeVisible()
  expect(screen.getByRole('link', { name: '语言学习' })).toHaveAttribute('href', '/learning/language')
  if (slug === 'listening') {
    expect(screen.getByRole('region', { name: '导入听力材料' })).toBeVisible()
    expect(screen.getByLabelText('听力材料链接')).toBeVisible()
    expect(screen.getByRole('button', { name: '选择本地音频' })).toBeVisible()
    expect(screen.getByRole('button', { name: '选择本地视频' })).toBeVisible()
    expect(screen.queryByRole('region', { name: '视频播放器' })).toBeNull()
    expect(screen.queryByRole('region', { name: '字幕' })).toBeNull()
  } else {
    expect(screen.getByText('敬请期待')).toBeVisible()
  }
})

it('shows the local video playback error without reopening the import form', async () => {
  const saved = Response.json({
    session_id: 'local-video', media: { provider: 'local', kind: 'video', name: 'clip.mp4' },
  })
  vi.stubGlobal('fetch', vi.fn().mockResolvedValueOnce(saved).mockResolvedValueOnce(Response.json(null)))

  const { container, unmount } = render(<ListeningPage />)
  try {
    const input = container.querySelector('input[accept^="video/"]')!
    fireEvent.change(input, { target: { files: [new File([], 'clip.mp4', { type: 'video/mp4' })] } })
    const video = await screen.findByLabelText('clip.mp4')
    expect(video).toHaveAttribute('src', '/api/listening/sessions/local-video/media?dt_workspace=')
    const captions = within(screen.getByRole('region', { name: '字幕' }))
    expect(await captions.findByText('当前视频暂无字幕。')).toBeVisible()
    expect(captions.queryByRole('heading')).not.toBeInTheDocument()
    expect(captions.getByRole('button', { name: '导入字幕' })).toHaveAccessibleDescription('支持 .vtt 和 .srt 格式文件')
    expect(captions.getByText('支持 .vtt 和 .srt 格式文件')).toBeVisible()
    expect(screen.queryByLabelText('听力材料链接')).toBeNull()

    fireEvent.error(video)
    expect(screen.getByRole('alert')).toHaveTextContent('无法播放此视频')

    expect(screen.queryByLabelText('听力材料链接')).toBeNull()
    expect(screen.queryByRole('button', { name: '更换材料' })).toBeNull()
  } finally {
    unmount()
    vi.unstubAllGlobals()
  }
})

it('updates the listening title after a session rename without restarting playback', async () => {
  const session = {
    title: '原来的标题',
    preferences: { listening_media: { provider: 'local', kind: 'audio', name: 'practice.wav' } },
  }
  const renamed = { ...session, title: '本周听力复习' }
  let current = session
  const fetch = vi.fn(async (input: RequestInfo | URL, options?: RequestInit) => {
    const path = new URL(String(input), window.location.origin).pathname
    if (path === '/api/sessions/practice/organization') return Response.json({ session: current })
    if (path === '/api/listening/sessions/practice/captions') return Response.json(null)
    if (path === '/api/listening/sessions/practice/captions/transcribe') return Response.json({ active: false })
    if (path === '/api/sessions/practice' && options?.method === 'PATCH') {
      current = { ...current, title: JSON.parse(String(options.body)).title }
      return Response.json({ session: current })
    }
    throw new Error(`Unexpected request: ${options?.method ?? 'GET'} ${path}`)
  })
  vi.stubGlobal('fetch', fetch)
  const { unmount } = render(<ListeningWorkspace sessionId="practice" />)
  try {
    expect(await screen.findByRole('heading', { level: 1, name: session.title })).toBeVisible()
    const audio = screen.getByLabelText<HTMLAudioElement>('practice.wav')
    audio.currentTime = 12

    await act(async () => { await updateSessionTitle('practice', renamed.title) })

    expect(await screen.findByRole('heading', { level: 1, name: renamed.title })).toBeVisible()
    expect(screen.getByLabelText('practice.wav')).toBe(audio)
    expect(audio.currentTime).toBe(12)
  } finally {
    unmount()
    vi.unstubAllGlobals()
  }
})

it('shows the Bilibili player and lets imported captions override the platform track', async () => {
  const link = 'https://www.bilibili.com/video/BV1B7411m7LV/?p=2&t=18.5'
  let completeImport!: (response: Response) => void
  let completeCaptions!: (response: Response) => void
  const importRequest = new Promise<Response>(resolve => { completeImport = resolve })
  const captionRequest = new Promise<Response>(resolve => { completeCaptions = resolve })
  const media = {
    provider: 'bilibili', video_id: 'BV1B7411m7LV', page: 2, start_seconds: 18.5, original_url: link,
  }
  const fetch = vi.fn(async (input: RequestInfo | URL, options?: RequestInit) => {
    const path = new URL(String(input), window.location.origin).pathname
    if (path === '/api/listening/resolve') return importRequest
    if (path === '/api/listening/sessions') return Response.json({ session_id: 'bilibili', media })
    if (path === '/api/listening/captions') return (await captionRequest).clone()
    if (path === '/api/listening/sessions/bilibili/captions') {
      return options?.method === 'PUT' || options?.method === 'DELETE'
        ? new Response(null, { status: 204 })
        : Response.json(null)
    }
    if (path === '/api/listening/sessions/bilibili/speech-analyses') return Response.json({ analyses: {} })
    if (path === '/api/listening/sessions/bilibili/translations') return Response.json({ translations: {}, active: false })
    throw new Error(`Unexpected request: ${options?.method ?? 'GET'} ${path}`)
  })
  vi.stubGlobal('fetch', fetch)
  const { container, unmount } = render(<ListeningPage />)
  try {
    fireEvent.change(screen.getByLabelText('听力材料链接'), { target: { value: link } })
    fireEvent.click(screen.getByRole('button', { name: '导入链接' }))

    expect(screen.getByRole('button', { name: '正在导入…' })).toBeDisabled()
    expect(screen.queryByRole('region', { name: '视频播放器' })).toBeNull()
    expect(screen.queryByRole('region', { name: '字幕' })).toBeNull()
    completeImport(Response.json(media))

    const iframe = await screen.findByTitle('视频播放器')
    expect(screen.queryByRole('region', { name: '导入听力材料' })).toBeNull()
    const embed = new URL(iframe.getAttribute('src')!)
    expect(embed.origin + embed.pathname).toBe('https://player.bilibili.com/player.html')
    expect(embed.searchParams.get('p')).toBe('2')
    expect(embed.searchParams.get('t')).toBe('18.5')
    expect(screen.getByRole('status')).toHaveTextContent('正在加载字幕')

    const subtitleInput = container.querySelector('input[accept=".vtt,.srt"]')!
    const captionFilename = 'language-learning-lesson-with-a-long-generated-filename.srt'
    await waitFor(() => expect(screen.getByRole('button', { name: '导入字幕' })).toBeEnabled())
    fireEvent.change(subtitleInput, {
      target: { files: [new File(['1\n00:00:19,000 --> 00:00:21,000\nImported caption.'], captionFilename)] },
    })
    expect(await screen.findByText('Imported caption.')).toBeVisible()
    expect(screen.queryByText(captionFilename)).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '导入字幕' })).not.toBeInTheDocument()
    expect(screen.queryByText('支持 .vtt 和 .srt 格式文件')).not.toBeInTheDocument()

    await act(async () => completeCaptions(Response.json({
      language: 'en', cues: [{ start_seconds: 18.5, text: 'This is the second part.' }],
    })))
    expect(screen.queryByText('This is the second part.')).toBeNull()

    const options = screen.getByRole('button', { name: '字幕选项' })
    fireEvent.click(options)
    const menu = screen.getByRole('menu', { name: '字幕选项' })
    expect(menu).toHaveAccessibleDescription(captionFilename)
    expect(within(menu).getByTitle(captionFilename)).toBeVisible()
    expect(within(menu).getByText('.srt')).toHaveClass('shrink-0')
    const replace = screen.getByRole('menuitem', { name: '更换字幕' })
    expect(replace).toHaveFocus()
    expect(replace).toHaveAccessibleDescription('支持 .vtt 和 .srt 格式文件')
    const openFilePicker = vi.spyOn(subtitleInput as HTMLInputElement, 'click')
    fireEvent.click(replace)
    expect(openFilePicker).toHaveBeenCalledOnce()
    expect(options).toHaveFocus()
    fireEvent.change(subtitleInput, {
      target: { files: [new File(['broken file'], 'broken.vtt')] },
    })
    expect(await screen.findByRole('alert')).toHaveTextContent('请选择有效的 VTT 或 SRT 字幕文件')
    expect(screen.getByText('Imported caption.')).toBeVisible()

    fireEvent.click(options)
    fireEvent.click(screen.getByRole('menuitem', { name: '更换字幕' }))
    fireEvent.change(subtitleInput, {
      target: { files: [new File(['WEBVTT\n\n00:52.000 --> 00:54.000\nReplacement caption.\n替换后的字幕。'], 'replacement.vtt')] },
    })
    expect(await screen.findByText('Replacement caption.')).not.toHaveClass('italic')
    expect(screen.getByText('替换后的字幕。')).toHaveClass('mt-2', 'text-base', 'italic', 'text-muted-foreground')
    expect(screen.getByText('0:52')).toHaveClass('bg-muted', 'font-mono', 'text-sm')
    expect(screen.queryByText('replacement.vtt')).not.toBeInTheDocument()
    expect(screen.queryByText('Imported caption.')).not.toBeInTheDocument()

    fireEvent.click(options)
    expect(within(screen.getByRole('menu', { name: '字幕选项' })).getByTitle('replacement.vtt')).toBeVisible()
    fireEvent.click(screen.getByRole('menuitem', { name: '移除字幕' }))
    expect(await screen.findByText('This is the second part.')).toBeVisible()
    expect(screen.queryByText('Replacement caption.')).toBeNull()
    expect(screen.getByRole('button', { name: '导入字幕' })).toHaveFocus()
    await waitFor(() => expect(screen.queryByRole('status')).toBeNull())
  } finally {
    unmount()
    vi.unstubAllGlobals()
  }
})

it('passes the start time to the official YouTube API and surfaces player errors', async () => {
  const source = {
    provider: 'youtube', video_id: 'TcHeUQ0XNf4', page: 1, start_seconds: 72,
    original_url: 'https://www.youtube.com/watch?v=TcHeUQ0XNf4&t=72',
  }
  const createPlayer = vi.fn<YouTubeNamespace['Player']>().mockImplementation(function () {
    return {
      getCurrentTime: () => 0,
      getDuration: () => 0,
      seekTo: vi.fn(),
      playVideo: vi.fn(),
      pauseVideo: vi.fn(),
      destroy: vi.fn(),
    }
  })
  vi.mocked(loadYouTubeApi).mockResolvedValue({ Player: createPlayer })
  vi.stubGlobal('fetch', vi.fn()
    .mockResolvedValueOnce(Response.json(source))
    .mockResolvedValueOnce(Response.json({ session_id: 'youtube', media: source }))
    .mockResolvedValueOnce(Response.json(null))
    .mockResolvedValueOnce(Response.json({ language: '', cues: [] })))
  const { unmount } = render(<ListeningPage />)
  try {
    fireEvent.change(screen.getByLabelText('听力材料链接'), {
      target: { value: 'https://youtu.be/TcHeUQ0XNf4?t=1m12s' },
    })
    fireEvent.click(screen.getByRole('button', { name: '导入链接' }))

    await waitFor(() => expect(createPlayer).toHaveBeenCalledWith(expect.any(HTMLElement), expect.objectContaining({
      videoId: source.video_id,
      playerVars: expect.objectContaining({ start: 72 }),
    })))
    const [, options] = createPlayer.mock.calls[0]
    act(() => options.events.onError({ data: 101 }))
    expect(screen.getByRole('alert')).toHaveTextContent('站内播放器无法播放此视频')
    fireEvent.click(screen.getByRole('button', { name: '更多操作' }))
    expect(screen.getByRole('menuitem', { name: '在原站打开' })).toHaveAttribute('href', source.original_url)
  } finally {
    unmount()
    vi.unstubAllGlobals()
  }
})

it('opens the English reading library, uploads a material and removes it after confirmation', async () => {
  const first = {
    article_id: 'one',
    document_id: 'example',
    article_index: 0,
    title: 'Window seats',
    word_count: 337,
    created_at: 1,
  }
  const example = {
    document_id: 'example',
    title: 'Everyday places',
    filename: 'places.txt',
    source_type: 'example' as const,
    mastered_count: 0,
    created_at: 1,
    updated_at: 1,
    goal_prompt: '',
    articles: [first, { ...first, article_id: 'two', article_index: 1, title: 'Harbour steps' }],
  }
  vi.mocked(readingApi.documents).mockResolvedValue([example])
  vi.mocked(readingApi.upload).mockResolvedValue({
    ...example,
    document_id: 'mine',
    title: 'My book',
    source_type: 'upload',
    articles: [{ ...first, article_id: 'mine-1', document_id: 'mine' }],
  })
  vi.mocked(readingApi.remove).mockResolvedValue(undefined)
  render(<ReadingPage />)
  expect(screen.getByRole('heading', { name: '英语阅读' })).toBeVisible()
  expect(screen.queryByText('敬请期待')).toBeNull()
  expect(screen.getByRole('link', { name: '语言学习' })).toHaveAttribute(
    'href',
    '/learning/language'
  )
  expect(await screen.findByRole('link', { name: 'Everyday places' })).toHaveAttribute(
    'href',
    '/learning/language/reading/example/one'
  )
  fireEvent.click(screen.getByText('2 篇文章'))
  expect(screen.getByRole('link', { name: 'Harbour steps' })).toHaveAttribute(
    'href',
    '/learning/language/reading/example/two'
  )
  expect(screen.queryByRole('button', { name: /删除/ })).toBeNull()
  const panel = within(screen.getByRole('region', { name: '添加阅读材料' }))
  expect(panel.getAllByRole('tab').map(el => el.textContent)).toEqual([
    '上传文件',
    '网页链接',
    '粘贴文本',
    '从已有资料库导入',
  ])
  expect(screen.queryByRole('dialog')).toBeNull()
  const file = new File(['An English book'], 'book.txt', { type: 'text/plain' })
  fireEvent.change(panel.getByLabelText('选择文件或拖放到此处'), { target: { files: [file] } })
  fireEvent.change(panel.getByRole('textbox'), { target: { value: 'Find supporting evidence' } })
  fireEvent.click(panel.getByRole('button', { name: '添加材料' }))
  expect(await screen.findByRole('link', { name: 'My book' })).toHaveAttribute(
    'href',
    '/learning/language/reading/mine/mine-1'
  )
  expect(readingApi.upload).toHaveBeenCalledWith(file, 'Find supporting evidence')
  fireEvent.click(screen.getByRole('button', { name: '删除《My book》' }))
  fireEvent.click(within(screen.getByRole('alertdialog')).getByRole('button', { name: '删除' }))
  await waitFor(() => expect(screen.queryByRole('link', { name: 'My book' })).toBeNull())
  expect(readingApi.remove).toHaveBeenCalledWith('mine')
})

it('submits URLs, pasted passages and existing library items from the same panel', async () => {
  const doc = {
    document_id: 'book',
    title: 'Import result',
    filename: '',
    source_type: 'url' as const,
    mastered_count: 0,
    goal_prompt: '',
    articles: [],
    created_at: 1,
    updated_at: 1,
  }
  vi.mocked(readingApi.documents).mockResolvedValue([])
  vi.mocked(readingApi.library).mockResolvedValue([
    { material_id: 'source', title: 'Source material', filename: 'source.txt' },
  ])
  vi.mocked(readingApi.importUrl)
    .mockRejectedValueOnce(new Error('Refusing to fetch private/loopback host: example.org.'))
    .mockRejectedValueOnce(new Error('Redirect to private/loopback host blocked: example.org.'))
    .mockResolvedValue(doc)
  vi.mocked(readingApi.importText).mockResolvedValue({
    ...doc,
    document_id: 'text',
    title: 'Pasted result',
    source_type: 'text',
  })
  vi.mocked(readingApi.importLibrary).mockResolvedValue({
    ...doc,
    document_id: 'copied',
    title: 'Library result',
    source_type: 'library',
  })
  render(<ReadingPage />)
  const panel = within(screen.getByRole('region', { name: '添加阅读材料' }))
  const add = panel.getByRole('button', { name: '添加材料' })
  fireEvent.change(panel.getByLabelText('阅读目标（选填）'), {
    target: { value: 'Follow details' },
  })
  fireEvent.keyDown(panel.getByRole('tab', { name: '上传文件' }), { key: 'ArrowRight' })
  expect(panel.getByRole('tab', { name: '网页链接' })).toHaveAttribute('aria-selected', 'true')
  fireEvent.change(panel.getByRole('textbox', { name: '文章链接' }), {
    target: { value: 'https://example.org/story' },
  })
  await waitFor(() => expect(add).toBeEnabled())
  fireEvent.click(add)
  expect(await panel.findByRole('alert')).toHaveTextContent('网址需要解析到公网 IP 地址')
  expect(panel.getByLabelText('阅读目标（选填）')).toHaveValue('Follow details')
  fireEvent.click(add)
  await waitFor(() => expect(readingApi.importUrl).toHaveBeenCalledTimes(2))
  expect(await panel.findByRole('alert')).toHaveTextContent('网址需要解析到公网 IP 地址')
  fireEvent.click(add)
  expect(await screen.findByRole('heading', { name: 'Import result' })).toBeVisible()
  expect(readingApi.importUrl).toHaveBeenCalledWith('https://example.org/story', 'Follow details')
  fireEvent.click(panel.getByRole('tab', { name: '粘贴文本' }))
  fireEvent.change(panel.getByRole('textbox', { name: '标题' }), { target: { value: 'A title' } })
  fireEvent.change(panel.getByRole('textbox', { name: '英文原文' }), {
    target: { value: 'An English passage.' },
  })
  fireEvent.click(add)
  expect(await screen.findByRole('heading', { name: 'Pasted result' })).toBeVisible()
  expect(readingApi.importText).toHaveBeenCalledWith('A title', 'An English passage.', '')
  fireEvent.click(panel.getByRole('tab', { name: '从已有资料库导入' }))
  fireEvent.change(await panel.findByRole('combobox'), { target: { value: 'source' } })
  fireEvent.click(add)
  expect(await screen.findByRole('heading', { name: 'Library result' })).toBeVisible()
  expect(readingApi.importLibrary).toHaveBeenCalledWith('source', '')
  expect(screen.getByRole('heading', { name: 'Import result' })).toBeVisible()
})

it('explains an empty existing library and keeps the other imports available', async () => {
  vi.mocked(readingApi.documents).mockResolvedValue([])
  vi.mocked(readingApi.library).mockResolvedValue([])
  render(<ReadingPage />)
  const panel = within(screen.getByRole('region', { name: '添加阅读材料' }))
  fireEvent.click(panel.getByRole('tab', { name: '从已有资料库导入' }))
  expect(await panel.findByText('此工作区的资料库中暂无可导入的文本材料。')).toBeVisible()
  expect(panel.getByRole('button', { name: '添加材料' })).toBeDisabled()
  fireEvent.click(panel.getByRole('tab', { name: '上传文件' }))
  const input = panel.getByLabelText('选择文件或拖放到此处')
  fireEvent.drop(input.closest('label')!, {
    dataTransfer: { files: [new File(['hi'], 'drop.txt')] },
  })
  expect(panel.getByText('drop.txt')).toBeVisible()
})
