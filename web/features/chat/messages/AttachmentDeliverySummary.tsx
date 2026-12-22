import { useTranslation } from 'react-i18next'
import { readAttachmentDelivery } from '@/lib/attachment-delivery'

export function AttachmentDeliverySummary({ delivery }: { delivery: unknown }) {
  const { t, i18n } = useTranslation()
  const files = readAttachmentDelivery(delivery)
  if (!files) return null
  const format = new Intl.NumberFormat(i18n.language).format
  const reasons = {
    document_limit: t('Document character limit'),
    turn_limit: t('Message character limit'),
    size_limit: t('File size limit'),
    unreadable: t('Could not extract text'),
  }
  const chars = files.reduce((sum, file) => sum + file.chars, 0)
  const images = files.reduce((sum, file) => sum + file.images, 0)
  const skipped = files.reduce((sum, file) => sum + file.skipped_images, 0)
  const truncated = files.some(
    file => file.reason === 'document_limit' || file.reason === 'turn_limit'
  )
  const failed = files.filter(
    file => file.reason === 'size_limit' || file.reason === 'unreadable'
  ).length
  const warning = 'text-amber-700 dark:text-amber-400'

  return (
    <details className="max-w-full pr-1 text-right text-xs leading-5 text-[var(--muted-foreground)]">
      <summary className="cursor-pointer rounded-sm hover:text-[var(--foreground)]">
        {t('Documents')} {files.length} ·{' '}
        {t('{{chars}} characters available', { chars: format(chars) })} ·{' '}
        <span className={truncated || failed > 0 ? warning : undefined}>
          {truncated ? t('Truncated') : !failed && t('Not truncated')}
          {failed > 0 && (
            <>
              {truncated && ' · '}
              {t('Unavailable')} {failed}
            </>
          )}
        </span>
        {images + skipped > 0 && (
          <span className={skipped ? warning : undefined}>
            {' '}
            · {t('Images')} {images}/{images + skipped}
          </span>
        )}
      </summary>
      <ul className="mt-1 divide-y divide-[var(--border)] rounded-lg border border-[var(--border)] px-3 text-left">
        {files.map((file, index) => (
          <li key={index} className="py-2">
            <div
              className={
                file.reason
                  ? 'break-all font-medium ' + warning
                  : 'break-all font-medium text-[var(--foreground)]'
              }
              dir="auto"
            >
              {file.filename}
            </div>
            <div className="tabular-nums">
              {format(file.chars)}
              {file.original_chars != null && ' / ' + format(file.original_chars)} {t('chars')}
              {file.preview_chars != null && file.preview_chars < file.chars && (
                <>
                  {' '}
                  · {t('Preview')} {format(file.preview_chars)}
                </>
              )}
              {file.images + file.skipped_images > 0 && (
                <>
                  {' '}
                  · {t('Images')} {file.images}/{file.images + file.skipped_images}
                </>
              )}
            </div>
            {file.reason && <div className={warning}>{reasons[file.reason]}</div>}
            {file.fallback && <div>{t('Used local PDF text')}</div>}
          </li>
        ))}
      </ul>
      {files.some(file => file.preview_chars != null && file.preview_chars < file.chars) && (
        <p className="mt-1 text-left">
          {t('Chat starts with a preview and can retrieve the remaining text as needed.')}
        </p>
      )}
    </details>
  )
}
