import { apiFetch, asJsonOrThrow } from '@/lib/api'
import { scopedUrl } from '@/lib/workspace-scope'
import type { components } from '@/contracts/generated/api'

type Schemas = components['schemas']
export type ReadingDocument = Schemas['LanguageDocument']
export type ReadingWorkspace = Schemas['ArticleWorkspace']
export type ReadingTranslation = Schemas['TranslationResult']
export type ReadingQuiz = Schemas['QuizRecord']
export type ReadingMessage = Schemas['ChatMessage']
export type LibraryMaterial = Schemas['LibraryReadingMaterial']
export type ParagraphTranslations = Schemas['ImmersiveTranslation']
export type ReadingPosition = Schemas['ReadingPosition']
export type SentenceAnalysis = Schemas['SentenceAnalysis']
export type TranslationProgress = Schemas['ArticleTranslationProgress']
export type ReadingArticle = Schemas['ArticleSummary']

export function notifyReadingChanged() {
  window.dispatchEvent(new Event('language-reading:changed'))
}

const base = '/api/language/reading'
const documentPath = (id: string) => base + '/documents/' + encodeURIComponent(id)
const articlePath = (id: string) => base + '/articles/' + encodeURIComponent(id)

async function json<T>(url: string, init?: RequestInit): Promise<T> {
  return asJsonOrThrow(await apiFetch(url, init))
}

function body(value: unknown, method = 'POST'): RequestInit {
  return { method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(value) }
}

/** Each SSE data line contains only complete, persisted paragraphs. */
async function readTranslationStream(
  response: Response,
  receive: (event: TranslationProgress) => void
) {
  if (!response.ok) await asJsonOrThrow(response)
  if (!response.body) throw new Error('Missing translation stream')
  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  try {
    for (;;) {
      const { value, done } = await reader.read()
      buffer += decoder.decode(value, { stream: !done })
      const lines = buffer.split('\n')
      buffer = done ? '' : (lines.pop() ?? '')
      for (const line of lines) {
        if (!line.startsWith('data:')) continue
        const event = JSON.parse(line.slice(5)) as TranslationProgress
        receive(event)
        if (event.status !== 'running') return
      }
      if (done) throw new Error('Translation stream interrupted')
    }
  } finally {
    await reader.cancel().catch(() => {})
  }
}

export const readingApi = {
  documents: (signal?: AbortSignal) => json<ReadingDocument[]>(base + '/documents', { signal }),
  upload(file: File, goal: string) {
    const form = new FormData()
    form.set('file', file)
    form.set('goal_prompt', goal)
    return json<ReadingDocument>(base + '/documents/upload', { method: 'POST', body: form })
  },
  async remove(id: string) {
    const response = await apiFetch(documentPath(id), { method: 'DELETE' })
    if (!response.ok) await asJsonOrThrow(response)
  },
  importUrl: (url: string, goal: string) =>
    json<ReadingDocument>(base + '/documents/url', body({ url, goal_prompt: goal })),
  importText: (title: string, text: string, goal: string) =>
    json<ReadingDocument>(base + '/documents/text', body({ title, text, goal_prompt: goal })),
  library: (signal?: AbortSignal) =>
    json<LibraryMaterial[]>(base + '/library/materials', { signal }),
  importLibrary: (materialId: string, goal: string) =>
    json<ReadingDocument>(
      base + '/documents/library',
      body({ material_id: materialId, goal_prompt: goal })
    ),
  updateGoal: (id: string, goal: string) =>
    json<ReadingDocument>(documentPath(id), body({ goal_prompt: goal }, 'PATCH')),
  workspace: (id: string, article: string, signal?: AbortSignal) =>
    json<ReadingWorkspace>(documentPath(id) + '/articles/' + encodeURIComponent(article), {
      signal,
    }),
  async savePosition(id: string, position: ReadingPosition, workspaceId: string) {
    const response = await apiFetch(scopedUrl(articlePath(id) + '/position', workspaceId), {
      ...body(position, 'PUT'),
      keepalive: true,
    })
    if (!response.ok) await asJsonOrThrow(response)
  },
  analyzeSentence: (
    id: string,
    start: number,
    sentence: string,
    force: boolean,
    signal: AbortSignal
  ) =>
    json<SentenceAnalysis>(articlePath(id) + '/sentence-analysis', {
      ...body({ start, sentence, force }),
      signal,
    }),
  async streamTranslation(
    id: string,
    firstParagraph: number | null,
    receive: (event: TranslationProgress) => void,
    signal: AbortSignal
  ) {
    const response = await apiFetch(articlePath(id) + '/immersive-translation/stream', {
      ...(firstParagraph == null ? {} : body({ first_paragraph: firstParagraph })),
      cache: 'no-store',
      signal,
    })
    await readTranslationStream(response, receive)
  },
  cancelTranslation: (id: string, jobId: string) =>
    json<TranslationProgress>(
      articlePath(id) + '/immersive-translation/' + encodeURIComponent(jobId) + '/cancel',
      { method: 'POST' }
    ),
  translate: (id: string, selection: string, sentence: string, signal?: AbortSignal) =>
    json<ReadingTranslation>(articlePath(id) + '/translate', {
      ...body({ selection, context_sentence: sentence }),
      signal,
    }),
  immersiveTranslation: (id: string) =>
    json<ParagraphTranslations>(articlePath(id) + '/immersive-translation', { method: 'POST' }),
  generate: (id: string) =>
    json<ReadingQuiz>(articlePath(id) + '/quiz/generate', { method: 'POST' }),
  answer: (id: string, quiz: string, question: string, choice: number) =>
    json<ReadingQuiz>(
      articlePath(id) +
        '/quiz/' +
        encodeURIComponent(quiz) +
        '/questions/' +
        encodeURIComponent(question) +
        '/answer',
      body({ choice_index: choice })
    ),
  next: (id: string, quiz: string, afterQuestion: string) =>
    json<ReadingQuiz>(
      articlePath(id) + '/quiz/' + encodeURIComponent(quiz) + '/next',
      body({ after_question_id: afterQuestion })
    ),
  chat: (id: string, question: string, quote: string | null) =>
    json<ReadingMessage[]>(articlePath(id) + '/chat', body({ question, quoted_text: quote })),
}
