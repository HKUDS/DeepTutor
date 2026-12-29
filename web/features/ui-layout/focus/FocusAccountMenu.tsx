'use client'

import Link from 'next/link'
import { useRouter } from 'next/navigation'
import { useEffect, useId, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import {
  ArrowUpRight,
  Check,
  ChevronLeft,
  ChevronRight,
  CircleHelp,
  Globe,
  Info,
  LogOut,
  MessageSquare,
  PanelsTopLeft,
  Puzzle,
  Settings,
  ShieldCheck,
  SlidersHorizontal,
  SunMoon,
  UserRound,
  type LucideIcon,
} from 'lucide-react'
import { UserAvatar } from '@/components/UserAvatar'
import { FeedbackDialog } from '@/components/feedback/FeedbackDialog'
import { useSidebarDrawer } from '@/components/layout/AppShell'
import type { PageSection } from '@/components/sidebar/page-sections'
import { useAppShell } from '@/context/AppShellContext'
import { NEW_ISSUE_URL } from '@/lib/feedback-api'
import {
  nextLanguagePatch,
  readStoredResponseLanguage,
  writeStoredResponseLanguage,
} from '@/context/app-shell-storage'
import { applyExtensionPayload } from '@/lib/settings-extensions'
import { isPageCovered } from '@/lib/page-cover'
import { matchesShortcut, shortcutKeys, SHORTCUTS } from '@/lib/shortcuts'
import { APP_LANGUAGES } from '@/i18n/languages'
import { accountRoleLabelKey } from '@/lib/account-role'
import { logout } from '@/lib/auth'
import {
  applyThemeToDocument,
  getStoredThemePreference,
  resolveTheme,
  setTheme,
  type ThemePreference,
} from '@/lib/theme'
import { UI_LAYOUTS, writeStoredUiLayout } from '@/lib/ui-layout'
import { useMenuPopover } from '@/shared/ui/useMenuPopover'
import Tooltip from '@/shared/ui/Tooltip'
import { FocusProfileEditor, LocalAvatar } from './FocusProfileEditor'
import { syncProfile, useFocusProfile } from './useFocusProfile'

const themes = [
  ['system', 'System'],
  ['snow', 'Default'],
  ['light', 'Cream'],
  ['dark', 'Dark'],
  ['glass', 'Glass'],
] as const
const extensions = new Set(['/space/skills', '/space/mcp', '/space/cli-apps', '/agents'])
type Panel = 'main' | 'personal' | 'apps' | 'help' | 'theme' | 'language' | 'layout'

function ThemeChoices({ choose }: { choose: (theme: ThemePreference) => void }) {
  const { t } = useTranslation()
  const selected = getStoredThemePreference() ?? 'system'
  const restore = () => applyThemeToDocument(resolveTheme(getStoredThemePreference()))
  useEffect(() => restore, [])
  return themes.map(([id, label]) => (
    <button
      key={id}
      role="menuitemradio"
      aria-checked={id === selected}
      className="dt-menu-item"
      onPointerEnter={event => {
        if (event.pointerType === 'mouse') applyThemeToDocument(resolveTheme(id))
      }}
      onPointerLeave={restore}
      onClick={() => choose(id)}
    >
      <span className="dt-profile-swatch" data-palette={id} />
      {t(label)}
      {id === selected && <Check className="ml-auto" />}
    </button>
  ))
}

// The tags are the only sign of where the visit began: a local install has no referrer to send.
const STUDIO_URL =
  'https://deeptutor.studio/?utm_source=deeptutor-oss&utm_medium=app&utm_content=account-menu'

export function FocusAccountMenu({
  collapsed,
  personal,
}: {
  collapsed: boolean
  personal?: PageSection
}) {
  const { t } = useTranslation()
  const { language, setLanguage } = useAppShell()
  const drawer = useSidebarDrawer()
  const router = useRouter()
  const { local, profile, account, name } = useFocusProfile()
  useEffect(() => {
    if (local) void syncProfile()
  }, [local])
  const [open, setOpen] = useState(false)
  const [editing, setEditing] = useState(false)
  const [reporting, setReporting] = useState(false)
  const [saving, setSaving] = useState(false)
  const [failed, setFailed] = useState(false)
  const [panel, setPanel] = useState<Panel>('main')
  const root = useMenuPopover<HTMLDivElement>(open, setOpen)
  const trigger = useRef<HTMLButtonElement>(null)
  const menu = useRef<HTMLDivElement>(null)
  const menuId = useId()
  const label = name || (local ? t('profileMenu.local') : t('My profile'))
  const role = account?.role
  const roleLabel =
    role === 'admin'
      ? t('Administrator')
      : t(accountRoleLabelKey(role === 'teacher' || role === 'student' ? role : 'user'))
  const titles = {
    main: label,
    personal: t('navigation.personalization'),
    apps: t('profileMenu.apps'),
    help: t('profileMenu.help'),
    theme: t('Appearance'),
    language: t('Language'),
    layout: t('Interface layout'),
  }
  const canPersonalize = local || account ? personal : undefined
  const apps = canPersonalize?.pages.filter(page => extensions.has(page.href)) ?? []
  const preferences = canPersonalize?.pages.filter(page => !extensions.has(page.href)) ?? []
  const theme = getStoredThemePreference() ?? 'system'
  const done = () => {
    setOpen(false)
    trigger.current?.focus()
  }
  const navigate = () => {
    setOpen(false)
    drawer?.close()
  }

  useEffect(() => {
    if (!open || !menu.current) return
    const el = menu.current
    el.scrollTop = 0
    const chosen = el.querySelector<HTMLElement>('[aria-checked="true"]')
    const first = el.querySelector<HTMLElement>('[role^="menuitem"]')
    const target = chosen ?? first
    target?.focus()
  }, [panel, open])

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (
        editing ||
        reporting ||
        isPageCovered() ||
        event.defaultPrevented ||
        !matchesShortcut(event, SHORTCUTS.settings)
      )
        return
      event.preventDefault()
      setOpen(false)
      drawer?.close()
      router.push('/settings')
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [drawer, editing, reporting, router])

  async function savePreference(
    patch: { theme: ThemePreference } | ReturnType<typeof nextLanguagePatch>
  ) {
    if (saving) return
    setSaving(true)
    setFailed(false)
    try {
      await applyExtensionPayload('ui', patch)
      if ('theme' in patch) setTheme(patch.theme)
      else {
        if (patch.response_language) writeStoredResponseLanguage(patch.response_language)
        setLanguage(patch.language)
      }
      setOpen(false)
      if (root.current?.contains(document.activeElement)) trigger.current?.focus()
    } catch {
      applyThemeToDocument(resolveTheme(getStoredThemePreference()))
      setFailed(true)
    } finally {
      setSaving(false)
    }
  }

  const avatar = (size: number) =>
    account ? (
      <UserAvatar
        username={label}
        userId={account.user_id}
        avatar={account.avatar}
        role={account.role}
        size={size}
        suppressTitle
      />
    ) : (
      <LocalAvatar name={name} image={profile.image} size={size} />
    )

  const link = (Icon: LucideIcon, text: string, href: string) => (
    <Link
      key={href}
      role="menuitem"
      prefetch={false}
      href={href}
      className="dt-menu-item"
      onClick={navigate}
    >
      <Icon />
      {text}
      {href === '/settings' && (
        <span aria-hidden className="ml-auto text-[12px] text-muted-foreground">
          {shortcutKeys(SHORTCUTS.settings).join(' ')}
        </span>
      )}
    </Link>
  )
  const external = (Icon: LucideIcon, text: string, href: string) => (
    <a
      role="menuitem"
      className="dt-menu-item"
      href={href}
      target="_blank"
      rel="noopener noreferrer"
      onClick={done}
    >
      <Icon />
      {text}
      <ArrowUpRight className="dt-profile-end ml-auto" />
    </a>
  )
  const choice = (key: Exclude<Panel, 'main'>, Icon: LucideIcon, value?: string) => (
    <button
      type="button"
      role="menuitem"
      className="dt-menu-item"
      aria-label={value ? `${titles[key]} ${value}` : titles[key]}
      onClick={() => setPanel(key)}
      onKeyDown={event => {
        if (event.key === 'ArrowRight') setPanel(key)
      }}
    >
      <Icon />
      <span>{titles[key]}</span>
      <span className="ml-auto truncate text-[12px] text-muted-foreground">{value}</span>
      <ChevronRight className="dt-profile-end" />
    </button>
  )
  const parent: Panel = panel === 'layout' ? 'help' : 'main'
  const divider = <div role="separator" className="dt-menu-divider" />
  return (
    <div
      ref={root}
      className="dt-profile"
      onBlur={event => {
        if (event.relatedTarget && !event.currentTarget.contains(event.relatedTarget as Node))
          setOpen(false)
      }}
    >
      <div className="dt-profile-row" data-open={open || undefined}>
        <Tooltip
          label={label}
          side="right"
          suppressed={!collapsed || open}
          as="div"
          className="min-w-0 flex-1"
        >
          <button
            ref={trigger}
            type="button"
            aria-haspopup="menu"
            aria-expanded={open}
            aria-controls={menuId}
            aria-label={label}
            className="dt-profile-trigger"
            onClick={() => {
              setFailed(false)
              setPanel('main')
              setOpen(!open)
            }}
          >
            {avatar(26)}
            {!collapsed && (
              <span className="min-w-0 flex-1 truncate text-left">{label}</span>
            )}
          </button>
        </Tooltip>
        {!collapsed && (
          <Tooltip label={t('Settings')} side="top">
            <Link
              href="/settings"
              prefetch={false}
              aria-label={t('Settings')}
              onClick={navigate}
              className="dt-profile-gear"
            >
              <Settings size={16} strokeWidth={1.6} />
            </Link>
          </Tooltip>
        )}
      </div>
      {open && (
        <div
          id={menuId}
          ref={menu}
          role="menu"
          aria-busy={saving}
          aria-label={titles[panel]}
          className="dt-popover dt-profile-menu"
          onKeyDown={event => {
            if (panel !== 'main' && (event.key === 'ArrowLeft' || event.key === 'Escape')) {
              event.preventDefault()
              event.stopPropagation()
              setPanel(parent)
            }
          }}
        >
          {panel === 'main' ? (
            <>
              {/* Open, the row right under the menu already says who this is. */}
              {(collapsed || account) && (
                <div className="dt-profile-heading">
                  {avatar(32)}
                  <div className="min-w-0">
                    <div className="truncate text-[13.5px] font-medium" title={label}>
                      {label}
                    </div>
                    {local && name && (
                      <div className="truncate text-[12px] text-muted-foreground">
                        {t('profileMenu.local')}
                      </div>
                    )}
                    {account && (
                      <div className="truncate text-[12px] text-muted-foreground">{roleLabel}</div>
                    )}
                  </div>
                </div>
              )}
              {local && (
                <button
                  type="button"
                  role="menuitem"
                  className="dt-menu-item"
                  onClick={() => {
                    done()
                    setEditing(true)
                  }}
                >
                  <UserRound />
                  {t('My profile')}
                </button>
              )}
              {account && link(UserRound, t('My profile'), '/profile')}
              {(preferences.length > 0 || account?.preset === 'learner') &&
                choice('personal', SlidersHorizontal)}
              {apps.length > 0 && choice('apps', Puzzle)}
              {divider}
              {choice('theme', SunMoon, t(themes.find(([id]) => id === theme)?.[1] ?? 'System'))}
              {choice(
                'language',
                Globe,
                t(
                  APP_LANGUAGES.find(item => item.code === language)?.labelKey ?? 'language.english'
                )
              )}
              {divider}
              {link(Settings, t('Settings'), '/settings')}
              {choice('help', CircleHelp)}
              {account?.preset === 'learner' ? (
                external(MessageSquare, t('profileMenu.feedback'), NEW_ISSUE_URL)
              ) : (
                <button
                  type="button"
                  role="menuitem"
                  className="dt-menu-item"
                  onClick={() => {
                    done()
                    setReporting(true)
                  }}
                >
                  <MessageSquare />
                  {t('profileMenu.feedback')}
                </button>
              )}
              {account && divider}
              {account?.role === 'admin' && link(ShieldCheck, t('Admin'), '/admin/users')}
              {account && (
                <button
                  type="button"
                  role="menuitem"
                  className="dt-menu-item"
                  onClick={async () => {
                    navigate()
                    await logout()
                    router.replace('/login')
                  }}
                >
                  <LogOut />
                  {t('Sign out')}
                </button>
              )}
              {divider}
              <a
                role="menuitem"
                className="dt-menu-item"
                href={STUDIO_URL}
                target="_blank"
                rel="noopener noreferrer"
                onClick={done}
              >
                {/* Drawn in the open-source site's hand: a colour wash under a loose ink line. */}
                <svg
                  className="dt-studio-sketch"
                  viewBox="0 0 48 48"
                  width="20"
                  height="20"
                  fill="none"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  strokeWidth="2.6"
                  aria-hidden="true"
                >
                  <path fill="#7bceff" opacity=".5" d="M8 22Q26 8 43 7Q36 26 28 42L21 29Z" />
                  <path fill="#ffda54" opacity=".6" d="M21 29L43 7L24 33L23 42Z" />
                  <path stroke="#3682ba" d="M5 23Q24 13 43 6Q35 25 28 43L21 29L5 23ZM21 29L42 7" />
                  <path stroke="#e8825a" d="M6 36Q10 33 14 35M10 43Q13 40 17 41" />
                </svg>
                {t('profileMenu.tryStudio')}
                <ArrowUpRight className="dt-profile-end ml-auto" />
              </a>
            </>
          ) : (
            <>
              <button
                type="button"
                role="menuitem"
                className="dt-menu-item font-medium"
                onClick={() => setPanel(parent)}
              >
                <ChevronLeft />
                {titles[panel]}
              </button>
              {divider}
              {panel === 'theme' && (
                <ThemeChoices choose={theme => void savePreference({ theme })} />
              )}
              {panel === 'language' &&
                APP_LANGUAGES.map(({ code, labelKey }) => (
                  <button
                    key={code}
                    role="menuitemradio"
                    aria-checked={code === language}
                    className="dt-menu-item"
                    onClick={() =>
                      void savePreference(
                        nextLanguagePatch(
                          {
                            language,
                            response_language: readStoredResponseLanguage(),
                          },
                          code
                        )
                      )
                    }
                  >
                    {t(labelKey)}
                    {language === code && <Check className="ml-auto" />}
                  </button>
                ))}
              {panel === 'layout' &&
                UI_LAYOUTS.map(layout => (
                  <button
                    key={layout}
                    role="menuitemradio"
                    aria-checked={layout === 'focus'}
                    className="dt-menu-item"
                    onClick={() => {
                      done()
                      writeStoredUiLayout(layout)
                    }}
                  >
                    {t(`layout.${layout}`)}
                    {layout === 'focus' && <Check className="ml-auto" />}
                  </button>
                ))}
              {panel === 'personal' &&
                account?.preset === 'learner' &&
                link(UserRound, t('Learner profile'), '/settings/learner-profile')}
              {panel === 'personal' &&
                preferences.map(page => link(page.icon, page.label, page.href))}
              {panel === 'apps' && apps.map(page => link(page.icon, page.label, page.href))}
              {panel === 'help' && (
                <>
                  {external(CircleHelp, t('Documentation'), 'https://docs.deeptutor.info')}
                  {choice('layout', PanelsTopLeft, t('layout.focus'))}
                  {link(Info, t('profileMenu.about'), '/settings/about')}
                </>
              )}
            </>
          )}
          {failed && (
            <p role="alert" className="px-2 py-1 text-sm text-destructive">
              {t('Save failed')}
            </p>
          )}
        </div>
      )}
      {editing && local && <FocusProfileEditor profile={profile} close={() => setEditing(false)} />}
      {reporting && <FeedbackDialog close={() => setReporting(false)} />}
    </div>
  )
}
