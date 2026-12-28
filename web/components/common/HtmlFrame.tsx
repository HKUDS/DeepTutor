'use client'

import { useMemo, useRef } from 'react'
import { Maximize2 } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { lessonDocument } from '@/lib/eduhub-resources'
import Tooltip from '@/shared/ui/Tooltip'

/** Runs a self-contained page: an opaque origin with scripts and nothing else. Fills its parent. */
export function HtmlFrame({ title, html }: { title: string; html: string }) {
  const { t } = useTranslation()
  const frame = useRef<HTMLDivElement>(null)
  const source = useMemo(() => lessonDocument(html), [html])
  return (
    <div ref={frame} className="relative h-full w-full bg-[var(--background)]">
      <iframe
        title={title}
        sandbox="allow-scripts"
        referrerPolicy="no-referrer"
        srcDoc={source}
        className="block h-full w-full border-0"
      />
      <Tooltip label={t('Fullscreen')} side="left" className="absolute right-2 top-2">
        <button
          type="button"
          aria-label={t('Fullscreen')}
          onClick={() => {
            if (document.fullscreenElement) void document.exitFullscreen()
            else void frame.current?.requestFullscreen?.().catch(() => {})
          }}
          className="inline-flex h-7 w-7 items-center justify-center rounded-lg border border-[var(--border)] bg-[color-mix(in_srgb,var(--card)_88%,transparent)] text-[var(--muted-foreground)] backdrop-blur transition hover:text-[var(--foreground)]"
        >
          <Maximize2 size={13} aria-hidden />
        </button>
      </Tooltip>
    </div>
  )
}
