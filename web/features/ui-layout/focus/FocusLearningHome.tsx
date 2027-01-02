'use client'

import { useRouter } from 'next/navigation'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { LearningEmptyState, LearningErrorState, LearningShell, LearningSkeleton } from '@/components/learning/LearningShell'
import { LEARNING_SURFACES, learningSurface } from '@/components/learning/surfaces'
import { usePageCustomization } from '@/context/PageCustomizationContext'
import { useAuthStatus } from '@/hooks/useAuthStatus'
import { useLearningIndex } from '@/hooks/useLearningIndex'
import { useModules } from '@/hooks/useModules'
import { allLearningActivity } from '@/lib/learning-dashboard'
import { navigateTask } from '@/lib/workspace-scope'
import { FocusCreateMenu, FocusList, FocusSearch } from './FocusList'
import { FocusResumeCards } from './FocusResumeCards'
import { learningToResume } from './resume'
import { useDueReviews } from './useDueReviews'

const PAGE = 20

/** The ways to learn this account may start, minus the ones it chose to hide. */
function useCreateChoices() {
  const { t } = useTranslation()
  const router = useRouter()
  const { learningPolicy } = useAuthStatus()
  const inventory = useModules()
  const { value } = usePageCustomization()
  return LEARNING_SURFACES.filter(
    surface =>
      inventory.available(surface.href) &&
      !value.learning.hidden_features.includes(surface.kind) &&
      (!learningPolicy ||
        learningPolicy.allowedSurfaces.includes(
          surface.kind === 'mastery' || surface.kind === 'practice' ? 'chat' : surface.kind
        ))
  ).map(surface => ({
    key: surface.kind,
    label: t(surface.title),
    description: t(surface.description),
    icon: surface.icon,
    onSelect: () => navigateTask(`${surface.href}?create=1`, router.push),
  }))
}

/** `/learning`: go on with something first, then everything there is, newest first. */
export function FocusLearningHome() {
  const { t } = useTranslation()
  const { sources, failed, loading, retry } = useLearningIndex()
  const practice = useDueReviews()
  const choices = useCreateChoices()
  const [query, setQuery] = useState('')
  const [limit, setLimit] = useState(PAGE)
  const all = allLearningActivity(sources)
  const needle = query.trim().toLocaleLowerCase()
  const rows = needle
    ? all.filter(item =>
        `${item.title} ${t(learningSurface(item.kind).title)} ${item.folders?.map(folder => folder.name).join(', ') ?? ''}`
          .toLocaleLowerCase()
          .includes(needle)
      )
    : all
  return (
    <LearningShell
      back={false}
      title={t('navigation.learning')}
      subtitle={t('navigation.learningDescription')}
      action={<FocusCreateMenu label={t('New')} choices={choices} />}
    >
      {failed.length > 0 && (
        <LearningErrorState
          message={t('Some learning activity could not be loaded: {{sources}}.', {
            sources: LEARNING_SURFACES.filter(surface => failed.includes(surface.kind))
              .map(surface => t(surface.title))
              .join(t('source list separator')),
          })}
          onRetry={retry}
        />
      )}
      {loading ? (
        <LearningSkeleton count={4} />
      ) : all.length ? (
        <>
          <FocusResumeCards resume={learningToResume(all)} practice={practice} />
          <div className="dt-focus-list-head">
            <h2>{t('navigation.learningRecords')}</h2>
            <FocusSearch
              value={query}
              label={t('navigation.searchLearning')}
              onChange={value => {
                setQuery(value)
                setLimit(PAGE)
              }}
            />
          </div>
          {rows.length ? (
            <FocusList
              items={rows.slice(0, limit).map(item => {
                const surface = learningSurface(item.kind)
                return {
                  key: item.key,
                  href: item.href,
                  title: item.title,
                  icon: surface.icon,
                  detail: [
                    t(surface.title),
                    item.count ? t('navigation.practiceQuestions', { count: item.count }) : '',
                    item.folders?.map(folder => folder.name).join(', ') ?? '',
                  ]
                    .filter(Boolean)
                    .join(' · '),
                  progress: item.progress,
                  updatedAt: item.updatedAt,
                }
              })}
            />
          ) : (
            <p className="dt-focus-none">{t('navigation.noResults')}</p>
          )}
          {rows.length > limit && (
            <button type="button" className="dt-focus-more" onClick={() => setLimit(value => value + PAGE)}>
              {t('Show more')}
            </button>
          )}
        </>
      ) : (
        !failed.length && (
          <LearningEmptyState
            title={t('Your next learning journey starts here')}
            description={t('Choose a book, a topic, a collection or a video to begin.')}
            action={
              <div className="dt-focus-starts">
                {choices.map(choice => (
                  <button key={choice.key} type="button" onClick={choice.onSelect}>
                    <choice.icon size={18} strokeWidth={1.6} aria-hidden />
                    <span>{choice.label}</span>
                  </button>
                ))}
              </div>
            }
          />
        )
      )}
    </LearningShell>
  )
}
