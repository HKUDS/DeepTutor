import type { ReadingArticle, ReadingDocument } from '@/lib/language-reading-api'

export function resumeArticle(doc: ReadingDocument) {
  return doc.articles.find(a => a.article_id === doc.resume_article_id) ?? doc.articles[0]
}

export function readingStatus(article: ReadingArticle) {
  if (article.quiz_status === 'mastered') return 'englishReading.mastered'
  if (article.quiz_status === 'in_progress') return 'englishReading.inQuiz'
  return article.last_read_at ? 'englishReading.readingNow' : 'englishReading.notStarted'
}

export type Sentence = {
  index: number
  paragraph: number
  start: number
  text: string
}

export type Evidence = {
  start: number
  end: number
  number: number
}

const abbreviations = /(?:\b(?:Mr|Mrs|Ms|Dr|Prof|Rev|Sr|Jr|St|Fig|e\.g|i\.e)|\b[A-Z])\.$/u

/** Keep UTF-16 offsets into the exact source. The model never supplies boundaries. */
export function splitPassage(content: string) {
  const splitter =
    typeof Intl.Segmenter === 'function'
      ? new Intl.Segmenter('en', { granularity: 'sentence' })
      : null
  const sentences: Sentence[] = []
  let offset = 0
  const paragraphs = content.split('\n\n').map((text, paragraph) => {
    const start = offset
    offset += text.length + 2
    const items: Sentence[] = []
    // Plain-text books and PDFs often wrap each printed line. Segment a
    // same-length view so a soft wrap never shifts the original offsets.
    const continuous = text.replace(/[\r\n\u2028]/gu, ' ')
    const boundaries = splitter
      ? Array.from(splitter.segment(continuous), s => s.index + s.segment.length)
      : Array.from(continuous.matchAll(/[.?!]+["”’']*(?=\s|$)/gu), m => m.index! + m[0].length)
    let cursor = 0
    for (const end of [...boundaries, text.length]) {
      if (end <= cursor) continue
      const raw = text.slice(cursor, end)
      const value = raw.trim()
      if (value && end < text.length && abbreviations.test(value)) continue
      if (value) {
        const item = {
          index: sentences.length,
          paragraph,
          start: start + cursor + raw.indexOf(value),
          text: value,
        }
        items.push(item)
        sentences.push(item)
      }
      cursor = end
    }
    return { text, start, items }
  })
  return { paragraphs, sentences }
}

export type Passage = ReturnType<typeof splitPassage>
