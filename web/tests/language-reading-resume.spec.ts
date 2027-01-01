import { afterEach, expect, it, vi } from 'vitest'
import { readingApi, type TranslationProgress } from '@/lib/language-reading-api'
import {
  splitPassage,
  resumeArticle,
  readingStatus,
} from '@/components/language/reading/readingText'
import { locateParagraph, restoreParagraph } from '@/components/language/reading/useReadingPosition'

afterEach(() => {
  vi.unstubAllGlobals()
})

it('keeps source offsets through quotes, abbreviations, decimals, repeated sentences and emoji', () => {
  const text = '🌿 Dr. Lee paid $2.50. “Who came?”  Only Ada.\n\nOnly Ada.'
  const { paragraphs, sentences } = splitPassage(text)
  expect(sentences.map(s => s.text)).toEqual([
    '🌿 Dr. Lee paid $2.50.',
    '“Who came?”',
    'Only Ada.',
    'Only Ada.',
  ])
  expect(paragraphs).toHaveLength(2)
  for (const s of sentences) expect(text.slice(s.start, s.start + s.text.length)).toBe(s.text)
  expect(sentences[3].start).toBeGreaterThan(sentences[2].start)
})

it('ignores hard-wrapped book lines while retaining the original source spans', () => {
  const first = '🌿 The writers, who had\nalways agreed, disagreed\non this one point.'
  const last = 'Dr. Lee\nreplied.'
  const text = first + '\nWho knew?\n\n' + last
  const { paragraphs, sentences } = splitPassage(text)
  expect(paragraphs.map(p => p.items.length)).toEqual([2, 1])
  expect(sentences.map(s => s.text)).toEqual([first, 'Who knew?', last])
  for (const s of sentences) expect(text.slice(s.start, s.start + s.text.length)).toBe(s.text)
})

it('resumes a material at its last opened article with independent mastery', () => {
  const first = {
    document_id: 'd',
    article_id: 'a',
    article_index: 0,
    created_at: 1,
    word_count: 40,
    title: 'First',
    quiz_status: 'mastered' as const,
  }
  const second = {
    ...first,
    article_id: 'b',
    article_index: 1,
    title: 'Second',
    last_read_at: 90,
    quiz_status: null,
  }
  const doc = {
    document_id: 'd',
    filename: 'd.txt',
    title: 'Material',
    source_type: 'upload' as const,
    created_at: 1,
    updated_at: 1,
    goal_prompt: '',
    articles: [first, second],
    mastered_count: 1,
    resume_article_id: 'b',
  }
  expect(resumeArticle(doc)).toBe(second)
  expect(readingStatus(second)).toBe('englishReading.readingNow')
  expect(readingStatus(first)).toBe('englishReading.mastered')
  expect(resumeArticle({ ...doc, resume_article_id: 'missing' })).toBe(first)
})

it('restores a location by original paragraph after the column reflows, with a relative fallback', () => {
  const view = document.createElement('div')
  Object.defineProperties(view, { scrollHeight: { value: 1100 }, clientHeight: { value: 300 } })
  view.getBoundingClientRect = () => new DOMRect(0, 100, 450, 300)
  let size = 200
  for (let i = 0; i < 4; i++) {
    const p = document.createElement('div')
    p.dataset.paragraph = String(i)
    p.getBoundingClientRect = () => new DOMRect(0, 116 + i * size - view.scrollTop, 450, size)
    view.appendChild(p)
  }
  view.scrollTop = 300
  const location = locateParagraph(view)
  expect(location).toEqual({ paragraph_index: 1, fraction: 0.5, progress: 0.375 })
  size = 270
  restoreParagraph(view, location)
  expect(view.scrollTop).toBe(405)
  restoreParagraph(view, { ...location, paragraph_index: 99 })
  expect(view.scrollTop).toBe(300)
  restoreParagraph(view, { ...location, progress: 1 })
  expect(view.scrollTop).toBe(800)
  restoreParagraph(view, { ...location, progress: 0 })
  expect(view.scrollTop).toBe(0)
})

it('sends the original workspace when a navigation flush saves a position', async () => {
  const fetcher = vi.fn().mockResolvedValue(new Response(null, { status: 204 }))
  vi.stubGlobal('fetch', fetcher)
  await readingApi.savePosition(
    'a / b',
    { paragraph_index: 1, fraction: 0.2, progress: 0.5 },
    'school'
  )
  const [url, options] = fetcher.mock.calls[0]
  expect(url).toBe('/api/language/reading/articles/a%20%2F%20b/position?dt_workspace=school')
  expect(options).toMatchObject({ keepalive: true, method: 'PUT' })
  expect(JSON.parse(options.body).fraction).toBe(0.2)
})

it('parses split Unicode SSE frames and treats a missing terminal event as interrupted', async () => {
  const lines = [
    { status: 'running', job_id: 'job', total: 1, paragraphs: [] },
    { status: 'done', total: 1, paragraphs: [{ index: 0, translation: '长度不限。' }] },
  ]
  const bytes = new TextEncoder().encode(
    ': ping\r\n\r\n' + lines.map(event => 'data: ' + JSON.stringify(event)).join('\r\n\r\n')
  )
  const reply = new Response(
    new ReadableStream({
      start(controller) {
        for (let i = 0; i < bytes.length; i += 2) controller.enqueue(bytes.slice(i, i + 2))
        controller.close()
      },
    })
  )
  const fetcher = vi
    .fn()
    .mockResolvedValueOnce(reply)
    .mockResolvedValueOnce(new Response('data: ' + JSON.stringify(lines[0]) + '\n\n'))
  vi.stubGlobal('fetch', fetcher)
  const seen: TranslationProgress[] = []
  const signal = new AbortController().signal
  await readingApi.streamTranslation('doc-1', 0, event => seen.push(event), signal)
  expect(seen).toEqual(lines)
  expect(fetcher.mock.calls[0][1].method).toBe('POST')
  expect(JSON.parse(fetcher.mock.calls[0][1].body)).toEqual({ first_paragraph: 0 })
  await expect(readingApi.streamTranslation('doc-1', null, vi.fn(), signal)).rejects.toThrow(
    'interrupted'
  )
  expect(fetcher.mock.calls[1][1].method).toBeUndefined()
})
