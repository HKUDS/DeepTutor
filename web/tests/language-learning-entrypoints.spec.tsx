import { createRef, useState } from 'react'
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeAll, beforeEach, expect, it, vi } from 'vitest'
import LanguageLearningPage from '@/app/(shell)/(workspace)/learning/language/page'
import ListeningPage from '@/app/(shell)/(workspace)/learning/language/listening/page'
import { ListeningWorkspace } from '@/app/(shell)/(workspace)/learning/language/listening/ListeningWorkspace'
import SpeakingPage from '@/app/(shell)/(workspace)/learning/language/speaking/page'
import ReadingPage from '@/app/(shell)/(workspace)/learning/language/reading/page'
import WritingPage from '@/app/(shell)/(workspace)/learning/language/writing/page'
import { WritingHistory } from '@/app/(shell)/(workspace)/learning/language/writing/WritingHistory'
import { WritingCoach } from '@/app/(shell)/(workspace)/learning/language/writing/WritingCoach'
import { WritingReferences } from '@/app/(shell)/(workspace)/learning/language/writing/WritingReferences'
import { DraftEditor } from '@/app/(shell)/(workspace)/learning/language/writing/DraftEditor'
import type { RequestGuidance } from '@/app/(shell)/(workspace)/learning/language/writing/api'
import { PageBar } from '@/components/sidebar/PageBar'
import { ensureLanguage, initI18n } from '@/i18n/init'
import { readingApi } from '@/lib/language-reading-api'
import { updateSessionTitle } from '@/lib/session-api'
import { rememberWorkspaceId } from '@/lib/workspace-scope'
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

const navigation = vi.hoisted(() => ({ pathname: vi.fn(), push: vi.fn(), back: vi.fn() }))
vi.mock('next/navigation', () => ({
  usePathname: navigation.pathname,
  useRouter: () => ({ push: navigation.push, back: navigation.back, replace: vi.fn() }),
  useSearchParams: () => new URLSearchParams(window.location.search),
}))
vi.mock('@/hooks/useAuthStatus', () => ({ useAuthStatus: () => ({ learningPolicy: null }) }))
const inventory = vi.hoisted(() => ({ modules: null as null | { navigation: string[], installed: boolean, enabled: boolean }[] }))
vi.mock('@/hooks/useModules', async original => ({
  ...(await original<typeof import('@/hooks/useModules')>()),
  useModules: () => inventory,
}))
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
  HTMLDialogElement.prototype.showModal ??= function () { this.setAttribute('open', '') }
  HTMLDialogElement.prototype.close ??= function () { this.removeAttribute('open') }
  HTMLElement.prototype.scrollIntoView ??= function () {}
})

beforeEach(() => {
  inventory.modules = null
  navigation.pathname.mockReturnValue('/learning/language')
  navigation.push.mockClear()
  navigation.back.mockClear()
  window.history.replaceState(null, '', '/learning/language')
  rememberWorkspaceId('')
  vi.spyOn(window, 'matchMedia').mockImplementation(query => ({
    matches: query === '(min-width: 1024px)', media: query, onchange: null,
    addListener: vi.fn(), removeListener: vi.fn(), addEventListener: vi.fn(),
    removeEventListener: vi.fn(), dispatchEvent: vi.fn(() => false),
  }))
})

it('links from language learning to all four modules without a new learning button', () => {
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

it('keeps listening and reading available when writing is disabled', async () => {
  inventory.modules = [{ navigation: ['/learning/language/writing'], installed: true, enabled: false }]
  const view = render(<LanguageLearningPage />)
  expect(screen.getByRole('link', { name: '听力' })).toBeVisible()
  expect(screen.getByRole('link', { name: '阅读' })).toBeVisible()
  expect(screen.queryByRole('link', { name: '写作' })).toBeNull()
  view.unmount()
  navigation.pathname.mockReturnValue('/learning/language/listening')
  render(<PageBar />)
  fireEvent.click(screen.getByRole('button', { name: '听力' }))
  expect(await screen.findByRole('menuitem', { name: '阅读' })).toBeVisible()
  expect(screen.queryByRole('menuitem', { name: '写作' })).toBeNull()
})

it('shows Language Learning as the active feature in the page bar', () => {
  render(<PageBar />)
  fireEvent.click(screen.getByRole('button', { name: '语言学习' }))
  expect(screen.getByRole('menuitem', { name: '语言学习' })).toHaveAttribute('aria-current', 'page')
  expect(screen.getByRole('menuitem', { name: '概览' })).toHaveAttribute('href', '/learning')
})

it('opens writing mode as an overlay on the language-learning page', () => {
  render(<LanguageLearningPage />)
  fireEvent.click(screen.getByRole('link', { name: '写作' }))
  const dialog = screen.getByRole('dialog', { name: '选择写作方式' })
  expect(screen.getByRole('heading', { level: 1, name: '语言学习' })).toBeVisible()
  fireEvent.click(within(dialog).getByRole('button', { name: /命题写作/ }))
  expect(within(dialog).getByRole('heading', { name: '创建写作题目' })).toBeVisible()
  expect(navigation.push).not.toHaveBeenCalled()
})

it('creates a prompted draft in the active workspace without a CEFR level', async () => {
  window.history.replaceState(null, '', '/learning/language?dt_workspace=writing-workspace')
  const fetchMock = vi.spyOn(globalThis, 'fetch').mockResolvedValue(Response.json({ id: 'new-prompt' }))
  try {
    render(<LanguageLearningPage />)
    fireEvent.click(screen.getByRole('link', { name: '写作' }))
    fireEvent.click(screen.getByRole('button', { name: /命题写作/ }))
    const form = within(screen.getByRole('dialog', { name: '创建写作题目' }))
    fireEvent.change(form.getByLabelText('标题'), { target: { value: 'Invitation' } })
    fireEvent.change(form.getByLabelText('目标语言'), { target: { value: 'English' } })
    fireEvent.change(form.getByLabelText('题目要求'), { target: { value: 'First line\n \nSecond line' } })
    fireEvent.click(form.getByRole('button', { name: /CEFR/ }))
    expect(form.getByRole('menu', { name: /CEFR/ })).toHaveClass('fixed')
    fireEvent.click(form.getByRole('menuitem', { name: '不设等级' }))
    fireEvent.click(form.getByRole('button', { name: '开始写作' }))

    await waitFor(() => expect(navigation.push).toHaveBeenCalledWith(
      '/learning/language/writing?task=new-prompt&dt_workspace=writing-workspace',
    ))
    const [url, request] = fetchMock.mock.calls[0]
    expect(new URL(String(url), window.location.origin).searchParams.get('dt_workspace')).toBe('writing-workspace')
    expect(JSON.parse(String(request?.body))).toMatchObject({
      instructions: 'First line\nSecond line',
      level: null,
    })
  } finally {
    fetchMock.mockRestore()
  }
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

it.each(routes.filter(route => route.slug !== 'reading'))('opens $slug as a standalone page with a return to the chooser', async ({ slug, label, Page }) => {
  const fetchMock = vi.spyOn(globalThis, 'fetch').mockImplementation(async () => Response.json([]))
  try {
    render(<Page />)
    if (slug === 'writing') {
      expect(await screen.findByRole('dialog', { name: '选择写作方式' })).toBeVisible()
      expect(screen.getByRole('button', { name: /自由写作/ })).toBeVisible()
      expect(screen.getByRole('button', { name: /命题写作/ })).toBeVisible()
    } else {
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
    }
  } finally {
    fetchMock.mockRestore()
  }
})

it('returns to the previous page when the initial writing mode dialog is closed', async () => {
  const fetchMock = vi.spyOn(globalThis, 'fetch').mockImplementation(async () => Response.json([]))
  try {
    render(<WritingPage />)
    const dialog = await screen.findByRole('dialog', { name: '选择写作方式' })
    fireEvent.click(within(dialog).getByRole('button', { name: '关闭' }))
    expect(navigation.push).toHaveBeenCalledWith('/learning/language')
  } finally {
    fetchMock.mockRestore()
  }
})

it('removes empty lines from a writing prompt before creating the task', async () => {
  const created = { id: 'prompt-task', title: 'Topic', instructions: '第一行\n第二行', target_language: 'English', task_type: 'custom' }
  const fetchMock = vi.spyOn(globalThis, 'fetch').mockImplementation(async (url, options) => {
    const path = new URL(String(url), 'http://localhost').pathname
    if (path.endsWith('/tasks') && options?.method === 'POST') {
      expect(JSON.parse(String(options.body))).toMatchObject({ instructions: created.instructions })
      return Response.json(created)
    }
    if (path.endsWith('/prompt-task/attempts')) return Response.json({ id: 'prompt-attempt', task_id: created.id, draft_text: '', draft_version: 0 })
    return Response.json([])
  })
  try {
    render(<WritingPage />)
    fireEvent.click(await screen.findByRole('button', { name: /命题写作/ }))
    const form = within(await screen.findByRole('dialog', { name: '创建写作题目' }))
    fireEvent.change(form.getByLabelText('标题'), { target: { value: created.title } })
    fireEvent.change(form.getByLabelText('目标语言'), { target: { value: created.target_language } })
    fireEvent.change(form.getByLabelText('题目要求'), { target: { value: '  第一行  \n\n\n 第二行 \n   ' } })
    fireEvent.click(form.getByRole('button', { name: '开始写作' }))
    expect(await screen.findByRole('heading', { name: created.title })).toBeVisible()
  } finally {
    fetchMock.mockRestore()
  }
})

it('opens and focuses the writing sheet after creating a topic', async () => {
  const task = {
    id: 'exercise', title: '回复邀请函', instructions: '写一封回信。', target_language: '日语', level: 'B1',
  }
  const material = { id: 'invitation', title: '邀请函原文', text: '周六晚上有空吗？' }
  const secondMaterial = { id: 'example', title: '回信范文', text: '谢谢你的邀请。' }
  let activeMaterial: typeof material | null = null
  const submittedAt = '2026-12-07T17:24:00Z'
  const fetchMock = vi.spyOn(globalThis, 'fetch').mockImplementation(async (url, options) => {
    const requestUrl = new URL(String(url), 'http://localhost')
    const path = requestUrl.pathname
    if (path.endsWith('/materials')) return Response.json([material, secondMaterial])
    if (path.endsWith('/tasks') && options?.method === 'POST') {
      const input = JSON.parse(String(options.body))
      expect(input).toMatchObject({ level: 'B1' })
      expect(input).not.toHaveProperty('material_id')
      return Response.json({ ...task, material_id: null, material_snapshot: null })
    }
    if (path.endsWith('/tasks/exercise/material') && options?.method === 'PUT') {
      const { material_id } = JSON.parse(String(options.body))
      activeMaterial = [material, secondMaterial].find(item => item.id === material_id) ?? null
      return Response.json({ ...task, material_id, material_snapshot: activeMaterial })
    }
    if (path.endsWith('/tasks/exercise') && options?.method === 'PATCH') {
      return Response.json({ ...task, ...JSON.parse(String(options.body)), material_id: activeMaterial?.id ?? null, material_snapshot: activeMaterial })
    }
    if (path.endsWith('/exercise/attempts')) {
      return Response.json({ id: 'attempt', task_id: task.id, draft_text: '', draft_version: 0 })
    }
    if (path.endsWith('/attempt/submissions')) {
      return Response.json([
        { id: 'version-one', attempt_id: 'attempt', draft_version: 2, revision_no: 2, text: 'I recieved it.', submitted_at: submittedAt },
        { id: 'version-zero', attempt_id: 'attempt', draft_version: 1, revision_no: 1, text: 'I read it.', submitted_at: submittedAt },
      ])
    }
    if (path.endsWith('/version-one/feedback')) {
      const refreshed = requestUrl.searchParams.get('refresh') === 'true'
      return Response.json({
        annotations: [{
          kind: 'spelling', quote: 'recieved', replacement: 'received',
          explanation: refreshed ? '重新校对后的解释。' : '这个单词的正确拼写是 received。', start: 2, end: 10,
        }],
        created_at: submittedAt,
      })
    }
    return Response.json([])
  })
  try {
    render(<WritingPage />)
    fireEvent.click(await screen.findByRole('button', { name: /命题写作/ }))
    const form = within(await screen.findByRole('dialog', { name: '创建写作题目' }))
    fireEvent.change(form.getByLabelText('标题'), { target: { value: task.title } })
    fireEvent.change(form.getByLabelText('目标语言'), { target: { value: task.target_language } })
    fireEvent.change(form.getByLabelText('题目要求'), { target: { value: task.instructions } })
    fireEvent.click(form.getByRole('button', { name: /CEFR/ }))
    expect(form.getByRole('menu', { name: /CEFR/ })).toHaveClass('fixed')
    expect(form.getByRole('menu', { name: /CEFR/ })).not.toHaveClass('bottom-full')
    fireEvent.click(form.getByRole('menuitem', { name: /^B1/ }))
    expect(form.queryByRole('button', { name: '参考材料' })).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: '开始写作' }))

    expect(await screen.findByRole('heading', { name: task.title })).toBeVisible()
    const editor = screen.getByRole('textbox', { name: '草稿' })
    await waitFor(() => expect(editor).toHaveFocus())
    fireEvent.click(screen.getByRole('tab', { name: '可用资料' }))
    fireEvent.click(screen.getByRole('button', { name: '选择资料' }))
    fireEvent.click(screen.getByRole('menuitem', { name: material.title }))
    expect(await screen.findByText(material.text)).toBeVisible()
    expect(activeMaterial).toEqual(material)
    fireEvent.click(screen.getByRole('button', { name: '选择资料' }))
    fireEvent.click(screen.getByRole('menuitem', { name: secondMaterial.title }))
    expect(await screen.findByText(secondMaterial.text)).toBeVisible()
    expect(activeMaterial).toEqual(secondMaterial)
    fireEvent.click(screen.getByRole('button', { name: '选择资料' }))
    fireEvent.click(screen.getByRole('menuitem', { name: '无' }))
    await waitFor(() => expect(screen.getByRole('button', { name: '选择资料' })).toHaveTextContent('无'))
    expect(activeMaterial).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: '添加资料' }))
    expect(screen.getByRole('textbox', { name: '粘贴资料' })).toBeVisible()
    expect(screen.queryByRole('textbox', { name: /材料语言/ })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '导入 Word' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '笔记本草稿' })).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: '取消' }))
    fireEvent.click(screen.getByRole('button', { name: /^版本历史$/ }))
    expect(editor).not.toBeVisible()
    const history = within(screen.getByRole('region', { name: '版本历史' }))
    expect(screen.queryByRole('tab', { name: '校对记录' })).not.toBeInTheDocument()
    expect(history.getByText('I recieved it.')).toBeVisible()
    expect(screen.queryByRole('button', { name: '重命名' })).not.toBeInTheDocument()
    fireEvent.click(history.getByRole('button', { name: '校对这一版' }))
    fireEvent.mouseEnter(await screen.findByRole('button', { name: '拼写: recieved' }))
    expect(history.queryByText('点击带下划线的文字，查看原因和改法。')).not.toBeInTheDocument()
    expect(screen.getByRole('dialog', { name: '校对建议' })).toBeVisible()
    expect(screen.getByText('这个单词的正确拼写是 received。')).toBeVisible()
    expect(screen.getByText('received', { selector: 'ins' })).toBeVisible()
    fireEvent.click(history.getByRole('button', { name: '重新校对这一版' }))
    await history.findByRole('button', { name: '重新校对这一版' })
    fireEvent.click(screen.getByRole('button', { name: '拼写: recieved' }))
    expect(screen.getByText('重新校对后的解释。')).toBeVisible()
    fireEvent.click(history.getByRole('button', { name: '版本历史' }))
    fireEvent.click(history.getByRole('menuitem', { name: /^版本 1/ }))
    expect(history.getByText('I read it.')).toBeVisible()
    fireEvent.click(history.getByRole('button', { name: '版本历史' }))
    fireEvent.click(history.getByRole('menuitem', { name: /^版本 2/ }))
    fireEvent.mouseEnter(history.getByRole('button', { name: '拼写: recieved' }))
    expect(screen.getByText('重新校对后的解释。')).toBeVisible()
    fireEvent.click(within(screen.getByRole('group', { name: '作文视图' })).getByRole('button', { name: '草稿' }))
    expect(editor).toBeVisible()
    fireEvent.click(screen.getByRole('button', { name: '重命名' }))
    const titleInput = screen.getByRole('textbox', { name: '草稿标题' })
    expect(titleInput).toHaveValue(task.title)
    expect(titleInput).toHaveClass('bg-transparent', 'font-serif')
    expect(screen.getByRole('heading', { name: task.title })).toHaveClass('sr-only')
    fireEvent.change(titleInput, { target: { value: '临时标题' } })
    fireEvent.keyDown(titleInput, { key: 'Escape' })
    expect(screen.queryByRole('textbox', { name: '草稿标题' })).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: '重命名' }))
    fireEvent.change(screen.getByRole('textbox', { name: '草稿标题' }), { target: { value: '新的邀请函' } })
    fireEvent.click(screen.getByRole('button', { name: '保存' }))
    expect(await screen.findByRole('heading', { name: '新的邀请函' })).toBeVisible()
    expect(screen.queryByRole('textbox', { name: '草稿标题' })).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('tab', { name: '可用资料' }))
    expect(screen.getByRole('button', { name: '选择资料' })).toHaveTextContent('无')
    expect(screen.queryByText(material.text)).not.toBeInTheDocument()
    fireEvent.change(editor, { target: { value: 'ご招待ありがとうございます。' } })
    expect(screen.getByRole('button', { name: '存为版本' })).toBeEnabled()

    const display = screen.getByText('显示', { selector: 'summary' })
    fireEvent.click(display)
    const fontSize = screen.getByRole('spinbutton', { name: '信纸正文字号' })
    fireEvent.change(fontSize, { target: { value: '99' } })
    fireEvent.keyDown(fontSize, { key: 'Enter' })
    expect(fontSize).toHaveValue(25)
    fireEvent.change(fontSize, { target: { value: '1' } })
    fireEvent.blur(fontSize)
    expect(fontSize).toHaveValue(13)
  } finally {
    fetchMock.mockRestore()
  }
})

it('opens a newly created exercise instead of returning to the previous exercise', async () => {
  const previous = { id: 'previous-exercise', title: 'Previous topic', instructions: 'Previous draft.', target_language: 'English' }
  const created = { id: 'new-exercise', title: 'New topic', instructions: 'Write freely.', target_language: 'English', task_type: 'free' }
  window.history.replaceState(null, '', '/learning/language/writing?task=previous-exercise')
  const fetchMock = vi.spyOn(globalThis, 'fetch').mockImplementation(async (url, options) => {
    const path = new URL(String(url), 'http://localhost').pathname
    if (path.endsWith('/tasks')) return Response.json(options?.method === 'POST' ? created : [previous])
    if (path.endsWith('/previous-exercise/attempts')) return Response.json({ id: 'previous-attempt', task_id: previous.id, draft_text: 'Previous draft.', draft_version: 1 })
    if (path.endsWith('/new-exercise/attempts')) return Response.json({ id: 'new-attempt', task_id: created.id, draft_text: '', draft_version: 0 })
    return Response.json([])
  })
  const push = vi.spyOn(window.history, 'pushState')
  try {
    render(<WritingPage />)
    expect(await screen.findByRole('heading', { name: previous.title })).toBeVisible()
    fireEvent.click(screen.getByRole('button', { name: '新建草稿' }))
    fireEvent.click(await screen.findByRole('button', { name: /自由写作/ }))
    expect(await screen.findByRole('heading', { name: created.title })).toBeVisible()
    expect(screen.getByRole('textbox', { name: '草稿' })).toHaveValue('')
    expect(new URLSearchParams(window.location.search).get('task')).toBe(created.id)
    expect(push).toHaveBeenCalledWith(null, '', expect.stringContaining('task=new-exercise'))
  } finally {
    fetchMock.mockRestore()
    push.mockRestore()
  }
})

it('adds a named reference directly from pasted text', async () => {
  const reference = {
    id: 'reference', title: 'Sample letter', text: 'Sample letter\nDear Alex,',
    source_kind: 'pasted' as const, created_at: '2026-12-07T17:24:00Z',
  }
  const onAddMaterial = vi.fn(async () => reference)
  const { rerender } = render(<WritingReferences materials={[]} busy={false} onAddMaterial={onAddMaterial} onRemoveMaterial={async () => true} onSelectMaterial={vi.fn()} />)
  const paste = screen.getByRole('textbox', { name: '粘贴资料' })
  const save = screen.getByRole('button', { name: '保存材料' })
  expect(save).toBeDisabled()
  expect(screen.queryByRole('button', { name: '导入 Word' })).not.toBeInTheDocument()
  expect(screen.queryByRole('textbox', { name: '材料语言' })).not.toBeInTheDocument()
  fireEvent.change(screen.getByRole('textbox', { name: '资料标题（选填）' }), { target: { value: reference.title } })
  fireEvent.change(paste, { target: { value: reference.text } })
  fireEvent.click(save)
  expect(onAddMaterial).toHaveBeenCalledWith(reference.text, reference.title)
  rerender(<WritingReferences materials={[reference]} busy={false} onAddMaterial={onAddMaterial} onRemoveMaterial={async () => true} onSelectMaterial={vi.fn()} />)
  expect(await screen.findByRole('button', { name: '添加资料' })).toBeVisible()
  expect(screen.getByText(/Dear Alex,/)).toBeVisible()
})

it.each([true, false])('requests the next step at the selection when present (%s)', async hasSelection => {
  const draft = 'Opening. My friend will visit. Ending.'
  const selection = 'My friend will visit.'
  const start = draft.indexOf(selection)
  const editorRef = createRef<HTMLTextAreaElement>()
  const onAnalyzeSelection = vi.fn()
  const requestGuidance = vi.fn<RequestGuidance>(async (id, data) => ({
    id: 'hint', attempt_id: id, created_at: '2026-12-07T17:24:00Z',
    mode: data.mode, message: 'Try adding a detail.', draft_version: data.draft_version,
    draft_text: data.text, selection: data.selection, selection_start: data.selection_start ?? null,
  }))
  render(<>
    <textarea ref={editorRef} defaultValue={draft} />
    <WritingCoach attempt={{ id: 'attempt', draft_version: 1 } as Parameters<typeof WritingCoach>[0]['attempt']}
      draft={draft} editorRef={editorRef} requestGuidance={requestGuidance} onAnalyzeSelection={onAnalyzeSelection}
      selection={hasSelection ? { start, end: start + selection.length } : undefined}
      onDraftChange={vi.fn()} onOpenCoach={vi.fn()} onRevealDraft={vi.fn()} onMark={vi.fn()} history={[]} />
  </>)
  fireEvent.click(screen.getByRole('button', { name: '下一步提示' }))
  await waitFor(() => expect(requestGuidance).toHaveBeenCalledWith('attempt', expect.objectContaining({
    mode: 'hint', text: draft, selection: hasSelection ? selection : '', selection_start: hasSelection ? start : undefined,
  })))
  if (hasSelection) expect(onAnalyzeSelection).toHaveBeenCalledWith(start, start + selection.length)
  else expect(onAnalyzeSelection).not.toHaveBeenCalled()
})

it('clears the applied grammar underline while retaining unrelated annotations', () => {
  const original = 'I eat apple. She go home.'
  const editorRef = createRef<HTMLTextAreaElement>()
  const toolbar = document.createElement('div')
  document.body.append(toolbar)
  function TestDraft() {
    const [draft, setDraft] = useState(original)
    return <DraftEditor attempt={{ id: 'attempt', draft_version: 1 } as Parameters<typeof DraftEditor>[0]['attempt']}
      draft={draft} draftFontSize={17} editorRef={editorRef} busy={false} dirty={false}
      reviews={[{
        id: 'review', attempt_id: 'attempt', draft_version: 1, text: original, created_at: '2026-12-07T17:24:00Z',
        annotations: [
          { kind: 'grammar', start: 6, end: 11, quote: 'apple', replacement: 'apples', explanation: 'Plural.' },
          { kind: 'grammar', start: 17, end: 19, quote: 'go', replacement: 'goes', explanation: 'Singular.' },
        ],
      }]}
      onChange={setDraft} onSave={vi.fn()} requestReview={vi.fn()} requestIgnoreAnnotation={vi.fn()} onReviewed={vi.fn()} toolbar={toolbar}
      onSelectionChange={vi.fn()} marks={[]} slots={[]} onSelectSlot={vi.fn()} />
  }
  try {
    const { container } = render(<TestDraft />)
    const marks = () => Array.from(container.querySelectorAll<HTMLElement>('[data-writing-mark]'))
    expect(marks().map(mark => mark.textContent)).toEqual(['apple', 'go'])
    fireEvent.mouseEnter(marks()[0])
    fireEvent.click(screen.getByRole('button', { name: '应用建议' }))
    expect(editorRef.current).toHaveValue('I eat apples. She go home.')
    expect(marks().map(mark => mark.textContent)).toEqual(['go'])
    expect(screen.queryByRole('dialog', { name: '校对建议' })).not.toBeInTheDocument()
  } finally {
    toolbar.remove()
  }
})

it('persists an ignored annotation by its original review index after a draft edit', async () => {
  const original = 'I eat apple. She go home.'
  const editorRef = createRef<HTMLTextAreaElement>()
  const toolbar = document.createElement('div')
  document.body.append(toolbar)
  const review = {
    id: 'review', attempt_id: 'attempt', draft_version: 1, text: original, created_at: '2026-12-07T17:24:00Z',
    annotations: [
      { kind: 'grammar' as const, start: 6, end: 11, quote: 'apple', replacement: 'apples', explanation: 'Plural.' },
      { kind: 'grammar' as const, start: 17, end: 19, quote: 'go', replacement: 'goes', explanation: 'Singular.' },
    ],
  }
  const updated = { ...review, ignored_annotations: [0] }
  const requestIgnoreAnnotation = vi.fn(async () => updated)
  function TestDraft({ reopened = false }: { reopened?: boolean }) {
    const [text, setText] = useState(reopened ? `Today, ${original}` : original)
    return <DraftEditor attempt={{ id: 'attempt', draft_version: 1 } as Parameters<typeof DraftEditor>[0]['attempt']}
      draft={text} draftFontSize={17} editorRef={editorRef} busy={false} dirty={false}
      reviews={[reopened ? updated : review]} onChange={setText} onSave={vi.fn()}
      requestReview={vi.fn()} requestIgnoreAnnotation={requestIgnoreAnnotation} onReviewed={vi.fn()}
      toolbar={toolbar} onSelectionChange={vi.fn()} marks={[]} slots={[]} onSelectSlot={vi.fn()} />
  }
  try {
    const view = render(<TestDraft />)
    fireEvent.change(editorRef.current!, { target: { value: `Today, ${original}` } })
    fireEvent.mouseEnter(view.container.querySelector('[data-writing-mark]')!)
    fireEvent.click(screen.getByRole('button', { name: '忽略本次' }))
    await waitFor(() => expect(view.container.querySelectorAll('[data-writing-mark]')).toHaveLength(1))
    expect(requestIgnoreAnnotation).toHaveBeenCalledWith('attempt', 'review', 0)
    view.unmount()
    const reopened = render(<TestDraft reopened />)
    expect(Array.from(reopened.container.querySelectorAll('[data-writing-mark]'), mark => mark.textContent)).toEqual(['go'])
  } finally {
    toolbar.remove()
  }
})

it.each([
  { mode: 'selection', source: 'Please come to dinner.', expected: 'Would you join us for [event]?' },
  { mode: 'paragraph', source: 'Please come to dinner.', expected: 'Please come to dinner. Would you join us for [event]?' },
  { mode: 'selection', source: 'Please join me at dinner.', expected: undefined },
] as const)('offers copy and checks the application target for $mode from $source', ({ mode, source, expected }) => {
  const selection = 'Please come to dinner.'
  const original = `Dear Alex, ${selection} See you soon.`
  const draft = `An invitation\n${original.replace(selection, source)}`
  const editorRef = createRef<HTMLTextAreaElement>()
  function TestDraft() {
    const [text, setText] = useState(draft)
    return <>
      <textarea ref={editorRef} value={text} onChange={event => setText(event.target.value)} maxLength={20000} />
      <WritingCoach attempt={{ id: 'attempt', draft_version: 1 } as Parameters<typeof WritingCoach>[0]['attempt']}
        draft={text} editorRef={editorRef} requestGuidance={vi.fn()} onAnalyzeSelection={vi.fn()}
        onDraftChange={setText} onOpenCoach={vi.fn()} onRevealDraft={vi.fn()}
        onMark={vi.fn()} history={[{
          id: 'guidance', attempt_id: 'attempt', created_at: '2026-12-07T17:24:00Z', mode: 'patterns',
          message: '', draft_version: 0, draft_text: original, selection, selection_start: original.indexOf(selection),
          pattern_source: mode, patterns: [
            { label: 'Invitation', template: 'Would you join us for [event]?', explanation: 'Polite invitation.' },
            { label: 'Alternative', template: 'We would love to see you at [event].', explanation: 'Warm invitation.' },
          ],
        }]} />
    </>
  }

  render(<TestDraft />)
  const guidanceHistory = screen.getByRole('region', { name: 'AI 引导历史' })
  expect(guidanceHistory).toBeVisible()
  expect(within(guidanceHistory).getByRole('list')).not.toHaveClass('max-h-28')
  expect(within(guidanceHistory).getByRole('list')).toHaveClass('lg:min-h-0', 'lg:overflow-y-auto')
  const preview = within(guidanceHistory).getByText(selection)
  expect(preview).toBeVisible()
  expect(preview).toHaveClass('truncate')
  const time = guidanceHistory.querySelector('time')!
  expect(time).toHaveAttribute('datetime', '2026-12-07T17:24:00Z')
  expect(time.textContent!.length).toBeLessThan(time.title.length)
  expect(screen.getAllByRole('button', { name: '复制句式' })).toHaveLength(2)
  const [first, alternative] = screen.getAllByRole('button', { name: '应用' })
  if (expected) {
    fireEvent.click(first)
    const firstDraft = draft.replace(selection, expected)
    expect(editorRef.current).toHaveValue(firstDraft)
    expect(screen.getByRole('button', { name: '已应用' })).toBeDisabled()
    fireEvent.click(alternative)
    expect(editorRef.current).toHaveValue(firstDraft.replace('Would you join us for [event]?', 'We would love to see you at [event].'))
  } else {
    expect(first).toBeDisabled()
    expect(alternative).toBeDisabled()
  }
})

it('opens the latest saved version, toggles comparison and chooses an earlier revision', async () => {
  const date = '2026-12-07T17:24:00Z'
  const requestFeedback = vi.fn(async () => ({ annotations: [], created_at: date }))
  const evaluation = {
    id: 'evaluation-2', attempt_id: 'attempt', created_at: date, mode: 'evaluation' as const,
    draft_version: 1, draft_text: 'The latest draft.\n', selection: '', selection_start: null,
    message: 'Latest version strengths.', suggestions: [{ advice: 'Add evidence.', quote: 'The latest draft.' }],
  }
  render(<WritingHistory id="writing-records"
    evaluationHistory={[
      { ...evaluation, id: 'superseded', created_at: '2026-12-07T16:24:00Z', message: 'Superseded evaluation.' },
      evaluation,
      { ...evaluation, id: 'older', draft_version: 0, draft_text: 'The earlier draft.', message: 'Earlier version strengths.',
        strengths: [{ label: 'Clear opening', quote: 'The earlier draft.', explanation: 'A direct opening identifies the topic.' }] },
      { ...evaluation, id: 'unsaved', draft_text: 'A later unsaved version.', message: 'Unsubmitted version strengths.' },
    ]}
    requestComparison={vi.fn(async () => [
      { kind: 'removed' as const, text: 'The earlier draft.' },
      { kind: 'added' as const, text: 'The latest draft.' },
    ])}
    requestFeedback={requestFeedback}
    submissions={[
      { id: 'revision-2', attempt_id: 'attempt', revision_no: 2, text: 'The latest draft.', draft_version: 1, submitted_at: date, note: 'Final revision' },
      { id: 'revision-1', attempt_id: 'attempt', revision_no: 1, text: 'The earlier draft.', draft_version: 0, submitted_at: date, note: 'First draft' },
    ]} />)
  const history = within(screen.getByRole('region', { name: '版本历史' }))
  expect(history.getByText('The latest draft.', { selector: 'p' })).toBeVisible()
  expect(history.getByRole('button', { name: '版本历史' })).toHaveTextContent('版本 2 · Final revision')
  expect(history.queryByText('Final revision', { exact: true })).not.toBeInTheDocument()
  expect(history.getByText('Latest version strengths.')).toBeVisible()
  expect(history.queryByText('Superseded evaluation.')).not.toBeInTheDocument()
  expect(history.queryByText(/全文评价历史/)).not.toBeInTheDocument()
  expect(history.queryByText('Unsubmitted version strengths.')).not.toBeInTheDocument()
  expect(screen.queryByRole('tab', { name: '校对记录' })).not.toBeInTheDocument()
  const actions = within(history.getByRole('group', { name: '版本查看方式' }))
  const compare = actions.getByRole('button', { name: /^对比$/ })
  const proofread = actions.getByRole('button', { name: '校对这一版' })
  fireEvent.click(compare)
  expect(compare).toHaveAttribute('aria-pressed', 'true')
  const added = await history.findByText('The latest draft.', { selector: 'ins' })
  expect(added).toBeVisible()
  expect(added).toHaveClass('bg-transparent', 'underline')
  expect(history.getByText('The earlier draft.', { selector: 'del' })).toHaveClass('bg-transparent', 'line-through')
  fireEvent.click(compare)
  expect(compare).toHaveAttribute('aria-pressed', 'false')
  fireEvent.click(compare)
  fireEvent.click(proofread)
  expect(compare).toHaveAttribute('aria-pressed', 'false')
  await waitFor(() => expect(requestFeedback).toHaveBeenCalledWith('revision-2', false))
  await actions.findByRole('button', { name: '重新校对这一版' })
  fireEvent.click(history.getByRole('button', { name: '版本历史' }))
  fireEvent.click(history.getByRole('menuitem', { name: /版本 1.*First draft/ }))
  expect(history.getByText('The earlier draft.', { selector: 'p' })).toBeVisible()
  expect(history.getByText('Clear opening')).toBeVisible()
  expect(history.getByText('Earlier version strengths.')).toBeVisible()
  expect(history.getByText('Clear opening').closest('section')).not.toHaveClass('bg-card', 'border', 'rounded-lg')
  expect(history.getByText('The earlier draft.', { selector: 'blockquote' })).toBeVisible()
  expect(history.getByText('A direct opening identifies the topic.')).toBeVisible()
  expect(history.queryByText('Latest version strengths.')).not.toBeInTheDocument()
})

it('keeps a long version list inside a scrollable dropdown and focuses the selected revision', () => {
  const date = '2026-12-07T17:24:00Z'
  render(<WritingHistory id="writing-records" requestComparison={vi.fn()} requestFeedback={vi.fn()}
    submissions={Array.from({ length: 20 }, (_, index) => ({
      id: `revision-${20 - index}`, attempt_id: 'attempt', revision_no: 20 - index,
      text: `Draft ${20 - index}`, draft_version: 20 - index, submitted_at: date, note: '',
    }))} />)
  const picker = screen.getByRole('button', { name: '版本历史' })
  vi.spyOn(picker, 'getBoundingClientRect').mockReturnValue(new DOMRect(100, 620, 300, 44))
  fireEvent.click(picker)
  const menu = screen.getByRole('menu', { name: '版本历史' })
  expect(menu).toHaveClass('absolute', 'bottom-full', 'max-h-72', 'overflow-y-auto', 'overscroll-contain')
  expect(menu).toHaveStyle({ maxHeight: 'min(18rem, 612px)' })
  expect(within(menu).getAllByRole('menuitem')).toHaveLength(20)
  fireEvent.click(within(menu).getByRole('menuitem', { name: /^版本 1\D/ }))
  expect(picker).toHaveFocus()
  fireEvent.click(picker)
  const selected = screen.getByRole('menuitem', { name: /^版本 1\D/ })
  expect(selected).toHaveAttribute('aria-current', 'page')
  expect(selected).toHaveFocus()
})

it('keeps evaluations isolated when different saved versions have identical text', () => {
  const date = '2026-12-07T17:24:00Z'
  const text = 'Same text.'
  const base = { attempt_id: 'attempt', mode: 'evaluation' as const, draft_text: text, selection: '', selection_start: null }
  render(<WritingHistory id="writing-records" requestComparison={vi.fn()} requestFeedback={vi.fn()}
    evaluationHistory={[
      { ...base, id: 'new', draft_version: 3, created_at: '2026-12-07T17:30:00Z', message: 'Third version only.' },
      { ...base, id: 'old', draft_version: 1, created_at: date, message: 'First version only.' },
      { ...base, id: 'unsubmitted', draft_version: 4, created_at: '2026-12-07T17:40:00Z', message: 'Unsaved version only.' },
    ]}
    submissions={[
      { id: 'revision-3', attempt_id: 'attempt', revision_no: 3, draft_version: 3, text, submitted_at: date, note: '' },
      { id: 'revision-2', attempt_id: 'attempt', revision_no: 2, draft_version: 2, text: 'Different text.', submitted_at: date, note: '' },
      { id: 'revision-1', attempt_id: 'attempt', revision_no: 1, draft_version: 1, text, submitted_at: date, note: '' },
    ]} />)
  const region = within(screen.getByRole('region', { name: '版本历史' }))
  expect(region.getByText('Third version only.')).toBeVisible()
  expect(region.queryByText('Unsaved version only.')).not.toBeInTheDocument()
  fireEvent.click(region.getByRole('button', { name: '版本历史' }))
  fireEvent.click(region.getByRole('menuitem', { name: /^版本 1/ }))
  expect(region.getByText('First version only.')).toBeVisible()
  expect(region.queryByText('Third version only.')).not.toBeInTheDocument()
  fireEvent.click(region.getByRole('button', { name: '版本历史' }))
  fireEvent.click(region.getByRole('menuitem', { name: /^版本 2/ }))
  expect(region.queryByText('First version only.')).not.toBeInTheDocument()
  expect(region.queryByText('Third version only.')).not.toBeInTheDocument()
})

it('anchors a history correction to the hovered line using its measured popup size', () => {
  const date = '2026-12-07T17:24:00Z'
  const quote = 'to contacting'
  render(<WritingHistory id="writing-records" requestComparison={vi.fn()} requestFeedback={vi.fn()}
    submissions={[{
      id: 'revision', attempt_id: 'attempt', revision_no: 1, draft_version: 1,
      text: quote, note: '', submitted_at: date, feedback: {
        created_at: date, annotations: [{ kind: 'grammar', start: 0, end: quote.length,
          quote, replacement: 'to contact', explanation: 'Use the infinitive.' }],
      },
    }]} />)
  const marker = screen.getByRole('button', { name: `语法: ${quote}` })
  const firstLine = new DOMRect(200, window.innerHeight - 125, 80, 24)
  const secondLine = new DOMRect(100, window.innerHeight - 75, 100, 24)
  const rectangles = vi.spyOn(marker, 'getClientRects').mockReturnValue([firstLine, secondLine] as unknown as DOMRectList)
  const bounds = vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(function (this: HTMLElement) {
    return this.getAttribute('role') === 'dialog' ? new DOMRect(0, 0, 352, 100) : new DOMRect()
  })
  try {
    fireEvent.mouseEnter(marker, { clientX: 110, clientY: secondLine.top + 5 })
    expect(screen.getByRole('dialog', { name: '校对建议' })).toHaveStyle({
      left: '100px', top: `${secondLine.top - 108}px`,
    })
    expect(marker).not.toHaveClass('hover:bg-muted', 'aria-expanded:bg-muted')
    fireEvent.keyDown(marker, { key: 'Escape' })
    expect(screen.queryByRole('dialog', { name: '校对建议' })).not.toBeInTheDocument()
  } finally {
    rectangles.mockRestore()
    bounds.mockRestore()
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
