import {
  BookOpen,
  BookText,
  ClipboardCheck,
  Headphones,
  Languages,
  Mic,
  PenLine,
  Route,
  type LucideIcon,
} from 'lucide-react'
import { LANGUAGE_READING_ENTRY } from './language-reading-entry'
import type { LearningKind } from '@/lib/learning-dashboard'
import {
  BOOKS_HOME,
  LANGUAGE_HOME,
  LISTENING_HOME,
  MASTERY_HOME,
  PRACTICE_HOME,
  READING_HOME,
} from '@/lib/learning-routes'

export interface LearningSurface {
  kind: LearningKind | "practice"
  href: string
  /** Product copy — every field here is a translation key, never rendered raw. */
  title: string
  /** The one line that fits on a card. */
  description: string
  /** What the surface actually does, for someone who has never opened it. */
  intro: string
  /** Three capabilities, each true of the shipped feature. */
  highlights: readonly [string, string, string]
  /** Plural key for how much the learner already has here. */
  unit: string
  icon: LucideIcon
  /**
   * Identity hue. Per-surface colour is confined to the icon tile: everything
   * else on the card is theme tokens, so four surfaces read as one page.
   */
  accent: string
}

export const LEARNING_SURFACES: readonly LearningSurface[] = [
  {
    kind: 'books',
    href: BOOKS_HOME,
    title: 'Books',
    description: 'Generate, browse and study your AI-authored books.',
    intro:
      'Name a subject and DeepTutor writes you a book on it — a spine of chapters first, then each page written out in full.',
    highlights: [
      'Edit the chapter spine before a word is written',
      'Pages carry figures, timelines, quizzes and flash cards',
      'Your place is kept, and the tutor reads along with you',
    ],
    unit: '{{count}} books',
    icon: BookOpen,
    accent: 'bg-amber-500/10 text-amber-600 dark:text-amber-400',
  },
  {
    kind: 'mastery',
    href: MASTERY_HOME,
    title: 'Mastery Path',
    description: 'Learn through a living mastery map',
    intro:
      'Say what you want to master. You and the tutor settle the outline together, and it becomes a map of knowledge points to work through.',
    highlights: [
      'The outline is agreed in conversation before study begins',
      'Each knowledge point tracks its own mastery',
      'Reviews fall due on their own schedule',
    ],
    unit: '{{count}} paths',
    icon: Route,
    accent: 'bg-emerald-500/10 text-emerald-600 dark:text-emerald-400',
  },
  {
    kind: 'practice',
    href: PRACTICE_HOME,
    title: 'Practice',
    description: 'Your question bank, mistakes and daily reviews.',
    intro: 'Bring questions from every learning activity together, import your own, and build lasting recall through daily practice.',
    highlights: [
      'Questions from chat, books and mastery paths collect automatically',
      'Import your own questions from spreadsheets',
      'Mistakes return when they are due for review',
    ],
    unit: '{{count}} questions',
    icon: ClipboardCheck,
    accent: 'bg-sky-500/10 text-sky-600 dark:text-sky-400',
  },
  {
    kind: 'reading',
    href: READING_HOME,
    title: 'Immersive Reading',
    description: 'Read your materials with a tutor by your side.',
    intro:
      'Bring in PDFs, EPUBs, web pages, video or audio and read them here. Select any passage to ask about it.',
    highlights: [
      'Documents, web pages, video and audio in one library',
      'Answers name the place in the text they came from',
      'Highlights, notes and word explanations stay beside the text',
    ],
    unit: '{{count}} collections',
    icon: BookText,
    accent: 'bg-sky-500/10 text-sky-600 dark:text-sky-400',
  },

] as const

export const LANGUAGE_READING_SURFACE = {
  ...LANGUAGE_READING_ENTRY,
  kind: 'languageReading',
  title: 'englishReading.title',
} as const

export const WRITING_RECORD_SURFACE = {
  kind: 'writing',
  href: '/learning/language/writing',
  title: 'languageWriting.recordTitle',
  icon: PenLine,
} as const

export const learningSurface = (kind: LearningKind) =>
  kind === 'languageReading' ? LANGUAGE_READING_SURFACE
    : kind === 'writing' ? WRITING_RECORD_SURFACE
    : LEARNING_SURFACES.find(surface => surface.kind === (kind === 'watching' ? 'reading' : kind))!

export const LANGUAGE_LEARNING = {
  kind: 'language',
  href: LANGUAGE_HOME,
  title: 'navigation.languageLearning',
  description: 'navigation.languageLearningDescription',
  icon: Languages,
  accent: 'bg-violet-500/10 text-violet-600 dark:text-violet-400',
} as const

export const LANGUAGE_MODULES = [
  {
    href: LISTENING_HOME,
    title: 'languageLearning.listening',
    icon: Headphones,
    accent: 'bg-sky-500/10 text-sky-700 dark:text-sky-400',
  },
  {
    href: `${LANGUAGE_HOME}/speaking`,
    title: 'languageLearning.speaking',
    icon: Mic,
    accent: 'bg-violet-500/10 text-violet-700 dark:text-violet-400',
  },
  LANGUAGE_READING_ENTRY,
  {
    href: `${LANGUAGE_HOME}/writing`,
    title: 'languageLearning.writing',
    icon: PenLine,
    accent: 'bg-amber-500/10 text-amber-700 dark:text-amber-400',
  },
] as const

export const NEW_LEARNING_OPTIONS = [...LEARNING_SURFACES, LANGUAGE_LEARNING] as const

type LearningOptionKind = (typeof NEW_LEARNING_OPTIONS)[number]['kind']

const POLICY_SURFACE_BY_KIND: Partial<Record<LearningOptionKind, string>> = {
  mastery: 'chat',
  practice: 'chat',
  language: 'learning',
}

export function learningOptionAllowed(
  kind: LearningOptionKind,
  allowedSurfaces?: readonly string[] | null
): boolean {
  return !allowedSurfaces || allowedSurfaces.includes(POLICY_SURFACE_BY_KIND[kind] ?? kind)
}
