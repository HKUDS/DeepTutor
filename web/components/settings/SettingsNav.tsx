'use client'

import { useEffect, useRef, useState } from 'react'
import Link from 'next/link'
import { usePathname, useRouter } from 'next/navigation'
import { Search, X } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import Tooltip from '@/shared/ui/Tooltip'
import { useSettingsAccess } from '@/features/settings/navigation/SettingsAccessProvider'
import { settingsAnchorHref, type SettingsLeaf } from '@/features/settings/navigation/settings-nav'
import {
  SETTINGS_PAGE_GROUPS,
  settingsPageFamily,
  settingsPageIcon,
  settingsPageLabel,
  visibleSettingsPages,
} from '@/features/settings/navigation/settings-pages'

export default function SettingsNav({ onNavigate }: { onNavigate?: () => void }) {
  const { t, i18n } = useTranslation()
  // Fixed translators keep search bilingual (English + Chinese) regardless of
  // the active locale; rendering stays on t() with the active locale only.
  const tEn = i18n.getFixedT('en')
  const tZh = i18n.getFixedT('zh')
  const pathname = usePathname()
  const router = useRouter()
  const access = useSettingsAccess()
  const pages = visibleSettingsPages(access)
  const [query, setQuery] = useState('')
  const listRef = useRef<HTMLDivElement>(null)
  const [moreBelow, setMoreBelow] = useState(false)
  const needle = query.trim().toLocaleLowerCase()
  const currentKey = pathname.split('/')[2] || 'general'
  const currentFamily = settingsPageFamily(currentKey)
  const resolveKeys = (keys: string[]): SettingsLeaf[] =>
    keys.flatMap(key => {
      // If the family representative is restricted, use its first visible member.
      const page = settingsPageFamily(key)
        .map(member => pages.find(item => item.key === member))
        .find(Boolean)
      return page ? [page] : []
    })

  // The rail carries more sections than a 820px card can show (Search plus
  // five groups runs past the viewport), so the list scrolls. Without a cue the
  // last visible row is simply cut in half and reads as broken layout; the fade
  // only appears while there is actually more to scroll to, and disappears at
  // the end so the final row stays fully legible.
  useEffect(() => {
    const el = listRef.current
    if (!el) return
    const update = () =>
      setMoreBelow(el.scrollHeight - el.clientHeight - el.scrollTop > 8)
    update()
    el.addEventListener('scroll', update, { passive: true })
    const observer =
      typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(update)
    observer?.observe(el)
    return () => {
      el.removeEventListener('scroll', update)
      observer?.disconnect()
    }
  }, [needle])
  const matches = pages.filter(page => {
    const navLabel = settingsPageLabel(page.key, page.label)
    return [
      page.label,
      t(page.label),
      tEn(page.label),
      tZh(page.label),
      page.blurb,
      t(page.blurb),
      tEn(page.blurb),
      tZh(page.blurb),
      navLabel,
      t(navLabel),
      tEn(navLabel),
      tZh(navLabel),
      page.key,
      page.key === 'quick-setup' || page.key === 'llm'
        ? '快速配置 接入 添加模型 添加服务 供应商 提供方 API Key token base url 密钥 凭据 地址 DeepSeek 通义百炼 智谱 Kimi 豆包 硅基流动'
        : '',
    ]
      .join(' ')
      .toLocaleLowerCase()
      .includes(needle)
  })
  const groups = needle
    ? [{ label: 'Search results', pages: matches }]
    : SETTINGS_PAGE_GROUPS.map(group => ({
        label: group.label,
        pages: resolveKeys(group.keys),
      }))

  const renderPageLink = (page: SettingsLeaf) => {
    const Icon = needle ? page.icon : settingsPageIcon(page.key, page.icon)
    const active = needle ? page.key === currentKey : currentFamily.includes(page.key)
    const href = settingsAnchorHref(page.key)
    return (
      <Tooltip key={page.key} label={t(page.blurb)} as="div" side="right">
        <Link
          href={href}
          prefetch={false}
          scroll={false}
          onClick={onNavigate}
          onPointerEnter={() => router.prefetch(href)}
          onFocus={() => router.prefetch(href)}
          aria-current={active ? 'page' : undefined}
          data-tour={`tour-nav-${page.key}`}
          className={`flex min-h-8 items-center gap-2.5 rounded-lg px-2.5 py-1.5 text-[13px] leading-5 outline-none transition-colors focus-visible:ring-2 focus-visible:ring-[var(--ring)] ${active ? 'bg-[var(--accent)] font-medium text-[var(--foreground)]' : 'text-[color-mix(in_srgb,var(--foreground)_84%,var(--muted-foreground))] hover:bg-accent/60 hover:text-[var(--foreground)]'}`}
        >
          <Icon size={15} strokeWidth={1.65} className="shrink-0" />
          <span className="truncate">{t(needle ? page.label : settingsPageLabel(page.key, page.label))}</span>
        </Link>
      </Tooltip>
    )
  }

  return (
    <nav aria-label={t('Settings sections')} className="flex min-h-0 flex-1 flex-col">
      <div className="relative mx-2.5 mb-1.5">
        <Search
          size={13.5}
          strokeWidth={1.7}
          className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-[var(--muted-foreground)]"
        />
        <input
          aria-label={t('Search settings')}
          placeholder={t('Search settings')}
          value={query}
          onChange={event => setQuery(event.target.value)}
          className="h-8 w-full rounded-full bg-[color-mix(in_srgb,var(--muted)_72%,var(--background))] py-1.5 pl-8 pr-7 text-[12.5px] ring-1 ring-inset ring-[color-mix(in_srgb,var(--foreground)_5%,transparent)] outline-none placeholder:text-muted-foreground/70 focus:bg-[var(--background)] focus:ring-[var(--ring)]"
        />
        {query && (
          <button
            type="button"
            aria-label={t('Clear')}
            onClick={() => setQuery('')}
            className="absolute right-1.5 top-1/2 -translate-y-1/2 rounded p-0.5 text-[var(--muted-foreground)] transition-colors hover:text-[var(--foreground)]"
          >
            <X size={13.5} />
          </button>
        )}
      </div>
      <div className="relative min-h-0 flex-1">
        <div ref={listRef} className="h-full overflow-y-auto px-2.5 pb-6">
          {groups
            .filter(group => group.pages.length)
            .map((group, idx) => (
              <div key={group.label} className={idx === 0 ? 'pt-1.5' : 'pt-3.5'}>
                <p className="px-2.5 pb-1 text-[11.5px] font-medium text-muted-foreground">
                  {t(group.label)}
                </p>
                <div className="space-y-px">{group.pages.map(renderPageLink)}</div>
              </div>
            ))}
          {needle && !matches.length && (
            <p className="px-2.5 py-5 text-[13px] text-[var(--muted-foreground)]">
              {t('No settings match “{{query}}”.', { query: query.trim() })}
            </p>
          )}
        </div>
        {moreBelow && (
          <div
            aria-hidden
            className="pointer-events-none absolute inset-x-0 bottom-0 h-8 bg-gradient-to-t from-[color-mix(in_srgb,var(--muted)_18%,var(--background))] to-transparent"
          />
        )}
      </div>
    </nav>
  )
}
