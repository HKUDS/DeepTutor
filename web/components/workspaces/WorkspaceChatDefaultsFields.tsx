'use client'

import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { nativeSelectClass } from '@/components/settings/shared'
import { getChatConsult, type ConsultOptions } from '@/lib/chat-consult'
import { listPersonas } from '@/lib/personas-api'
import type { WorkspaceChatDefaults, WorkspaceResources } from '@/lib/workspaces-api'

export function WorkspaceChatDefaultsFields({ value, onChange, resources }: {
  value: WorkspaceChatDefaults
  onChange: (next: WorkspaceChatDefaults) => void
  resources?: WorkspaceResources
}) {
  const { t } = useTranslation()
  const [choices, setChoices] = useState<{ options: ConsultOptions; personas: string[] } | null>(null)
  const [failed, setFailed] = useState(false)
  useEffect(() => {
    let cancelled = false
    void Promise.all([getChatConsult(), listPersonas()]).then(([options, personas]) => {
      if (!cancelled) setChoices({ options, personas: personas.map(item => item.name) })
    }).catch(() => { if (!cancelled) setFailed(true) })
    return () => { cancelled = true }
  }, [])

  if (failed) return <p role="alert">{t('Failed to load settings')}</p>
  if (!choices) return <p aria-busy="true">{t('Loading...')}</p>
  const { options, personas } = choices
  const [min, max] = options.bounds
  const allowed = resources?.knowledge_bases
  const agents = Object.entries(options.agents).filter(([ref]) => !allowed || allowed.includes(ref))
  const partner = value.consult?.consult_partner_id
  const agent = value.consult?.knowledge_bases?.[0]
  const target = !value.consult ? '' : partner ? `partner:${partner}` : agent ?? 'none'
  const unavailable = partner ? !Object.hasOwn(options.partners, partner) :
    agent && !agents.some(([ref]) => ref === agent)
  const inherit = <option value="">{t('workspaceDefaults.inherit')}</option>
  const update = (patch: WorkspaceChatDefaults) => {
    const next = { ...value, ...patch }
    for (const key of Object.keys(next) as (keyof WorkspaceChatDefaults)[]) {
      if (next[key] === undefined) delete next[key]
    }
    onChange(next)
  }

  return (
    <fieldset className="mt-2 grid min-w-0 gap-3 sm:grid-cols-3">
      <p className="text-xs text-[var(--muted-foreground)] sm:col-span-3">{t('workspaceDefaults.hint')}</p>
      <label className="min-w-0 text-sm">{t('Persona')}
        <select className={nativeSelectClass} value={value.persona === '' ? ':none' : value.persona ?? ''}
          onChange={event => update({ persona: event.target.value === ':none' ? '' : event.target.value || undefined })}>
          {inherit}
          <option value=":none">{t('Default')}</option>
          {value.persona && !personas.includes(value.persona) && <option disabled value={value.persona}>{t('Unavailable')}</option>}
          {personas.map(name => <option key={name} value={name}>{name}</option>)}
        </select>
      </label>
      <label className="min-w-0 text-sm">{t('consult.target')}
        <select className={nativeSelectClass} value={target} onChange={({ target: { value: id } }) => {
          if (!id) update({ consult: undefined })
          else if (id === 'none') update({ consult: {} })
          else if (id.startsWith('partner:')) update({ consult: { consult_partner_id: id.slice(8) } })
          else update({ consult: { knowledge_bases: [id] } })
        }}>
          {inherit}
          <option value="none">{t('workspaceDefaults.noAgent')}</option>
          {unavailable && <option value={target} disabled>{t('Unavailable')}</option>}
          <optgroup label={t('Ask subagent')}>
            {agents.map(([ref, name]) => <option key={ref} value={ref}>{name}</option>)}
          </optgroup>
          <optgroup label={t('Ask partner')}>
            {Object.entries(options.partners).map(([id, name]) => <option key={id} value={`partner:${id}`}>{name}</option>)}
          </optgroup>
        </select>
      </label>
      <label className="min-w-0 text-sm">{t('Max rounds DeepTutor may ask')}
        <select className={nativeSelectClass} value={value.subagent_consult_budget ?? ''}
          onChange={event => update({ subagent_consult_budget: Number(event.target.value) || undefined })}>
          {inherit}
          {Array.from({ length: max - min + 1 }, (_, i) => <option key={i} value={i + min}>{i + min}</option>)}
        </select>
      </label>
    </fieldset>
  )
}
