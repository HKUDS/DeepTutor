import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, beforeAll, beforeEach, expect, it, vi } from 'vitest'
import ArticlePage from '@/app/(shell)/(workspace)/learning/language/reading/[documentId]/[articleId]/page'
import { LanguageReadingWorkspace } from '@/components/language/reading/LanguageReadingWorkspace'
import { ensureLanguage, initI18n } from '@/i18n/init'
import {
  readingApi,
  type ReadingMessage,
  type ReadingQuiz,
  type ReadingWorkspace,
} from '@/lib/language-reading-api'
import { languageReadingArticleRoute } from '@/lib/learning-routes'

const push = vi.hoisted(() => vi.fn())
vi.mock('next/navigation', () => ({ useRouter: () => ({ push }) }))

const sentence = 'Neil relied on the clock to catch his bus.'
const second = 'Ada moved the clock into the hall.'
const content = sentence + '\n\n' + second
const docId = 'book'
const articleId = 'one'
const articles = [
  {
    article_id: articleId,
    document_id: docId,
    title: 'A quiet hour',
    article_index: 0,
    word_count: 17,
    created_at: 1,
  },
  {
    article_id: 'two',
    document_id: docId,
    title: 'By the harbour',
    article_index: 1,
    word_count: 14,
    created_at: 1,
  },
]
const data: ReadingWorkspace = {
  quiz_allowed: true,
  analysis_allowed: true,
  translation_allowed: true,
  document: {
    mastered_count: 0,
    document_id: docId,
    title: 'Everyday places',
    filename: 'places.txt',
    source_type: 'example',
    goal_prompt: '',
    created_at: 1,
    updated_at: 1,
    articles,
  },
  article: { ...articles[0], content },
  chat: [],
  quiz: null,
  immersive_translation: null,
}
const quiz: ReadingQuiz = {
  article_id: articleId,
  quiz_id: 'quiz',
  created_at: 2,
  goal_prompt: '',
  mode: 'guided',
  total: 1,
  answers: null,
  score: null,
  verdicts: null,
  submitted_at: null,
  completed: false,
  completion_summary: null,
  questions: [
    {
      id: 'q1',
      focus: 'main_idea',
      prompt: 'What problem does the passage address?',
      choices: ['Keeping time for readers', 'Buying a boat', 'Fixing a bus', 'Finding a book'],
    },
  ],
}
const evidence = sentence + '\n\nAda moved the clock'
const graded: ReadingQuiz = {
  ...quiz,
  answers: { q1: 0 },
  score: 1,
  verdicts: {
    q1: { correct: true, correct_choice_index: 0, evidence, explanation: '尼尔需要赶公交。' },
  },
}
const stepTwo: ReadingQuiz = {
  ...graded,
  total: 2,
  questions: [
    ...quiz.questions,
    {
      id: 'q2',
      focus: 'detail',
      prompt: 'Where did the clock go?',
      choices: ['The street', 'The hall', 'The window', 'The bus'],
    },
  ],
}
const answeredTwo: ReadingQuiz = {
  ...stepTwo,
  answers: { q1: 0, q2: 2 },
  verdicts: {
    ...graded.verdicts,
    q2: {
      correct: false,
      correct_choice_index: 1,
      evidence: second,
      explanation: '钟被移到了大厅。',
    },
  },
}
const stepThree: ReadingQuiz = {
  ...answeredTwo,
  total: 3,
  questions: [
    ...answeredTwo.questions,
    {
      id: 'q3',
      focus: 'scaffold',
      prompt: 'What does moving the clock suggest about Ada?',
      choices: [
        'She listens to others',
        'She dislikes clocks',
        'She misses the bus',
        'She is in a hurry',
      ],
    },
  ],
}
const mastered: ReadingQuiz = {
  ...stepThree,
  score: 2,
  submitted_at: 4,
  completed: true,
  completion_summary: '你已经理解了这篇文章，能看出艾达如何兼顾读者的不同需求。',
  answers: { ...answeredTwo.answers, q3: 0 },
  verdicts: {
    ...answeredTwo.verdicts,
    q3: {
      correct: true,
      correct_choice_index: 0,
      explanation: '艾达听取了读者的意见。',
      evidence: 'moved the clock',
    },
  },
}
const exchange: ReadingMessage[] = [
  {
    article_id: articleId,
    message_id: 'u',
    role: 'user',
    content: 'Why did Ada move it?',
    quoted_text: sentence,
    created_at: 2,
  },
  {
    article_id: articleId,
    message_id: 'a',
    role: 'assistant',
    content: '为了让尼尔仍能查看时间。',
    quoted_text: null,
    created_at: 3,
  },
]

beforeAll(async () => {
  const i18n = initI18n('en')
  await ensureLanguage('en')
  await i18n.changeLanguage('en')
  // jsdom implements DOM ranges but has no physical layout.
  Object.defineProperty(Range.prototype, 'getBoundingClientRect', {
    configurable: true,
    value: () => new DOMRect(100, 100, 80, 20),
  })
})
const originalScroll = Object.getOwnPropertyDescriptor(HTMLElement.prototype, 'scrollIntoView')
const scroll = vi.fn()
beforeEach(() => {
  scroll.mockClear()
  Object.defineProperty(HTMLElement.prototype, 'scrollIntoView', {
    configurable: true,
    value: scroll,
  })
  vi.spyOn(readingApi, 'workspace').mockResolvedValue(data)
  vi.spyOn(readingApi, 'savePosition').mockResolvedValue(undefined)
})
afterEach(() => {
  if (originalScroll) Object.defineProperty(HTMLElement.prototype, 'scrollIntoView', originalScroll)
  else Reflect.deleteProperty(HTMLElement.prototype, 'scrollIntoView')
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

function select(p: HTMLElement, text: string) {
  const node = p.firstChild!
  const start = node.textContent!.indexOf(text)
  const range = document.createRange()
  range.setStart(node, start)
  range.setEnd(node, start + text.length)
  const selection = window.getSelection()!
  selection.removeAllRanges()
  selection.addRange(range)
  fireEvent.pointerUp(p)
}

it('opens the article route, switches passages and saves the optional goal', async () => {
  vi.spyOn(readingApi, 'updateGoal').mockResolvedValue({
    ...data.document,
    goal_prompt: 'Track time',
  })
  render(await ArticlePage({ params: Promise.resolve({ documentId: docId, articleId }) }))
  expect(await screen.findByRole('heading', { name: 'A quiet hour' })).toBeVisible()
  expect(screen.getByRole('link', { name: 'English Reading' })).toHaveAttribute(
    'href',
    '/learning/language/reading'
  )
  expect(screen.getByText('Everyday places')).toBeVisible()
  fireEvent.click(screen.getByRole('button', { name: /Contents/ }))
  const rail = screen.getByRole('navigation', { name: 'Articles in this material' })
  expect(within(rail).getByRole('link', { name: /1.*A quiet hour/ })).toHaveAttribute(
    'aria-current',
    'page'
  )
  expect(within(rail).getByRole('link', { name: /2.*By the harbour/ })).toHaveAttribute(
    'href',
    '/learning/language/reading/book/two'
  )
  const columns = rail.parentElement!
  expect(columns.children).toHaveLength(3)
  expect(columns.children[1]).toContainElement(screen.getByRole('article'))
  fireEvent.click(screen.getByRole('button', { name: 'Chat' }))
  expect(columns.children[2]).toContainElement(
    screen.getByRole('complementary', { name: 'Article chat' })
  )
  expect(rail).not.toBeVisible()
  expect(columns.children[2]).toContainElement(screen.getByRole('log'))
  expect(screen.getByRole('button', { name: 'Previous article' })).toBeDisabled()
  expect(screen.getByRole('link', { name: 'Next article' })).toHaveAttribute(
    'href',
    '/learning/language/reading/book/two'
  )
  fireEvent.change(screen.getByRole('combobox'), { target: { value: 'two' } })
  expect(push).toHaveBeenCalledWith('/learning/language/reading/book/two')
  fireEvent.click(screen.getByRole('button', { name: 'Add a reading goal' }))
  fireEvent.change(screen.getByRole('textbox', { name: 'Reading goal (optional)' }), {
    target: { value: 'Track time' },
  })
  fireEvent.click(screen.getByRole('button', { name: 'Save goal' }))
  expect(await screen.findByText('Reading goal · Track time')).toBeVisible()
  expect(readingApi.updateGoal).toHaveBeenCalledWith(docId, 'Track time')
  expect(languageReadingArticleRoute('my / book', 'q?#', 'scope')).toBe(
    '/learning/language/reading/my%20%2F%20book/q%3F%23?dt_workspace=scope'
  )
})

it('translates a word in its sentence and quotes a new selection into the article conversation', async () => {
  vi.spyOn(readingApi, 'translate').mockResolvedValue({
    kind: 'word',
    translation: '依靠',
    pos: '动词',
    note: '这里指需要借助时钟。',
  })
  vi.spyOn(readingApi, 'chat').mockResolvedValue(exchange)
  render(<LanguageReadingWorkspace documentId={docId} articleId={articleId} />)
  const paragraph = await screen.findByText(sentence)
  select(paragraph, 'relied')
  const pop = within(screen.getByRole('region', { name: 'Selected text' }))
  expect(pop.getAllByRole('button')).toHaveLength(1)
  expect(pop.queryByRole('button', { name: 'Translate' })).toBeNull()
  expect(pop.getByRole('status')).toHaveTextContent('Translating')
  expect(await pop.findByText('依靠')).toBeVisible()
  expect(pop.getByText('动词')).toBeVisible()
  expect(readingApi.translate).toHaveBeenCalledWith(
    articleId,
    'relied',
    sentence,
    expect.any(AbortSignal)
  )
  select(paragraph, sentence)
  fireEvent.click(screen.getByRole('button', { name: 'Ask AI' }))
  expect(readingApi.chat).not.toHaveBeenCalled()
  const panel = within(screen.getByRole('complementary', { name: 'Article chat' }))
  expect(panel.getByRole('blockquote')).toHaveTextContent(sentence)
  expect(panel.getByRole('textbox')).toHaveFocus()
  fireEvent.change(panel.getByRole('textbox'), { target: { value: 'Why did Ada move it?' } })
  fireEvent.click(panel.getByRole('button', { name: 'Send' }))
  expect(readingApi.chat).toHaveBeenCalledWith(articleId, 'Why did Ada move it?', sentence)
  expect(await panel.findByText(exchange[1].content)).toBeVisible()
  expect(within(panel.getByRole('log')).getByRole('blockquote')).toHaveTextContent(sentence)
  expect(panel.queryByRole('button', { name: 'Remove quote' })).toBeNull()
})

function expectSingleStream(section: HTMLElement) {
  const quizView = within(section)
  expect(quizView.getAllByRole('navigation')).toHaveLength(1)
  expect(
    quizView.queryByRole('button', { name: /round|batch|one more question|^start$/i })
  ).toBeNull()
  return within(quizView.getByRole('navigation', { name: 'Question steps' }))
}

it('reveals one step at a time, highlights each explanation automatically and completes after a follow-up', async () => {
  const generate = vi.spyOn(readingApi, 'generate').mockResolvedValue(quiz)
  vi.spyOn(readingApi, 'answer')
    .mockResolvedValueOnce(graded)
    .mockResolvedValueOnce(answeredTwo)
    .mockResolvedValueOnce(mastered)
  const next = vi
    .spyOn(readingApi, 'next')
    .mockResolvedValueOnce(stepTwo)
    .mockResolvedValueOnce(stepThree)
  render(<LanguageReadingWorkspace documentId={docId} articleId={articleId} />)
  fireEvent.click(await screen.findByRole('button', { name: 'Quiz' }))
  const section = await screen.findByRole('region', { name: 'Reading comprehension' })
  expect(within(section).getAllByRole('button')).toHaveLength(1)
  expect(within(section).queryByRole('navigation')).toBeNull()
  fireEvent.click(within(section).getByRole('button', { name: 'Start' }))
  const submit = await screen.findByRole('button', { name: 'Submit answer' })
  expect(submit).toBeDisabled()
  const nav = expectSingleStream(section)
  expect(nav.getAllByRole('button')).toHaveLength(1)
  expect(nav.getByRole('button', { name: 'Q1, Unanswered' })).toHaveAttribute(
    'aria-current',
    'step'
  )
  expect(nav.getByRole('status')).toHaveTextContent('Score 0/0')
  expect(screen.getAllByRole('radio')).toHaveLength(4)
  expect(screen.queryByText('Where did the clock go?')).toBeNull()
  expect(screen.queryByRole('button', { name: 'Show evidence' })).toBeNull()
  const article = screen.getByRole('article')
  expect(article.querySelector('mark')).toBeNull()
  scroll.mockClear()
  fireEvent.click(screen.getByRole('radio', { name: 'Keeping time for readers' }))
  fireEvent.click(submit)
  expect(await screen.findByText('尼尔需要赶公交。')).toBeVisible()
  expect(readingApi.answer).toHaveBeenCalledWith(articleId, 'quiz', 'q1', 0)
  expect(screen.getByText('Correct. The answer is “Keeping time for readers”.')).toBeVisible()
  expect(nav.getByRole('status')).toHaveTextContent('Score 1/1')
  expect(nav.getAllByRole('button')).toHaveLength(1)
  expect(scroll).not.toHaveBeenCalled()
  expect([...article.querySelectorAll('mark')].map(m => m.textContent)).toEqual([
    sentence,
    'Ada moved the clock',
  ])
  const firstMark = article.querySelector('mark')!
  expect(firstMark).not.toHaveFocus()
  const evidence = screen.getByRole('button', { name: 'Show evidence' })
  expect(evidence.closest('footer')).toContainElement(
    screen.getByRole('button', { name: 'Next question' })
  )
  fireEvent.click(evidence)
  expect(scroll).toHaveBeenCalledTimes(1)
  expect(scroll.mock.contexts[0]).toBe(firstMark)
  expect(scroll).toHaveBeenCalledWith({ block: 'center', behavior: 'smooth' })
  expect(firstMark).toHaveFocus()
  fireEvent.click(screen.getByRole('button', { name: 'Next question' }))
  expect(await screen.findByText('Where did the clock go?')).toBeVisible()
  expect(next).toHaveBeenCalledWith(articleId, 'quiz', 'q1')
  expect(nav.getAllByRole('button')).toHaveLength(2)
  scroll.mockClear()
  expect(nav.getByRole('status')).toHaveTextContent('Score 1/1')
  expect(screen.getAllByRole('radio')).toHaveLength(4)
  expect(article.querySelector('mark')).toBeNull()
  expect(screen.queryByText(quiz.questions[0].prompt)).toBeNull()
  fireEvent.click(screen.getByRole('radio', { name: 'The window' }))
  fireEvent.click(nav.getByRole('button', { name: 'Q1, Correct' }))
  expect(screen.getByText('尼尔需要赶公交。')).toBeVisible()
  expect(screen.getByRole('radio', { name: 'Keeping time for readers' })).toBeChecked()
  expect(screen.getByRole('radio', { name: 'Keeping time for readers' })).toBeDisabled()
  expect(screen.queryByRole('button', { name: 'Next question' })).toBeNull()
  expect(article.querySelector('mark')).toHaveTextContent(sentence)
  expect(scroll).not.toHaveBeenCalled()
  fireEvent.click(nav.getByRole('button', { name: 'Q2, Unanswered' }))
  expect(screen.getByRole('radio', { name: 'The window' })).toBeChecked()
  expect(article.querySelector('mark')).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Submit answer' }))
  expect(await screen.findByText('Incorrect. The correct answer is “The hall”.')).toBeVisible()
  expect(nav.getByRole('button', { name: 'Q2, Incorrect' })).toHaveAttribute('aria-current', 'step')
  expect(nav.getByRole('status')).toHaveTextContent('Score 1/2')
  expect(article.querySelector('mark')).toHaveTextContent(second)
  expect(scroll).not.toHaveBeenCalled()
  expect(nav.getAllByRole('button')).toHaveLength(2)
  expectSingleStream(section)
  fireEvent.click(screen.getByRole('button', { name: 'Next question' }))
  expect(await screen.findByRole('button', { name: 'Q3, Unanswered' })).toHaveAttribute(
    'aria-current',
    'step'
  )
  expect(next).toHaveBeenLastCalledWith(articleId, 'quiz', 'q2')
  expect(nav.getByRole('status')).toHaveTextContent('Score 1/2')
  expect(article.querySelector('mark')).toBeNull()
  fireEvent.click(screen.getByRole('radio', { name: 'She listens to others' }))
  fireEvent.click(screen.getByRole('button', { name: 'Submit answer' }))
  const card = await screen.findByRole('region', { name: "You've understood this article!" })
  expect(card).toHaveTextContent('Score 2/3')
  expect(card).toHaveTextContent(mastered.completion_summary!)
  expect(article.querySelector('mark')).toHaveTextContent('moved the clock')
  expect(screen.queryByRole('button', { name: 'Next question' })).toBeNull()
  expect(nav.getAllByRole('button')).toHaveLength(3)
  expect(generate).toHaveBeenCalledTimes(1)
  expectSingleStream(section)
})

it('restores the single stream from the article and reviews graded answers with no new calls', async () => {
  vi.mocked(readingApi.workspace).mockResolvedValue({ ...data, quiz: stepThree })
  const generate = vi.spyOn(readingApi, 'generate')
  const next = vi.spyOn(readingApi, 'next')
  render(<LanguageReadingWorkspace documentId={docId} articleId={articleId} />)
  const section = await screen.findByRole('region', { name: 'Reading comprehension' })
  const nav = expectSingleStream(section)
  expect(nav.getAllByRole('button')).toHaveLength(3)
  expect(nav.getByRole('button', { name: 'Q3, Unanswered' })).toHaveAttribute(
    'aria-current',
    'step'
  )
  const choice = screen.getByRole('radio', { name: 'She listens to others' })
  fireEvent.click(choice)
  fireEvent.click(nav.getByRole('button', { name: 'Q2, Incorrect' }))
  expect(screen.getByRole('radio', { name: 'The window' })).toBeChecked()
  expect(screen.getByText('Incorrect. The correct answer is “The hall”.')).toBeVisible()
  expect(screen.getByText('钟被移到了大厅。')).toBeVisible()
  expect(screen.getByRole('article').querySelector('mark')).toHaveTextContent(second)
  expect(scroll).not.toHaveBeenCalled()
  const back = screen.getByRole('button', { name: 'Back to current question' })
  expect(back.closest('footer')).toContainElement(
    screen.getByRole('button', { name: 'Show evidence' })
  )
  fireEvent.click(back)
  expect(screen.getByRole('article').querySelector('mark')).toBeNull()
  expect(screen.getByRole('radio', { name: 'She listens to others' })).toBeChecked()
  expect(generate).not.toHaveBeenCalled()
  expect(next).not.toHaveBeenCalled()
})

it('keeps the reviewed question visible if Next finishes during review', async () => {
  vi.mocked(readingApi.workspace).mockResolvedValue({ ...data, quiz: answeredTwo })
  let finish!: (quiz: ReadingQuiz) => void
  const request = vi.spyOn(readingApi, 'next').mockImplementation(
    () =>
      new Promise(resolve => {
        finish = resolve
      })
  )
  render(<LanguageReadingWorkspace documentId={docId} articleId={articleId} />)
  const section = await screen.findByRole('region', { name: 'Reading comprehension' })
  const nav = expectSingleStream(section)
  const next = screen.getByRole('button', { name: 'Next question' })
  fireEvent.click(next)
  fireEvent.click(next)
  fireEvent.click(nav.getByRole('button', { name: 'Q1, Correct' }))
  await act(async () => finish(stepThree))
  expect(request).toHaveBeenCalledTimes(1)
  expect(screen.getByText('尼尔需要赶公交。')).toBeVisible()
  fireEvent.click(nav.getByRole('button', { name: 'Q3, Unanswered' }))
  expect(screen.getByText(stepThree.questions[2].prompt)).toBeVisible()
})

it('keeps an answered step and its evidence available when the next request fails', async () => {
  vi.mocked(readingApi.workspace).mockResolvedValue({ ...data, quiz: graded })
  const next = vi
    .spyOn(readingApi, 'next')
    .mockRejectedValueOnce(new Error('Try again'))
    .mockResolvedValueOnce(stepTwo)
  render(<LanguageReadingWorkspace documentId={docId} articleId={articleId} />)
  expect((await screen.findByRole('article')).querySelector('mark')).toHaveTextContent(sentence)
  expect(scroll).not.toHaveBeenCalled()
  fireEvent.click(screen.getByRole('button', { name: 'Next question' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Try again')
  expect(screen.getByRole('radio', { name: 'Keeping time for readers' })).toBeChecked()
  expect(screen.getByRole('article').querySelector('mark')).toHaveTextContent(sentence)
  fireEvent.click(screen.getByRole('button', { name: 'Next question' }))
  expect(await screen.findByText('Where did the clock go?')).toBeVisible()
  expect(screen.queryByRole('alert')).toBeNull()
  expect(next).toHaveBeenCalledTimes(2)
})

it('restores completion and keeps review, highlighting and the final score available', async () => {
  vi.mocked(readingApi.workspace).mockResolvedValue({ ...data, quiz: mastered })
  const next = vi.spyOn(readingApi, 'next')
  render(<LanguageReadingWorkspace documentId={docId} articleId={articleId} />)
  const card = await screen.findByRole('region', { name: "You've understood this article!" })
  expect(card).toHaveTextContent(mastered.completion_summary!)
  expect(card).toHaveTextContent('Score 2/3')
  const article = screen.getByRole('article')
  expect(article.querySelector('mark')).toHaveTextContent('moved the clock')
  expect(screen.queryByRole('button', { name: 'Next question' })).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Q2, Incorrect' }))
  expect(screen.getByText('钟被移到了大厅。')).toBeVisible()
  expect(screen.getByRole('radio', { name: 'The window' })).toBeChecked()
  expect(article.querySelector('mark')).toHaveTextContent(second)
  expect(screen.queryByText(mastered.completion_summary!)).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Back to current question' }))
  expect(article.querySelector('mark')).toHaveTextContent('moved the clock')
  expect(screen.getByText(mastered.completion_summary!)).toBeVisible()
  expect(scroll).not.toHaveBeenCalled()
  expect(next).not.toHaveBeenCalled()
})

it('displays completion returned by the next decision without adding a step or moving focus', async () => {
  const pending = { ...mastered, completed: false, completion_summary: null, submitted_at: null }
  vi.mocked(readingApi.workspace).mockResolvedValue({ ...data, quiz: pending })
  vi.spyOn(readingApi, 'next').mockResolvedValueOnce(mastered)
  render(<LanguageReadingWorkspace documentId={docId} articleId={articleId} />)
  fireEvent.click(await screen.findByRole('button', { name: 'Next question' }))
  expect(await screen.findByText(mastered.completion_summary!)).toBeVisible()
  expect(screen.queryByRole('button', { name: 'Next question' })).toBeNull()
  expect(screen.queryByRole('button', { name: /Q4/ })).toBeNull()
  expect(screen.getByRole('article').querySelector('mark')).toHaveTextContent('moved the clock')
  expect(scroll).not.toHaveBeenCalled()
})

it('limits navigation to the first unanswered step even with extra queued data', async () => {
  const queued = { ...quiz, questions: stepThree.questions, total: 3 }
  vi.mocked(readingApi.workspace).mockResolvedValue({ ...data, quiz: queued })
  render(<LanguageReadingWorkspace documentId={docId} articleId={articleId} />)
  const nav = within(await screen.findByRole('navigation', { name: 'Question steps' }))
  expect(nav.getAllByRole('button')).toHaveLength(1)
  expect(nav.getByRole('button', { name: 'Q1, Unanswered' })).toHaveAttribute(
    'aria-current',
    'step'
  )
  expect(nav.getByRole('status')).toHaveTextContent('Score 0/0')
  expect(screen.queryByText(stepTwo.questions[1].prompt)).toBeNull()
  expect(screen.getByRole('article').querySelector('mark')).toBeNull()
})

it('keeps a slow response for the previous article out of the next one', async () => {
  let resolve!: (value: ReadingWorkspace) => void
  vi.mocked(readingApi.workspace)
    .mockImplementationOnce(
      () =>
        new Promise(done => {
          resolve = done
        })
    )
    .mockResolvedValueOnce({ ...data, article: { ...articles[1], content: 'A new passage.' } })
  const view = render(<LanguageReadingWorkspace documentId={docId} articleId={articleId} />)
  view.rerender(<LanguageReadingWorkspace documentId={docId} articleId="two" />)
  expect(await screen.findByRole('heading', { name: 'By the harbour' })).toBeVisible()
  await act(async () => resolve(data))
  expect(screen.queryByText(sentence)).toBeNull()
})

it('sends multipart uploads and scoped article requests through the shared API client', async () => {
  vi.restoreAllMocks()
  const fetcher = vi.fn().mockResolvedValue(new Response(JSON.stringify(data.document)))
  vi.stubGlobal('fetch', fetcher)
  const file = new File(['An article.'], 'article.txt')
  await readingApi.upload(file, 'Read carefully')
  const [url, init] = fetcher.mock.calls[0]
  expect(url).toBe('/api/language/reading/documents/upload?dt_workspace=')
  expect(init.credentials).toBe('include')
  expect(init.body.get('file')).toBe(file)
  expect(init.body.get('goal_prompt')).toBe('Read carefully')
  fetcher.mockResolvedValue(new Response('{}'))
  await readingApi.answer('a / b', 'quiz/id', 'q?1', 2)
  expect(fetcher.mock.lastCall![0]).toBe(
    '/api/language/reading/articles/a%20%2F%20b/quiz/quiz%2Fid/questions/q%3F1/answer?dt_workspace='
  )
  expect(JSON.parse(fetcher.mock.lastCall![1].body)).toEqual({ choice_index: 2 })
  fetcher.mockResolvedValue(new Response('{}'))
  await readingApi.next('a', 'quiz-id', 'q1')
  expect(fetcher.mock.lastCall![0]).toBe(
    '/api/language/reading/articles/a/quiz/quiz-id/next?dt_workspace='
  )
  expect(JSON.parse(fetcher.mock.lastCall![1].body)).toEqual({ after_question_id: 'q1' })
  fetcher.mockResolvedValue(new Response('{}'))
  await readingApi.chat('a / b', 'Why?', 'One phrase')
  expect(fetcher.mock.lastCall![0]).toBe(
    '/api/language/reading/articles/a%20%2F%20b/chat?dt_workspace='
  )
  expect(JSON.parse(fetcher.mock.lastCall![1].body)).toEqual({
    question: 'Why?',
    quoted_text: 'One phrase',
  })
  fetcher.mockResolvedValue(new Response(JSON.stringify({ ...data, quiz: graded })))
  expect(await readingApi.workspace(docId, articleId)).toEqual({ ...data, quiz: graded })
})

it('debounces drag changes, aborts obsolete requests and immediately reuses completed lookups', async () => {
  let finishOld!: (value: Awaited<ReturnType<typeof readingApi.translate>>) => void
  const word = { kind: 'word' as const, translation: '时钟', pos: '名词', note: '用于看时间。' }
  const mocked = vi
    .spyOn(readingApi, 'translate')
    .mockImplementationOnce(
      () =>
        new Promise(resolve => {
          finishOld = resolve
        })
    )
    .mockResolvedValue(word)
  render(<LanguageReadingWorkspace documentId={docId} articleId={articleId} />)
  const p = await screen.findByText(sentence)
  vi.useFakeTimers()
  try {
    select(p, 'Neil')
    await act(async () => {
      await vi.advanceTimersByTimeAsync(100)
    })
    select(p, 'relied')
    await act(async () => {
      await vi.advanceTimersByTimeAsync(274)
    })
    expect(mocked).not.toHaveBeenCalled()
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1)
    })
    const oldSignal = mocked.mock.calls[0][3]!
    select(p, 'clock')
    expect(oldSignal.aborted).toBe(true)
    await act(async () => {
      await vi.advanceTimersByTimeAsync(275)
    })
    await act(async () => finishOld({ ...word, translation: '过期译文' }))
    expect(screen.queryByText('过期译文')).toBeNull()
    expect(screen.getByText('时钟')).toBeVisible()
    fireEvent.keyDown(document, { key: 'Escape' })
    select(p, 'clock')
    expect(screen.getByText('时钟')).toBeVisible()
    expect(mocked).toHaveBeenCalledTimes(2)
  } finally {
    vi.useRealTimers()
  }
})

it('interleaves aligned paragraphs, coalesces rapid toggles and restores cached translations', async () => {
  const result = {
    paragraphs: [
      { index: 0, translation: '尼尔看钟赶车。' },
      { index: 1, translation: '艾达把钟移到大厅。' },
    ],
  }
  let finish!: (value: typeof result) => void
  const translateAll = vi.spyOn(readingApi, 'streamTranslation').mockImplementation(
    (_id, _first, receive) =>
      new Promise<void>(resolve => {
        finish = value => {
          receive({ ...value, status: 'done', total: 2 })
          resolve()
        }
      })
  )
  vi.spyOn(readingApi, 'translate').mockResolvedValue({
    kind: 'word',
    translation: '看钟',
    pos: '动词',
    note: '说明用途。',
  })
  vi.mocked(readingApi.workspace).mockResolvedValue({ ...data, quiz: graded })
  const view = render(<LanguageReadingWorkspace documentId={docId} articleId={articleId} />)
  const toggle = await screen.findByRole('button', { name: 'Bilingual' })
  fireEvent.click(toggle)
  fireEvent.click(toggle)
  fireEvent.click(toggle)
  await act(async () => finish(result))
  expect(translateAll).toHaveBeenCalledTimes(1)
  const article = screen.getByRole('article')
  expect([...article.querySelectorAll('p')].map(p => [p.lang, p.textContent])).toEqual([
    ['en', sentence],
    ['zh', result.paragraphs[0].translation],
    ['en', second],
    ['zh', result.paragraphs[1].translation],
  ])
  select(within(article).getByText(result.paragraphs[0].translation), '尼尔')
  expect(screen.queryByRole('region', { name: 'Selected text' })).toBeNull()
  select(within(article).getByText(sentence), 'clock')
  expect(await screen.findByText('看钟')).toBeVisible()
  fireEvent.click(screen.getByRole('button', { name: 'Ask AI' }))
  expect(screen.getByRole('blockquote')).toHaveTextContent('clock')
  const cross = document.createRange()
  const english = article.querySelectorAll('p[data-start]')
  cross.setStart(english[0].querySelector('mark')!.firstChild!, sentence.indexOf('catch'))
  cross.setEnd(english[1].querySelector('mark')!.firstChild!, 3)
  const native = window.getSelection()!
  native.removeAllRanges()
  native.addRange(cross)
  fireEvent.pointerUp(english[1])
  fireEvent.click(screen.getByRole('button', { name: 'Ask AI' }))
  expect(screen.getByRole('blockquote').textContent).toBe('catch his bus.\n\nAda')
  expect([...article.querySelectorAll('mark')].map(el => el.parentElement?.lang)).toEqual([
    'en',
    'en',
  ])
  fireEvent.click(toggle)
  expect(article.querySelector('p[lang="zh"]')).toBeNull()
  fireEvent.click(toggle)
  expect(within(article).getByText(result.paragraphs[0].translation)).toBeVisible()
  view.unmount()
  vi.mocked(readingApi.workspace).mockResolvedValue({ ...data, immersive_translation: result })
  render(<LanguageReadingWorkspace documentId={docId} articleId={articleId} />)
  fireEvent.click(await screen.findByRole('button', { name: 'Bilingual' }))
  expect(screen.getByText(result.paragraphs[1].translation)).toBeVisible()
  expect(translateAll).toHaveBeenCalledTimes(1)
})

it('retains chat drafts, quiz choices and the exact question when following evidence in close reading', async () => {
  vi.mocked(readingApi.workspace).mockResolvedValue({ ...data, quiz: stepTwo })
  render(<LanguageReadingWorkspace documentId={docId} articleId={articleId} />)
  fireEvent.click(await screen.findByRole('radio', { name: 'The window' }))
  await act(async () => fireEvent.click(screen.getByRole('button', { name: 'Chat' })))
  const draft = screen.getByRole('textbox')
  fireEvent.change(draft, { target: { value: 'Explain the clock' } })
  fireEvent.click(screen.getByRole('button', { name: 'Quiz' }))
  expect(screen.getByRole('radio', { name: 'The window' })).toBeChecked()
  expect(screen.getByRole('article').querySelector('mark')).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Q1, Correct' }))
  fireEvent.click(screen.getByRole('button', { name: 'Close reading' }))
  fireEvent.click(screen.getByRole('button', { name: 'Show evidence' }))
  expect(screen.getByRole('article').querySelector('mark')).toHaveFocus()
  fireEvent.click(screen.getByRole('button', { name: 'Ask AI' }))
  expect(screen.getByRole('textbox')).toHaveValue('Explain the clock')
  expect(screen.getByRole('blockquote')).toHaveTextContent(sentence)
  fireEvent.click(screen.getByRole('button', { name: 'Back to Q1' }))
  expect(screen.getByText(quiz.questions[0].prompt)).toHaveFocus()
  fireEvent.click(screen.getByRole('button', { name: 'Back to current question' }))
  expect(screen.queryByRole('button', { name: 'Show evidence' })).toBeNull()
  expect(screen.getByRole('article').querySelector('mark')).toBeNull()
  expect(screen.getByRole('radio', { name: 'The window' })).toBeChecked()
  fireEvent.click(screen.getByRole('button', { name: 'Close side panel' }))
  expect(screen.queryByRole('region', { name: 'Reading comprehension' })).toBeNull()
})

it('analyzes on demand, uses the original sentence, preserves annotations, and respects editable targets', async () => {
  const analysis = vi.spyOn(readingApi, 'analyzeSentence').mockResolvedValue({
    translation: '艾达把钟移到了大厅。',
    structure: '主语是艾达。',
    parts: [
      { text: 'Ada', role: 'subject', explanation: '动作的发出者' },
      { text: 'moved the clock into the hall.', role: 'verb', explanation: '描述把钟移走的动作' },
    ],
  })
  const translate = vi.spyOn(readingApi, 'translate')
  const first = '🌿 ' + sentence
  vi.mocked(readingApi.workspace).mockResolvedValue({
    ...data,
    article: { ...data.article, content: first + '\n\n' + second },
  })
  render(<LanguageReadingWorkspace documentId={docId} articleId={articleId} />)
  fireEvent.click(await screen.findByRole('button', { name: 'Close reading' }))
  fireEvent.keyDown(window, { key: 'ArrowRight' })
  expect(screen.getByRole('button', { name: second })).toHaveAttribute('aria-current', 'step')
  expect(analysis).not.toHaveBeenCalled()
  fireEvent.click(screen.getByRole('button', { name: 'Analyze sentence' }))
  expect(await screen.findByText('主语是艾达。')).toBeVisible()
  expect(analysis).toHaveBeenCalledWith(
    articleId,
    Array.from(first).length + 2,
    second,
    false,
    expect.any(AbortSignal)
  )
  expect(screen.getByText('动作的发出者')).toBeVisible()
  expect(screen.getByRole('article').querySelector('[data-start][aria-current]')).toHaveTextContent(
    second
  )
  fireEvent.click(screen.getByRole('button', { name: 'Translate sentence' }))
  expect(screen.getByText('艾达把钟移到了大厅。')).toBeVisible()
  expect(translate).not.toHaveBeenCalled()
  fireEvent.click(screen.getByRole('button', { name: 'Previous sentence' }))
  fireEvent.click(screen.getByRole('button', { name: 'Next sentence' }))
  fireEvent.click(screen.getByRole('button', { name: 'Analyze sentence' }))
  expect(analysis).toHaveBeenCalledTimes(1)
  fireEvent.click(screen.getByRole('button', { name: 'Ask AI' }))
  fireEvent.keyDown(screen.getByRole('textbox'), { key: 'ArrowLeft' })
  expect(screen.getByRole('button', { name: 'Next sentence' })).toBeDisabled()
  fireEvent.keyDown(window, { key: 'Escape' })
  expect(screen.getByRole('button', { name: 'Close reading' })).toHaveAttribute(
    'aria-pressed',
    'false'
  )
  expect(screen.getByText(first)).toBeVisible()
})

it('uses the same sentence for word selection and close reading, and only dismisses the selection on Escape', async () => {
  const first = 'Dr. Lee paid $2.50.'
  vi.mocked(readingApi.workspace).mockResolvedValue({
    ...data,
    article: { ...data.article, content: first + ' ' + second },
  })
  const translate = vi.spyOn(readingApi, 'translate').mockResolvedValue({
    kind: 'word',
    translation: '支付了',
    pos: '动词',
    note: 'pay 的过去式。',
  })
  render(<LanguageReadingWorkspace documentId={docId} articleId={articleId} />)
  const closeReading = await screen.findByRole('button', { name: 'Close reading' })
  fireEvent.click(closeReading)
  const current = screen.getByRole('button', { name: first })
  select(current, 'paid')
  expect(await screen.findByText('支付了')).toBeVisible()
  expect(translate).toHaveBeenCalledWith(articleId, 'paid', first, expect.any(AbortSignal))
  fireEvent.keyDown(current, { key: 'Escape' })
  expect(screen.queryByRole('region', { name: 'Selected text' })).toBeNull()
  expect(closeReading).toHaveAttribute('aria-pressed', 'true')
  fireEvent.keyDown(current, { key: 'Escape' })
  expect(closeReading).toHaveAttribute('aria-pressed', 'false')
})

it('reports a sentence translation failure and retries the same sentence without requesting analysis', async () => {
  const translate = vi
    .spyOn(readingApi, 'translate')
    .mockRejectedValueOnce(new Error('unavailable'))
    .mockResolvedValueOnce({
      kind: 'sentence',
      translation: '尼尔看了看钟。',
      note: '',
    })
  const analyze = vi.spyOn(readingApi, 'analyzeSentence')
  render(<LanguageReadingWorkspace documentId={docId} articleId={articleId} />)
  fireEvent.click(await screen.findByRole('button', { name: 'Close reading' }))
  fireEvent.click(screen.getByRole('button', { name: 'Translate sentence' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Couldn’t translate this sentence.')
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
  expect(await screen.findByText('尼尔看了看钟。')).toBeVisible()
  expect(translate).toHaveBeenCalledTimes(2)
  expect(translate).toHaveBeenLastCalledWith(articleId, sentence, sentence, expect.any(AbortSignal))
  expect(analyze).not.toHaveBeenCalled()
})

it('attaches to a running translation, cancels only its job and resumes with cached rows', async () => {
  const saved = { index: 1, translation: '艾达移动了钟。' }
  const partial = { job_id: 'live', status: 'running' as const, paragraphs: [saved], total: 2 }
  vi.mocked(readingApi.workspace).mockResolvedValue({ ...data, translation_progress: partial })
  const streaming = vi
    .spyOn(readingApi, 'streamTranslation')
    .mockImplementation(
      (_article, _first, _receive, signal) =>
        new Promise<void>(resolve => signal.addEventListener('abort', () => resolve()))
    )
  const cancel = vi
    .spyOn(readingApi, 'cancelTranslation')
    .mockResolvedValue({ ...partial, status: 'cancelled' })
  render(<LanguageReadingWorkspace documentId={docId} articleId={articleId} />)
  expect(await screen.findByText(saved.translation)).toBeVisible()
  expect(streaming.mock.calls[0][1]).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Bilingual' }))
  expect(screen.queryByText(saved.translation)).toBeNull()
  expect(cancel).not.toHaveBeenCalled()
  fireEvent.click(screen.getByRole('button', { name: 'Cancel translation' }))
  const resume = await screen.findByRole('button', { name: 'Resume translation' })
  expect(cancel).toHaveBeenCalledWith(articleId, 'live')
  expect(streaming.mock.calls[0][3].aborted).toBe(true)
  fireEvent.click(resume)
  expect(streaming.mock.calls[1][1]).toBe(0)
  act(() =>
    streaming.mock.calls[0][2]({ ...partial, paragraphs: [{ index: 1, translation: 'stale' }] })
  )
  expect(screen.queryByText('stale')).toBeNull()
  act(() =>
    streaming.mock.calls[1][2]({
      total: 2,
      status: 'done',
      paragraphs: [{ index: 0, translation: '尼尔看钟。' }],
    })
  )
  expect(screen.getByText('尼尔看钟。')).toBeVisible()
  expect(screen.getByText(saved.translation)).toBeVisible()
  expect(screen.queryByRole('button', { name: 'Cancel translation' })).toBeNull()
})

it('never mounts denied assistance or initiates a model call from restricted reading', async () => {
  vi.mocked(readingApi.workspace).mockResolvedValue({
    ...data,
    analysis_allowed: false,
    translation_allowed: false,
    quiz_allowed: false,
  })
  const translate = vi.spyOn(readingApi, 'translate')
  render(<LanguageReadingWorkspace documentId={docId} articleId={articleId} />)
  const first = await screen.findByText(sentence)
  select(first, 'clock')
  expect(screen.queryByRole('region', { name: 'Selected text' })).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Close reading' }))
  for (const name of ['Analyze sentence', 'Translate sentence', 'Bilingual', 'Quiz']) {
    expect(screen.queryByRole('button', { name })).toBeNull()
  }
  expect(translate).not.toHaveBeenCalled()
})
