import { createRef, useState } from 'react'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeAll, beforeEach, expect, it, vi } from 'vitest'
import LanguageLearningPage from '@/app/(workspace)/learning/language/page'
import ListeningPage from '@/app/(workspace)/learning/language/listening/page'
import SpeakingPage from '@/app/(workspace)/learning/language/speaking/page'
import ReadingPage from '@/app/(workspace)/learning/language/reading/page'
import WritingPage from '@/app/(workspace)/learning/language/writing/page'
import { WritingHistory } from '@/app/(workspace)/learning/language/writing/WritingHistory'
import { WritingCoach } from '@/app/(workspace)/learning/language/writing/WritingCoach'
import { WritingReferences } from '@/app/(workspace)/learning/language/writing/WritingReferences'
import { DraftEditor } from '@/app/(workspace)/learning/language/writing/DraftEditor'
import type { RequestGuidance } from '@/app/(workspace)/learning/language/writing/api'
import { PageBar } from '@/components/sidebar/PageBar'
import { ensureLanguage, initI18n } from '@/i18n/init'

vi.mock('next/navigation', () => ({
  usePathname: () => '/learning/language',
  useSearchParams: () => new URLSearchParams(window.location.search),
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
  HTMLDialogElement.prototype.showModal ??= function () { this.setAttribute('open', '') }
  HTMLDialogElement.prototype.close ??= function () { this.removeAttribute('open') }
  HTMLElement.prototype.scrollIntoView ??= function () {}
})

beforeEach(() => {
  window.history.replaceState(null, '', '/learning/language')
  vi.spyOn(window, 'matchMedia').mockImplementation(query => ({
    matches: query === '(min-width: 1024px)', media: query, onchange: null,
    addListener: vi.fn(), removeListener: vi.fn(), addEventListener: vi.fn(),
    removeEventListener: vi.fn(), dispatchEvent: vi.fn(() => false),
  }))
})

it('links from language learning to all four modules without a new learning button', () => {
  render(<LanguageLearningPage />)
  expect(screen.getByRole('heading', { level: 1, name: '语言学习' })).toBeVisible()
  expect(screen.queryByRole('link', { name: '新建学习' })).not.toBeInTheDocument()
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
    if (slug === 'writing') {
      expect(await screen.findByRole('dialog', { name: '选择写作方式' })).toBeVisible()
      expect(screen.getByRole('button', { name: /自由写作/ })).toBeVisible()
      expect(screen.getByRole('button', { name: /命题写作/ })).toBeVisible()
    } else {
      expect(screen.getByRole('heading', { level: 1, name: label })).toBeVisible()
      expect(screen.getByText('敬请期待')).toBeVisible()
      expect(screen.getByRole('link', { name: '语言学习' })).toHaveAttribute('href', '/learning/language')
    }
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
    if (path.endsWith('/tasks/exercise') && options?.method === 'PATCH') {
      return Response.json({ ...task, ...JSON.parse(String(options.body)), material_snapshot: material })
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
    fireEvent.click(await screen.findByRole('button', { name: /命题写作/ }))
    const form = within(await screen.findByRole('dialog', { name: '创建写作题目' }))
    fireEvent.change(form.getByLabelText('标题'), { target: { value: task.title } })
    fireEvent.change(form.getByLabelText('目标语言'), { target: { value: task.target_language } })
    fireEvent.change(form.getByLabelText('题目要求'), { target: { value: task.instructions } })
    fireEvent.click(form.getByRole('button', { name: /CEFR/ }))
    fireEvent.click(form.getByRole('menuitem', { name: /^B1/ }))
    fireEvent.click(form.getByRole('button', { name: '参考材料' }))
    fireEvent.click(form.getByRole('menuitem', { name: material.title }))
    fireEvent.click(screen.getByRole('button', { name: '开始写作' }))

    expect(await screen.findByRole('heading', { name: task.title })).toBeVisible()
    const editor = screen.getByRole('textbox', { name: '草稿' })
    await waitFor(() => expect(editor).toHaveFocus())
    fireEvent.click(screen.getByRole('button', { name: /^版本历史$/ }))
    expect(editor).not.toBeVisible()
    const history = within(screen.getByRole('region', { name: '版本历史' }))
    expect(screen.queryByRole('tab', { name: '校对记录' })).not.toBeInTheDocument()
    expect(history.getByText('I recieved it.')).toBeVisible()
    expect(screen.queryByRole('button', { name: '重命名' })).not.toBeInTheDocument()
    fireEvent.click(history.getByRole('button', { name: '校对这一版' }))
    fireEvent.click(await screen.findByRole('button', { name: '拼写: recieved' }))
    expect(screen.getByText('这个单词的正确拼写是 received。')).toBeVisible()
    expect(screen.getByText('received', { selector: 'ins' })).toBeVisible()
    fireEvent.click(history.getByRole('button', { name: '重新校对这一版' }))
    await history.findByRole('button', { name: '重新校对这一版' })
    fireEvent.click(screen.getByRole('button', { name: '拼写: recieved' }))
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
    expect(screen.getByText(material.text)).toBeVisible()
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

it('adds a named reference directly from pasted text', async () => {
  const reference = {
    id: 'reference', title: 'Sample letter', text: 'Sample letter\nDear Alex,',
    source_kind: 'pasted' as const, created_at: '2026-12-07T17:24:00Z',
  }
  const onAddMaterial = vi.fn(async () => reference)
  const { rerender } = render(<WritingReferences materials={[]} busy={false} onAddMaterial={onAddMaterial} onRemoveMaterial={async () => true} />)
  const paste = screen.getByRole('textbox', { name: '粘贴资料' })
  const save = screen.getByRole('button', { name: '保存材料' })
  expect(save).toBeDisabled()
  expect(screen.queryByRole('button', { name: '导入 Word' })).not.toBeInTheDocument()
  expect(screen.queryByRole('textbox', { name: '材料语言' })).not.toBeInTheDocument()
  fireEvent.change(screen.getByRole('textbox', { name: '资料标题（选填）' }), { target: { value: reference.title } })
  fireEvent.change(paste, { target: { value: reference.text } })
  fireEvent.click(save)
  expect(onAddMaterial).toHaveBeenCalledWith(reference.text, reference.title)
  rerender(<WritingReferences materials={[reference]} busy={false} onAddMaterial={onAddMaterial} onRemoveMaterial={async () => true} />)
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
      onChange={setDraft} onSave={vi.fn()} requestReview={vi.fn()} onReviewed={vi.fn()} toolbar={toolbar}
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
  const guidanceHistory = screen.getByText(/AI 引导历史/).closest('details')
  expect(guidanceHistory).toHaveAttribute('open')
  expect(within(guidanceHistory!).getByRole('list')).toHaveClass('max-h-28', 'overflow-y-auto')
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
  render(<WritingHistory id="writing-records"
    requestComparison={vi.fn(async () => [
      { kind: 'removed' as const, text: 'The earlier draft.' },
      { kind: 'added' as const, text: 'The latest draft.' },
    ])}
    requestFeedback={requestFeedback}
    submissions={[
      { id: 'revision-2', attempt_id: 'attempt', revision_no: 2, text: 'The latest draft.', draft_version: 1, submitted_at: date, note: '' },
      { id: 'revision-1', attempt_id: 'attempt', revision_no: 1, text: 'The earlier draft.', draft_version: 0, submitted_at: date, note: '' },
    ]} />)
  const history = within(screen.getByRole('region', { name: '版本历史' }))
  expect(history.getByText('The latest draft.')).toBeVisible()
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
  fireEvent.click(history.getByRole('menuitem', { name: /版本 1/ }))
  expect(history.getByText('The earlier draft.')).toBeVisible()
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
  expect(menu).toHaveClass('fixed', 'max-h-72', 'overflow-y-auto', 'overscroll-contain')
  expect(menu).toHaveStyle({ bottom: `${window.innerHeight - 620 + 4}px`, maxHeight: '288px' })
  expect(within(menu).getAllByRole('menuitem')).toHaveLength(20)
  fireEvent.click(within(menu).getByRole('menuitem', { name: /^版本 1\D/ }))
  expect(picker).toHaveFocus()
  fireEvent.click(picker)
  const selected = screen.getByRole('menuitem', { name: /^版本 1\D/ })
  expect(selected).toHaveAttribute('aria-current', 'page')
  expect(selected).toHaveFocus()
})
