'use client'

import { useEffect, useState } from 'react'
import Link from 'next/link'
import { Check, FileText } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { MaterialGlyph } from '@/components/reading/library/shared'
import { SettingSection, SettingsPageHeader } from '@/components/settings/shared'
import {
  listLearningRecords,
  type LearningRecords,
  type ReadingActivityRecord,
} from '@/lib/learning-records-api'
import { readingCollectionRoute } from '@/lib/learning-routes'
import { listReadingLibraryMaterials, type ReadingLibraryMaterial } from '@/lib/reading-workspace-api'
import { formatRelativeTime } from '@/lib/relative-time'

const RECENT_ACTIVITY_LIMIT = 10

/** What each built-in reading extension did; plugins fall back to their own action id. */
const ACTIVITY_LABELS: Record<string, string> = {
  'guided_learning:guide': 'Suggest what to explore next',
  'quiz:start': 'Reading questions',
  'read_aloud:read': 'Read aloud',
  'translation:translate_en': 'Translate to English',
  'translation:translate_zh': 'Translate to Chinese',
  'vocabulary:explain': 'Explain vocabulary',
}

function percent(value: number): number {
  return Math.min(100, Math.max(0, Math.round(value * 100)))
}

export default function LearningProgressSettingsSection() {
  const { t, i18n } = useTranslation()
  const [records, setRecords] = useState<LearningRecords | null>(null)
  const [materials, setMaterials] = useState<Record<string, ReadingLibraryMaterial>>({})
  const [failed, setFailed] = useState(false)
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    let current = true
    listLearningRecords()
      .then(value => {
        if (current) setRecords(value)
      })
      .catch(() => {
        if (current) setFailed(true)
      })
    listReadingLibraryMaterials()
      .then(({ materials: rows }) => {
        if (current) setMaterials(Object.fromEntries(rows.map(row => [row.material_id, row])))
      })
      .catch(() => {
        // Progress remains usable if the library catalogue is unavailable.
      })
    return () => {
      current = false
    }
  }, [attempt])

  const progress = [...(records?.progress ?? [])].sort((a, b) => b.updated_at - a.updated_at)
  const activities = [...(records?.activities ?? [])]
    .sort((a, b) => b.created_at - a.created_at)
    .slice(0, RECENT_ACTIVITY_LIMIT)
  const completed = progress.filter(row => percent(row.furthest_percentage) === 100).length
  const notStarted = progress.filter(row => percent(row.furthest_percentage) === 0).length

  const titleOf = (id: string) => materials[id]?.title || id
  const activityLabel = (record: ReadingActivityRecord) => {
    const label = ACTIVITY_LABELS[`${record.extension_id}:${record.action}`]
    return label ? t(label) : record.action
  }
  // Only a PDF's locator is a page the reader would recognise.
  const pageOf = (id: string, locator: number) => {
    const material = materials[id]
    if (material?.render_mode !== 'pdf') return ''
    return material.unit_count
      ? t('Page {{page}} of {{pages}}', { page: locator, pages: material.unit_count })
      : t('Page {{page}}', { page: locator })
  }

  return (
    <div>
      <SettingsPageHeader
        title={t('Learning progress')}
        description={t('Review your own reading and learning activity.')}
      />
      {failed ? (
        <div
          role="alert"
          className="flex items-center justify-between gap-3 rounded-lg bg-[color-mix(in_srgb,var(--destructive)_6%,transparent)] px-3 py-2 text-[12.5px] text-[var(--destructive)]"
        >
          {t('Unable to load learning progress')}
          <button
            type="button"
            onClick={() => {
              setFailed(false)
              setAttempt(value => value + 1)
            }}
            className="rounded px-2 py-1 font-medium outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)]"
          >
            {t('Retry')}
          </button>
        </div>
      ) : records === null ? (
        <p role="status" className="py-16 text-center text-[13px] text-[var(--muted-foreground)]">
          {t('Loading progress')}
        </p>
      ) : !progress.length && !activities.length ? (
        <p className="py-16 text-center text-[13px] text-[var(--muted-foreground)]">
          {t('No learning activity yet')}
        </p>
      ) : (
        <>
          <dl className="mb-6 mt-5 grid grid-cols-2 gap-x-6 gap-y-5 sm:grid-cols-4">
            {[
              [t('Materials'), progress.length],
              [t('Completed'), completed],
              [t('In progress'), progress.length - completed - notStarted],
              [t('Not started'), notStarted],
            ].map(([label, value]) => (
              <div key={label}>
                <dt className="mb-1.5 text-xs text-[var(--muted-foreground)]">{label}</dt>
                <dd className="text-xl font-semibold tracking-tight tabular-nums">{value}</dd>
              </div>
            ))}
          </dl>

          <SettingSection title={t('Reading progress')}>
            {!progress.length ? (
              <p className="pb-4 pt-2 text-[12.5px] text-[var(--muted-foreground)]">
                {t('No reading progress yet')}
              </p>
            ) : (
              <ul className="divide-y divide-[color-mix(in_srgb,var(--border)_50%,transparent)] pb-1">
                {progress.map(record => {
                  const material = materials[record.material_id]
                  const collection = material?.collections?.[0]
                  const value = percent(record.furthest_percentage)
                  const title = titleOf(record.material_id)
                  return (
                    <li key={record.material_id} className="flex items-center gap-3 py-3">
                      <span className="shrink-0 text-[var(--muted-foreground)]">
                        {material ? <MaterialGlyph material={material} size={15} /> : <FileText size={15} />}
                      </span>
                      <div className="min-w-0 flex-1">
                        {collection ? (
                          <Link
                            href={readingCollectionRoute(
                              collection.workspace_id,
                              material.content_workspace_id ?? '',
                            )}
                            className="block truncate rounded text-[13px] font-medium outline-none hover:underline focus-visible:ring-2 focus-visible:ring-[var(--ring)]"
                          >
                            {title}
                          </Link>
                        ) : (
                          <span className="block truncate text-[13px] font-medium">{title}</span>
                        )}
                        <span className="mt-0.5 block truncate text-[12px] text-[var(--muted-foreground)]">
                          {[
                            value > 0 && pageOf(record.material_id, record.furthest_locator),
                            formatRelativeTime(record.updated_at, i18n.language),
                          ]
                            .filter(Boolean)
                            .join(' · ')}
                        </span>
                      </div>
                      <div
                        className="h-1 w-16 shrink-0 overflow-hidden rounded-full bg-[var(--border)] sm:w-28"
                        role="progressbar"
                        aria-valuemin={0}
                        aria-valuemax={100}
                        aria-valuenow={value}
                        aria-label={`${t('Furthest reading progress')}: ${title}`}
                      >
                        <div
                          className="h-full rounded-full bg-[var(--primary)]"
                          style={{ width: `${value}%` }}
                        />
                      </div>
                      <span className="flex w-10 shrink-0 justify-end text-[12px] tabular-nums text-[var(--muted-foreground)]">
                        {value === 100 ? (
                          <Check
                            size={15}
                            role="img"
                            aria-label={t('Completed')}
                            className="text-[var(--primary)]"
                          />
                        ) : (
                          `${value}%`
                        )}
                      </span>
                    </li>
                  )
                })}
              </ul>
            )}
          </SettingSection>

          <SettingSection title={t('Recent learning actions')}>
            {!activities.length ? (
              <p className="pb-4 pt-2 text-[12.5px] text-[var(--muted-foreground)]">
                {t('No learning actions yet')}
              </p>
            ) : (
              <ul className="divide-y divide-[color-mix(in_srgb,var(--border)_50%,transparent)] pb-1">
                {activities.map(record => (
                  <li key={record.activity_id} className="flex items-center justify-between gap-4 py-3">
                    <div className="min-w-0">
                      <span className="block truncate text-[13px] font-medium">{activityLabel(record)}</span>
                      <span className="mt-0.5 block truncate text-[12px] text-[var(--muted-foreground)]">
                        {[titleOf(record.material_id), pageOf(record.material_id, record.locator)]
                          .filter(Boolean)
                          .join(' · ')}
                      </span>
                    </div>
                    <span className="shrink-0 text-[12px] text-[var(--muted-foreground)]">
                      {formatRelativeTime(record.created_at, i18n.language)}
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </SettingSection>
        </>
      )}
    </div>
  )
}
