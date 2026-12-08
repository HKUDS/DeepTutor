import { fireEvent, render, screen, within } from '@testing-library/react'
import { beforeAll, expect, it, vi } from 'vitest'
import LanguageLearningPage from '@/app/(workspace)/learning/language/page'
import ListeningPage from '@/app/(workspace)/learning/language/listening/page'
import SpeakingPage from '@/app/(workspace)/learning/language/speaking/page'
import ReadingPage from '@/app/(workspace)/learning/language/reading/page'
import WritingPage from '@/app/(workspace)/learning/language/writing/page'
import { PageBar } from '@/components/sidebar/PageBar'
import { ensureLanguage, initI18n } from '@/i18n/init'

vi.mock('next/navigation', () => ({
  usePathname: () => '/learning/language',
  useSearchParams: () => new URLSearchParams(),
}))
vi.mock('@/hooks/useAuthStatus', () => ({ useAuthStatus: () => ({ learningPolicy: null }) }))
vi.mock('@/hooks/useDevice', () => ({ useDevice: () => ({ isMobile: false }) }))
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
  fireEvent.click(screen.getByRole('button', { name: '语言学习' }))
  expect(screen.getByRole('menuitem', { name: '语言学习' })).toHaveAttribute('aria-current', 'page')
  expect(screen.getByRole('menuitem', { name: '全部学习' })).toHaveAttribute('href', '/learning')
})

it.each(routes)('opens $slug as a standalone page with a return to the chooser', async ({ slug, label, Page }) => {
  const fetchMock = vi.spyOn(globalThis, 'fetch').mockImplementation(async () => Response.json([]))
  try {
    render(<Page />)
    expect(screen.getByRole('heading', { level: 1, name: label })).toBeVisible()
    if (slug === 'writing') {
      fireEvent.click(await screen.findByText('资料'))
      expect(screen.getByRole('heading', { name: '粘贴材料' })).toBeVisible()
      expect(screen.getByRole('button', { name: '导入 Word' })).toBeVisible()
      expect(screen.getByRole('button', { name: '笔记本草稿' })).toBeVisible()
    } else {
      expect(screen.getByText('敬请期待')).toBeVisible()
    }
    expect(screen.getByRole('link', { name: '语言学习' })).toHaveAttribute('href', '/learning/language')
  } finally {
    fetchMock.mockRestore()
  }
})

it('opens and focuses the writing sheet after creating a topic', async () => {
  const task = {
    id: 'exercise', title: '回复邀请函', instructions: '写一封回信。', target_language: '日语', level: 'B1',
  }
  const material = { id: 'invitation', title: '邀请函原文', text: '周六晚上有空吗？' }
  const submittedAt = '2026-12-07T17:24:00Z'
  const fetchMock = vi.spyOn(globalThis, 'fetch').mockImplementation(async (url, options) => {
    const requestUrl = new URL(String(url), 'http://localhost')
    const path = requestUrl.pathname
    if (path.endsWith('/materials')) return Response.json([material])
    if (path.endsWith('/tasks') && options?.method === 'POST') {
      expect(JSON.parse(String(options.body))).toMatchObject({ level: 'B1', material_id: material.id })
      return Response.json({ ...task, material_snapshot: material })
    }
    if (path.endsWith('/exercise/attempts')) {
      return Response.json({ id: 'attempt', task_id: task.id, draft_text: '', draft_version: 0 })
    }
    if (path.endsWith('/attempt/submissions')) {
      return Response.json([{ id: 'version-one', revision_no: 1, text: 'I recieved it.', submitted_at: submittedAt }])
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
    const form = within(await screen.findByRole('form', { name: '创建写作题目' }))
    fireEvent.change(form.getByLabelText('标题'), { target: { value: task.title } })
    fireEvent.change(form.getByLabelText('目标语言'), { target: { value: task.target_language } })
    fireEvent.change(form.getByLabelText('题目要求'), { target: { value: task.instructions } })
    fireEvent.change(form.getByRole('combobox', { name: /CEFR/ }), { target: { value: 'B1' } })
    fireEvent.change(form.getByRole('combobox', { name: '参考材料' }), { target: { value: material.id } })
    fireEvent.click(screen.getByRole('button', { name: '开始写作' }))

    expect(await screen.findByRole('heading', { name: task.title })).toBeVisible()
    const time = screen.getByText(new Intl.DateTimeFormat('zh', {
      dateStyle: 'medium', timeStyle: 'short',
    }).format(new Date(submittedAt)))
    expect(time).toHaveAttribute('datetime', submittedAt)
    expect(time).toBeVisible()
    fireEvent.click(screen.getByText(/邀请函原文/))
    expect(screen.getByText(material.text)).toBeVisible()
    const editor = screen.getByRole('textbox', { name: '草稿' })
    expect(editor).toHaveFocus()
    fireEvent.click(screen.getByRole('button', { name: '获取反馈' }))
    fireEvent.click(await screen.findByRole('button', { name: '拼写: recieved' }))
    expect(screen.getByText('这个单词的正确拼写是 received。')).toBeVisible()
    expect(screen.getByText('received', { selector: 'ins' })).toBeVisible()
    fireEvent.click(screen.getByRole('button', { name: '重新校对' }))
    await screen.findByRole('button', { name: '重新校对' })
    fireEvent.click(screen.getByRole('button', { name: '拼写: recieved' }))
    expect(screen.getByText('重新校对后的解释。')).toBeVisible()
    fireEvent.change(editor, { target: { value: 'ご招待ありがとうございます。' } })
    expect(screen.getByRole('button', { name: '保存草稿' })).toBeEnabled()
  } finally {
    fetchMock.mockRestore()
  }
})

it('imports a Word file immediately after choosing it', async () => {
  const fetchMock = vi.spyOn(globalThis, 'fetch').mockImplementation(async (url, options) => {
    if (String(url).includes('/materials/import/docx')) {
      expect((options?.body as FormData).get('file')).toMatchObject({ name: 'sample.docx' })
      return Response.json({ id: 'word-material', title: 'sample', text: 'Imported text' })
    }
    return Response.json([])
  })
  try {
    const { container } = render(<WritingPage />)
    fireEvent.click(await screen.findByText('资料'))
    const fileInput = container.querySelector<HTMLInputElement>('input[type=file]')
    expect(fileInput).toHaveAttribute('accept', '.docx')
    if (!fileInput) throw new Error('Word picker missing')
    const openPicker = vi.spyOn(fileInput, 'click')
    fireEvent.click(screen.getByRole('button', { name: '导入 Word' }))
    expect(openPicker).toHaveBeenCalledOnce()
    fireEvent.change(fileInput, { target: { files: [new File(['test'], 'sample.docx')] } })
    expect(await screen.findByRole('option', { name: 'sample' })).toBeInTheDocument()
  } finally {
    fetchMock.mockRestore()
  }
})
