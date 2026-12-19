'use client'

import { useEffect, useState } from 'react'
import { ArrowUpRight, BookOpenCheck } from 'lucide-react'
import Link from 'next/link'
import { useTranslation } from 'react-i18next'
import { companionApi } from '@/lib/companion-api'

export function CompanionEntry() {
  const { t } = useTranslation()
  const [unread, setUnread] = useState(0)
  useEffect(() => {
    let alive = true
    const refresh = async () => {
      if (document.visibilityState !== 'visible') return
      try {
        const state = await companionApi.state()
        if (alive) setUnread(state.unread_count)
      } catch {
        /* Keep the entry accessible while offline. */
      }
    }
    void refresh()
    const timer = window.setInterval(refresh, 30000)
    window.addEventListener('focus', refresh)
    return () => {
      alive = false
      window.clearInterval(timer)
      window.removeEventListener('focus', refresh)
    }
  }, [])
  return (
    <Link
      href="/partners/me/companion"
      className="group mb-5 flex items-center gap-4 rounded-xl border border-[var(--border)] bg-[var(--muted)]/40 px-5 py-4 transition-colors hover:bg-[var(--muted)]"
    >
      <BookOpenCheck size={21} className="shrink-0 text-[var(--primary)]" />
      <div className="min-w-0 flex-1">
        <h2 className="text-[15px] font-semibold">{t('My study companion')}</h2>
        <p className="mt-1 text-[12.5px] text-[var(--muted-foreground)]">
          {t('Continue studying, review questions and manage your agreements.')}
        </p>
      </div>
      {unread > 0 && (
        <span
          role="status"
          className="rounded-full bg-[var(--primary)] px-2.5 py-1 text-xs font-medium text-[var(--primary-foreground)]"
        >
          {unread} {t('unread')}
        </span>
      )}
      <ArrowUpRight
        size={16}
        className="transition-transform group-hover:-translate-y-0.5 group-hover:translate-x-0.5"
      />
    </Link>
  )
}
