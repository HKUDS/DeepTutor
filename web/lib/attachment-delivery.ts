export interface AttachmentDelivery {
  filename: string
  chars: number
  original_chars?: number
  preview_chars?: number
  images: number
  skipped_images: number
  fallback?: boolean
  reason?: 'document_limit' | 'turn_limit' | 'size_limit' | 'unreadable'
}

// Both the live DONE event and restored messages carry untyped metadata, validated on display.
export function readAttachmentDelivery(value: unknown): AttachmentDelivery[] | undefined {
  if (!Array.isArray(value) || !value.length) return undefined
  const count = (n: unknown) => typeof n === 'number' && Number.isSafeInteger(n) && n >= 0
  return value.every(
    item =>
      item &&
      typeof item.filename === 'string' &&
      count(item.chars) &&
      count(item.images) &&
      count(item.skipped_images) &&
      (item.original_chars === undefined || count(item.original_chars)) &&
      (item.preview_chars === undefined || count(item.preview_chars)) &&
      (item.fallback === undefined || typeof item.fallback === 'boolean') &&
      (item.reason === undefined ||
        ['document_limit', 'turn_limit', 'size_limit', 'unreadable'].includes(item.reason))
  )
    ? value
    : undefined
}
