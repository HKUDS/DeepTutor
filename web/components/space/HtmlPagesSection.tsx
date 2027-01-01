'use client'

import { useCallback, useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { EduHubContribute } from '@/components/eduhub/EduHubContribute'
import { HtmlFrame } from '@/components/common/HtmlFrame'
import { pageGridClass } from '@/components/layout/FeaturePage'
import SpaceSectionHeader from '@/components/space/SpaceSectionHeader'
import { downloadText } from '@/lib/download-text'
import { deleteHtmlPage, listHtmlPages, readHtmlPage, type HtmlPage } from '@/lib/html-pages-api'
import { Button } from '@/shared/ui/Button'
import { Dialog } from '@/shared/ui/Dialog'
import { InlineAlert } from '@/shared/ui/InlineAlert'

/** HTML pages saved from create mode: open, download or delete one. */
export function HtmlPagesSection() {
  const { t } = useTranslation()
  const [pages, setPages] = useState<HtmlPage[] | null>(null)
  const [open, setOpen] = useState<{ page: HtmlPage; html: string } | null>(null)
  const [busy, setBusy] = useState('')
  const [failed, setFailed] = useState(false)

  const load = useCallback(
    () =>
      listHtmlPages({ force: true }).then(setPages, () => {
        setPages(found => found ?? [])
        setFailed(true)
      }),
    []
  )
  useEffect(() => {
    void load()
  }, [load])

  const run = async (name: string, action: () => Promise<void>) => {
    setBusy(name)
    setFailed(false)
    try {
      await action()
    } catch {
      setFailed(true)
    } finally {
      setBusy('')
    }
  }

  return (
    <div className="space-y-6">
      <SpaceSectionHeader title={t('htmlPages.title')} description={t('htmlPages.description')} />
      {failed && <InlineAlert tone="danger">{t('htmlPages.failed')}</InlineAlert>}
      {pages?.length === 0 && !failed && (
        <p className="rounded-2xl border border-dashed border-border px-6 py-14 text-center text-sm text-muted-foreground">
          {t('htmlPages.empty')}
        </p>
      )}
      <ul className={pageGridClass(2)} aria-busy={pages === null}>
        {pages?.map(page => (
          <li
            key={page.name}
            className="flex flex-col gap-3 rounded-xl border border-border bg-card p-4"
          >
            <div className="min-w-0 flex-1">
              <h2 className="truncate text-sm font-semibold">{page.title}</h2>
              <p className="mt-1 line-clamp-2 text-xs leading-5 text-muted-foreground">
                {page.description}
              </p>
            </div>
            <div className="flex flex-wrap gap-2">
              <Button
                size="sm"
                variant="secondary"
                disabled={Boolean(busy)}
                onClick={() =>
                  void run(page.name, async () =>
                    setOpen({ page, html: await readHtmlPage(page.name) })
                  )
                }
              >
                {t('Open')}
              </Button>
              <Button
                size="sm"
                variant="ghost"
                disabled={Boolean(busy)}
                onClick={() =>
                  void run(page.name, async () =>
                    downloadText(`${page.name}.html`, await readHtmlPage(page.name), 'text/html')
                  )
                }
              >
                {t('Download')}
              </Button>
              <EduHubContribute kind="html" name={page.name} />
              <Button
                size="sm"
                variant="ghost"
                disabled={Boolean(busy)}
                onClick={() => {
                  if (!window.confirm(t('htmlPages.confirmDelete', { title: page.title }))) return
                  void run(page.name, async () => {
                    await deleteHtmlPage(page.name)
                    await load()
                  })
                }}
              >
                {t('Delete')}
              </Button>
            </div>
          </li>
        ))}
      </ul>
      {open && (
        <Dialog
          open
          size="xl"
          title={open.page.title}
          onClose={() => setOpen(null)}
          closeLabel={t('Close')}
        >
          <div className="h-[min(72vh,720px)] overflow-hidden rounded-xl border border-border">
            <HtmlFrame title={open.page.title} html={open.html} />
          </div>
        </Dialog>
      )}
    </div>
  )
}
