import { BookOpen } from 'lucide-react'
import { LANGUAGE_READING_HOME } from '@/lib/learning-routes'

export const LANGUAGE_READING_ENTRY = {
  href: LANGUAGE_READING_HOME,
  title: 'languageLearning.reading',
  icon: BookOpen,
  accent: 'bg-emerald-500/10 text-emerald-700 dark:text-emerald-400',
} as const
