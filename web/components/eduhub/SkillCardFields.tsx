'use client'

import { useTranslation } from 'react-i18next'
import { inputClass, selectClass, selectOptionClass } from '@/components/settings/shared'
import {
  SKILL_TRACKS,
  summaryLanguage,
  type SkillCard,
  type SkillCardSuggestion,
} from '@/lib/skill-share-api'
import { Field } from '@/shared/ui/Field'

const LICENSES = ['MIT', 'Apache-2.0', 'CC-BY-4.0']
const area = `${inputClass} min-h-20 resize-y`

/** The entry while it is being written: tags are one line, and nothing is required yet. */
export interface CardDraft {
  name: string
  nameZh: string
  summary: string
  localSummary: string
  category: string
  tags: string
  license: string
}
export const emptyCard = (license: string): CardDraft => ({
  name: '',
  nameZh: '',
  summary: '',
  localSummary: '',
  category: '',
  tags: '',
  license: license || LICENSES[0],
})

/** The suggestion fills what is still empty; what the author wrote meanwhile stays. */
export const withSuggestion = (
  card: CardDraft,
  suggestion: SkillCardSuggestion,
  language: string
): CardDraft => ({
  ...card,
  name: card.name || (suggestion.name ?? ''),
  nameZh: card.nameZh || (suggestion.name_zh ?? ''),
  summary: card.summary || (suggestion.summary ?? ''),
  localSummary: card.localSummary || (suggestion.summaries?.[summaryLanguage(language)] ?? ''),
  category: card.category || (suggestion.category ?? ''),
  tags: card.tags || (suggestion.tags ?? []).join(', '),
})

export const cardIsComplete = (card: CardDraft) =>
  Boolean(card.name.trim() && card.summary.trim() && card.category)

export const cardToSend = (card: CardDraft, language: string): SkillCard => ({
  name: card.name,
  name_zh: card.nameZh,
  summary: card.summary,
  summaries: card.localSummary.trim() ? { [summaryLanguage(language)]: card.localSummary } : {},
  category: card.category as SkillCard['category'],
  tags: card.tags
    .split(/[,，、;；]/)
    .map(tag => tag.trim().slice(0, 32))
    .filter(Boolean)
    .slice(0, 8),
  license: card.license,
})

export function SkillCardFields({
  card,
  change,
  language,
}: {
  card: CardDraft
  change: (patch: Partial<CardDraft>) => void
  language: string
}) {
  const { t } = useTranslation()
  const licenses = LICENSES.includes(card.license) ? LICENSES : [card.license, ...LICENSES]
  return (
    <>
      <Field label={t('eduhub.share.name')}>
        <input
          className={inputClass}
          value={card.name}
          maxLength={80}
          onChange={event => change({ name: event.target.value })}
        />
      </Field>
      {language.startsWith('zh') && (
        <Field label={t('eduhub.share.nameZh')}>
          <input
            className={inputClass}
            value={card.nameZh}
            maxLength={80}
            onChange={event => change({ nameZh: event.target.value })}
          />
        </Field>
      )}
      <Field label={t('eduhub.share.summary')}>
        <textarea
          className={area}
          value={card.summary}
          maxLength={600}
          onChange={event => change({ summary: event.target.value })}
        />
      </Field>
      {summaryLanguage(language) && (
        <Field label={t('eduhub.share.localSummary')}>
          <textarea
            className={area}
            value={card.localSummary}
            maxLength={600}
            onChange={event => change({ localSummary: event.target.value })}
          />
        </Field>
      )}
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label={t('eduhub.share.category')}>
          <select
            className={selectClass}
            value={card.category}
            onChange={event => change({ category: event.target.value })}
          >
            <option value="" disabled className={selectOptionClass}>
              {t('eduhub.share.choose')}
            </option>
            {SKILL_TRACKS.map(track => (
              <option key={track} value={track} className={selectOptionClass}>
                {t(`eduhub.share.tracks.${track}`)}
              </option>
            ))}
          </select>
        </Field>
        <Field label={t('eduhub.share.license')}>
          <select
            className={selectClass}
            value={card.license}
            onChange={event => change({ license: event.target.value })}
          >
            {licenses.map(license => (
              <option key={license} value={license} className={selectOptionClass}>
                {license}
              </option>
            ))}
          </select>
        </Field>
      </div>
      <Field label={t('eduhub.share.tags')} hint={t('eduhub.share.tagsHint')}>
        <input
          className={inputClass}
          value={card.tags}
          maxLength={270}
          onChange={event => change({ tags: event.target.value })}
        />
      </Field>
    </>
  )
}
