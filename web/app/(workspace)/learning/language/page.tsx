'use client'

import Link from 'next/link'
import { ArrowLeft, ArrowUpRight, BookOpen, Headphones, Mic, PenLine } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { pageActionClass } from '@/components/layout/FeaturePage'
import { LearningShell } from '@/components/learning/LearningShell'
import { LANGUAGE_LEARNING } from '@/components/learning/surfaces'
import { LANGUAGE_HOME } from '@/lib/learning-routes'

const modules = [
  {
    href: `${LANGUAGE_HOME}/listening`,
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
  {
    href: `${LANGUAGE_HOME}/reading`,
    title: 'languageLearning.reading',
    icon: BookOpen,
    accent: 'bg-emerald-500/10 text-emerald-700 dark:text-emerald-400',
  },
  {
    href: `${LANGUAGE_HOME}/writing`,
    title: 'languageLearning.writing',
    icon: PenLine,
    accent: 'bg-amber-500/10 text-amber-700 dark:text-amber-400',
  },
] as const

export default function LanguageLearningPage() {
  const { t } = useTranslation()
  return (
    <LearningShell
      title={t(LANGUAGE_LEARNING.title)}
      subtitle={t('languageLearning.chooseSkill')}
      icon={LANGUAGE_LEARNING.icon}
      back={false}
      action={
        <Link href="/learning/new" className={pageActionClass('secondary')}>
          <ArrowLeft size={14} aria-hidden />
          {t('navigation.createLearning')}
        </Link>
      }
    >
      <ul className="grid grid-cols-1 gap-4 sm:grid-cols-2">
        {modules.map(({ href, title, icon: Icon, accent }) => (
          <li key={href}>
            <Link
              href={href}
              prefetch={false}
              className="group flex h-full items-center gap-4 rounded-2xl border border-border bg-card p-5 text-card-foreground shadow-sm transition-[border-color,box-shadow] hover:border-primary/30 hover:shadow-md focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-ring"
            >
              <span className={`inline-flex h-11 w-11 shrink-0 items-center justify-center rounded-xl ${accent}`}>
                <Icon size={23} strokeWidth={1.6} aria-hidden />
              </span>
              <span className="min-w-0 flex-1 text-base font-semibold">{t(title)}</span>
              <ArrowUpRight
                size={18}
                aria-hidden
                className="shrink-0 text-muted-foreground transition-colors group-hover:text-foreground"
              />
            </Link>
          </li>
        ))}
      </ul>
    </LearningShell>
  )
}
