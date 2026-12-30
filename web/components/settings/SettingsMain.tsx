'use client'

import { PageContainer } from '@/components/layout/FeaturePage'
import { useEffect, useRef, useState } from 'react'
import { browserStorage } from '@/shared/storage'
import { usePathname, useRouter } from 'next/navigation'
import { ArrowLeft, Menu } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import SettingsNav from './SettingsNav'
import { SettingsToolbar } from './SettingsToolbar'
import { SettingsLoadStatusBanner } from './SettingsLoadStatusBanner'
import { SETTINGS_RETURN_KEY } from './SettingsReturnTracker'
import Modal from '@/components/common/Modal'
import { useSettings } from '@/features/settings/store/SettingsStore'

export default function SettingsMain({ children }: { children: React.ReactNode }) {
  const { t } = useTranslation()
  const pathname = usePathname()
  const router = useRouter()
  const { hasUnsavedChanges, saveDraft, saving, applying, toast, setActiveSection } = useSettings()
  const [mobileOpen, setMobileOpen] = useState(false)
  const [leaving, setLeaving] = useState(false)
  const [leaveFailed, setLeaveFailed] = useState(false)
  const scroller = useRef<HTMLDivElement>(null)
  const content = useRef<HTMLDivElement>(null)
  const priorPath = useRef(pathname)
  const section = pathname.split('/')[2] || 'general'

  useEffect(() => {
    setActiveSection(section)
    scroller.current?.scrollTo({ top: 0, behavior: 'instant' })
    if (priorPath.current !== pathname) content.current?.focus({ preventScroll: true })
    priorPath.current = pathname
  }, [pathname, section, setActiveSection])

  const returnToApp = () => {
    let destination = '/'
    try {
      const stored = browserStorage.readRaw('session', SETTINGS_RETURN_KEY)
      if (stored?.startsWith('/') && !stored.startsWith('//') && !stored.startsWith('/settings'))
        destination = stored
    } catch {
      /* Home is a safe fallback. */
    }
    router.push(destination)
  }
  // One gate for every way out of the shell (back button, Escape, scrim click),
  // so no exit can drop an unsaved draft silently.
  const requestClose = () => {
    if (saving || applying || leaving) return
    if (hasUnsavedChanges) setLeaving(true)
    else returnToApp()
  }

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== 'Escape' || event.defaultPrevented) return
      if (mobileOpen) {
        event.preventDefault()
        setMobileOpen(false)
        return
      }
      if (leaving) return
      // A child dialog (e.g. workspace file manager or folder picker) owns
      // Escape while it is open; closing it must not also exit settings.
      if (document.querySelector('[role="dialog"], [role="alertdialog"]')) return
      event.preventDefault()
      requestClose()
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  })

  const returnButton = (
    <button
      type="button"
      disabled={saving || applying}
      onClick={requestClose}
      aria-label={t('Back to app')}
      className="flex min-w-0 max-w-full items-center gap-2 justify-self-start rounded-md px-2.5 py-1.5 text-[13px] font-medium text-foreground outline-none transition-colors hover:bg-accent/60 hover:text-foreground focus-visible:ring-2 focus-visible:ring-[var(--ring)] disabled:opacity-40"
    >
      <ArrowLeft size={16} strokeWidth={1.7} className="shrink-0" />
      <span className="truncate sm:hidden">{t('Back')}</span>
      <span className="hidden truncate sm:inline">{t('Back to app')}</span>
    </button>
  )
  // The 224px rail has no room for "Settings" and a labelled back button side
  // by side once a locale spells both long ("Einstellungen" / "Zurück zur
  // App"), so the rail keeps the title and gives the exit an icon-only control
  // with an aria-label. The phone header has the width and keeps the label.
  const railReturnButton = (
    <button
      type="button"
      disabled={saving || applying}
      aria-label={t('Back to app')}
      onClick={requestClose}
      className="flex h-7 w-7 shrink-0 items-center justify-center rounded-md text-[var(--muted-foreground)] outline-none transition-colors hover:bg-accent hover:text-[var(--foreground)] focus-visible:ring-2 focus-visible:ring-[var(--ring)] disabled:opacity-40"
    >
      <ArrowLeft size={16} strokeWidth={1.7} />
    </button>
  )

  return (
    // Settings is a floating preferences card, the way Claude's desktop
    // settings behaves: the app stays visible behind a scrim and the card keeps
    // its own rounded edge, so opening settings no longer replaces the whole
    // window. Phones have no room for a floating card and get the full sheet.
    <div
      className="animate-overlay-in fixed inset-0 z-40 flex items-center justify-center overflow-hidden bg-[var(--overlay)] p-0 md:p-6"
      data-settings-shell
      data-desktop-shell
      onMouseDown={event => {
        // Clicking the scrim behaves like Escape: leave settings, but never
        // discard a draft without asking.
        if (event.target === event.currentTarget) requestClose()
      }}
    >
      <div
        data-settings-card
        className="animate-pop-in flex h-dvh w-full min-w-0 flex-col overflow-hidden bg-[var(--background)] md:h-[min(840px,90dvh)] md:w-[min(1120px,95vw)] md:flex-row md:rounded-2xl md:ring-1 md:ring-[color-mix(in_srgb,var(--foreground)_8%,transparent)] md:shadow-[0_32px_80px_-28px_rgba(0,0,0,0.42)]"
      >
        <aside data-desktop-sidebar className="hidden w-[224px] shrink-0 flex-col border-r border-[color-mix(in_srgb,var(--border)_28%,transparent)] bg-[color-mix(in_srgb,var(--muted)_24%,var(--background))] md:flex">
          <div className="flex items-center justify-between gap-2 px-3.5 pb-2.5 pt-4">
            <p className="min-w-0 truncate text-[14px] font-semibold text-[var(--foreground)]">
              {t('Settings')}
            </p>
            {railReturnButton}
          </div>
          <SettingsNav />
        </aside>
        <main data-desktop-main className="flex min-w-0 flex-1 flex-col overflow-hidden">
          <div className="grid h-14 shrink-0 grid-cols-[minmax(0,1fr)_auto_minmax(0,1fr)] items-center gap-1 border-b border-[color-mix(in_srgb,var(--border)_30%,transparent)] px-2 md:hidden">
            {returnButton}
            <p className="truncate px-1 text-center text-[15px] font-semibold text-[var(--foreground)]">
              {t('Settings')}
            </p>
            <button
              type="button"
              aria-label={t('Settings sections')}
              aria-expanded={mobileOpen}
              onClick={() => setMobileOpen(true)}
              className="justify-self-end rounded-md p-2 hover:bg-accent"
            >
              <Menu size={20} />
            </button>
          </div>
          <div
            ref={scroller}
            data-settings-scroll
            className="min-h-0 flex-1 overflow-y-auto overflow-x-hidden [scrollbar-gutter:stable]"
          >
            <PageContainer
              ref={content}
              tabIndex={-1}
              spacing="none"
              maxWidth="max-w-none"
              gutter="px-5 md:px-9"
              className="pb-14 pt-5 outline-none md:pt-5"
            >
              <SettingsLoadStatusBanner />
              {children}
            </PageContainer>
          </div>
          <SettingsToolbar />
        </main>
      </div>
      <Modal
        isOpen={mobileOpen}
        onClose={() => setMobileOpen(false)}
        title={t('Settings')}
        width="sm"
      >
        <div className="flex h-[70dvh] flex-col pt-3">
          <SettingsNav onNavigate={() => setMobileOpen(false)} />
        </div>
      </Modal>
      <Modal
        isOpen={leaving}
        onClose={() => {
          if (!saving) setLeaving(false)
        }}
        title={t('Keep your changes?')}
        width="sm"
      >
        <div className="space-y-5 p-5">
          {leaveFailed && (
            <p role="alert" className="text-sm text-red-600 dark:text-red-400">
              {toast}
            </p>
          )}
          <p className="text-sm leading-relaxed text-[var(--muted-foreground)]">
            {t(
              'Save a draft before leaving. You can return and apply it later; your current settings will keep working.'
            )}
          </p>
          <div className="flex flex-wrap justify-end gap-2">
            <button
              type="button"
              disabled={saving}
              onClick={() => setLeaving(false)}
              className="rounded-lg border border-[var(--border)] px-3 py-2 text-sm"
            >
              {t('Keep editing')}
            </button>
            <button
              type="button"
              disabled={saving}
              onClick={async () => {
                const saved = await saveDraft()
                if (saved === null) return
                if (saved) returnToApp()
                else setLeaveFailed(true)
              }}
              className="rounded-lg bg-[var(--foreground)] px-3 py-2 text-sm text-[var(--background)] disabled:opacity-40"
            >
              {t('Save draft and return')}
            </button>
          </div>
          <button
            type="button"
            disabled={saving}
            onClick={returnToApp}
            className="text-xs text-[var(--muted-foreground)] underline underline-offset-4"
          >
            {t('Leave without saving')}
          </button>
        </div>
      </Modal>
    </div>
  )
}
