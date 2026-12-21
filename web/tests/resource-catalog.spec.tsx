import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import ResourceCatalog from '@/components/space/ResourceCatalog'

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key: string) => key, i18n: { language: 'en' } }),
}))
vi.mock('next/link', () => ({ default: ({ href, children }: { href: string; children: React.ReactNode }) => <a href={href}>{children}</a> }))
afterEach(() => { cleanup(); vi.unstubAllGlobals(); window.history.replaceState({}, '', '/?dt_workspace=') })

const item = { resource_id: 'res-1', kind: 'visualization', subtype: 'svg', title: 'Diagram', session_id: 's1', session_title: 'Lesson', message_id: null, created_at: null, preview_descriptor: { type: 'svg' }, availability: 'available' }
const page = { items: [item], total: 1, counts: { all: 1, visualization: 1, video: 0, document: 0, audio: 0, other: 0 }, limit: 30, offset: 0 }
const json = (value: unknown) => new Response(JSON.stringify(value))

it('shows resources and links back to the source message without fetching previews', async () => {
  const fetcher = vi.fn().mockResolvedValue(new Response(JSON.stringify({
    items: [{ resource_id: 'res-1', kind: 'document', subtype: 'markdown', title: 'Study notes', session_id: 'session a', session_title: 'My lesson', message_id: 'abc/1', created_at: '2026-01-01T00:00:00Z', preview_descriptor: { type: 'text' }, availability: 'available' }],
    total: 1, counts: { all: 1, visualization: 0, video: 0, document: 1, audio: 0, other: 0 }, limit: 30, offset: 0,
  })))
  vi.stubGlobal('fetch', fetcher)
  render(<ResourceCatalog />)
  expect(await screen.findByText('Study notes')).toBeInTheDocument()
  expect(screen.getByRole('link', { name: 'My lesson' })).toHaveAttribute('href', '/chat/session%20a?message_id=abc%2F1')
  expect(fetcher).toHaveBeenCalledTimes(1)
  expect(screen.getByRole('button', { name: /resources\.preview/ })).toBeInTheDocument()
})

it('renders a simple SVG in an isolated image context on demand', async () => {
  Object.defineProperty(HTMLDialogElement.prototype, 'showModal', { configurable: true, value() { this.setAttribute('open', '') } })
  const svg = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><circle cx="5" cy="5" r="4" fill="#123456"/></svg>'
  const fetcher = vi.fn().mockResolvedValueOnce(json(page)).mockResolvedValueOnce(json({ type: 'svg', content: svg }))
  vi.stubGlobal('fetch', fetcher)
  render(<ResourceCatalog />)
  fireEvent.click(await screen.findByRole('button', { name: 'resources.preview' }))
  const dialog = screen.getByRole('dialog')
  const image = await within(dialog).findByRole('img')
  expect(image.getAttribute('src')).toMatch(/^data:image\/svg\+xml/)
  expect(dialog.querySelector('svg, iframe, script')).toBeNull()
  expect(within(dialog).getByRole('link', { name: 'Lesson' })).toHaveAttribute('href', '/chat/s1')
  expect(fetcher).toHaveBeenCalledTimes(2)
})

it('does not parse or display an SVG exceeding the size limit', async () => {
  Object.defineProperty(HTMLDialogElement.prototype, 'showModal', { configurable: true, value() { this.setAttribute('open', '') } })
  const content = `<svg xmlns="http://www.w3.org/2000/svg"><title>${'A'.repeat(250_000)}</title></svg>`
  const parser = vi.spyOn(DOMParser.prototype, 'parseFromString')
  vi.stubGlobal('fetch', vi.fn().mockResolvedValueOnce(json(page)).mockResolvedValueOnce(json({ type: 'svg', content })))
  render(<ResourceCatalog />)
  fireEvent.click(await screen.findByRole('button', { name: 'resources.preview' }))
  const dialog = screen.getByRole('dialog')
  expect(await within(dialog).findByText('resources.unsupported')).toBeInTheDocument()
  expect(parser).not.toHaveBeenCalled()
  expect(dialog.querySelector('pre, img, svg')).toBeNull()
  parser.mockRestore()
})

it('does not display an SVG exceeding the node limit', async () => {
  Object.defineProperty(HTMLDialogElement.prototype, 'showModal', { configurable: true, value() { this.setAttribute('open', '') } })
  const content = `<svg xmlns="http://www.w3.org/2000/svg">${'<g/>'.repeat(10_000)}</svg>`
  vi.stubGlobal('fetch', vi.fn().mockResolvedValueOnce(json(page)).mockResolvedValueOnce(json({ type: 'svg', content })))
  render(<ResourceCatalog />)
  fireEvent.click(await screen.findByRole('button', { name: 'resources.preview' }))
  const dialog = screen.getByRole('dialog')
  expect(await within(dialog).findByText('resources.unsupported')).toBeInTheDocument()
  expect(dialog.querySelector('pre, img, svg')).toBeNull()
})

it('renders supported HTML semantics without unsupported elements or attributes', async () => {
  Object.defineProperty(HTMLDialogElement.prototype, 'showModal', { configurable: true, value() { this.setAttribute('open', '') } })
  const html = '<div class="example" style="color: red"><h2>Study</h2><p>Read <strong>carefully</strong> <a href="/lessons">here</a></p><img src="/example.png"></div>'
  const fetcher = vi.fn().mockResolvedValueOnce(json(page)).mockResolvedValueOnce(json({ type: 'html', content: html }))
  vi.stubGlobal('fetch', fetcher)
  render(<ResourceCatalog />)
  fireEvent.click(await screen.findByRole('button', { name: 'resources.preview' }))
  const dialog = screen.getByRole('dialog')
  expect(await within(dialog).findByRole('heading', { name: 'Study' })).toBeInTheDocument()
  expect(within(dialog).getByText('carefully').tagName).toBe('STRONG')
  const projected = within(dialog).getByText('carefully').closest('div')!
  expect(projected).toHaveTextContent('here')
  expect(projected.querySelector('img, iframe, script, style, a')).toBeNull()
  expect(projected.querySelector('[style], [class], [onclick], [href], [src]')).toBeNull()
  expect(fetcher).toHaveBeenCalledTimes(2)
})

it('shows unsupported SVG as inert text', async () => {
  Object.defineProperty(HTMLDialogElement.prototype, 'showModal', { configurable: true, value() { this.setAttribute('open', '') } })
  const content = '<svg xmlns="http://www.w3.org/2000/svg"><defs><linearGradient id="gradient"><stop offset="0"/></linearGradient></defs><rect width="10" height="10"/></svg>'
  vi.stubGlobal('fetch', vi.fn().mockResolvedValueOnce(json(page)).mockResolvedValueOnce(json({ type: 'svg', content })))
  render(<ResourceCatalog />)
  fireEvent.click(await screen.findByRole('button', { name: 'resources.preview' }))
  const dialog = screen.getByRole('dialog')
  expect(await within(dialog).findByText(content)).toBeInTheDocument()
  expect(within(dialog).getByText('resources.inertMarkup')).toBeInTheDocument()
  expect(dialog.querySelector('svg, script, img, iframe')).toBeNull()
})

it('falls back to inert text for HTML beyond the depth limit', async () => {
  Object.defineProperty(HTMLDialogElement.prototype, 'showModal', { configurable: true, value() { this.setAttribute('open', '') } })
  const content = '<div>'.repeat(70) + 'Too deep' + '</div>'.repeat(70)
  vi.stubGlobal('fetch', vi.fn().mockResolvedValueOnce(json(page)).mockResolvedValueOnce(json({ type: 'html', content })))
  render(<ResourceCatalog />)
  fireEvent.click(await screen.findByRole('button', { name: 'resources.preview' }))
  const dialog = screen.getByRole('dialog')
  expect(await within(dialog).findByText(content)).toBeInTheDocument()
  expect(within(dialog).getByText('resources.inertMarkup')).toBeInTheDocument()
})

it('plays only the authorized content URL and refuses other media URLs', async () => {
  Object.defineProperty(HTMLDialogElement.prototype, 'showModal', { configurable: true, value() { this.setAttribute('open', '') } })
  const fetcher = vi.fn().mockResolvedValueOnce(json(page)).mockResolvedValueOnce(json({ type: 'video', url: '/api/sessions/resources/res-1/content' }))
  vi.stubGlobal('fetch', fetcher)
  const { unmount } = render(<ResourceCatalog />)
  fireEvent.click(await screen.findByRole('button', { name: 'resources.preview' }))
  const dialog = screen.getByRole('dialog')
  const video = await within(dialog).findByLabelText('Diagram')
  expect(video.tagName).toBe('VIDEO')
  expect(video).toHaveAttribute('src', '/api/sessions/resources/res-1/content?dt_workspace=')
  expect(video).toHaveAttribute('controlsList', 'nodownload noremoteplayback')
  unmount()
  fetcher.mockResolvedValueOnce(json(page)).mockResolvedValueOnce(json({ type: 'video', url: '/api/sessions/resources/other/content' }))
  render(<ResourceCatalog />)
  fireEvent.click(await screen.findByRole('button', { name: 'resources.preview' }))
  expect(await screen.findByText('resources.unsupported')).toBeInTheDocument()
  expect(screen.getByRole('dialog').querySelector('video')).toBeNull()
})

it('scopes validated media to the locally active workspace', async () => {
  Object.defineProperty(HTMLDialogElement.prototype, 'showModal', { configurable: true, value() { this.setAttribute('open', '') } })
  const workspace = 'study/中文 & notes'
  window.history.replaceState({}, '', `/?${new URLSearchParams({ dt_workspace: workspace })}`)
  vi.stubGlobal('fetch', vi.fn().mockResolvedValueOnce(json(page)).mockResolvedValueOnce(json({ type: 'audio', url: '/api/sessions/resources/res-1/content' })))
  render(<ResourceCatalog />)
  fireEvent.click(await screen.findByRole('button', { name: 'resources.preview' }))
  const audio = await within(screen.getByRole('dialog')).findByLabelText('Diagram')
  expect(audio.tagName).toBe('AUDIO')
  expect(audio).toHaveAttribute('src', `/api/sessions/resources/res-1/content?${new URLSearchParams({ dt_workspace: workspace })}`)
})

it.each([
  '/api/sessions/resources/res-1/content?dt_workspace=other',
  '/api/sessions/resources/res-1/content?download=1',
  'https://example.com/api/sessions/resources/res-1/content',
  '//example.com/api/sessions/resources/res-1/content',
])('refuses an untrusted media URL %s', async url => {
  Object.defineProperty(HTMLDialogElement.prototype, 'showModal', { configurable: true, value() { this.setAttribute('open', '') } })
  vi.stubGlobal('fetch', vi.fn().mockResolvedValueOnce(json(page)).mockResolvedValueOnce(json({ type: 'audio', url })))
  render(<ResourceCatalog />)
  fireEvent.click(await screen.findByRole('button', { name: 'resources.preview' }))
  expect(await screen.findByText('resources.unsupported')).toBeInTheDocument()
  expect(screen.getByRole('dialog').querySelector('audio')).toBeNull()
})

it('keeps the latest search results if an older request resolves late', async () => {
  let resolveOld!: (response: Response) => void
  const oldResponse = new Promise<Response>(resolve => { resolveOld = resolve })
  const current = { ...item, resource_id: 'new', title: 'Current result' }
  const fetcher = vi.fn().mockReturnValueOnce(oldResponse).mockResolvedValueOnce(json({ ...page, items: [current] }))
  vi.stubGlobal('fetch', fetcher)
  render(<ResourceCatalog />)
  fireEvent.change(screen.getByPlaceholderText('resources.search'), { target: { value: 'current' } })
  expect(await screen.findByText('Current result')).toBeInTheDocument()
  await act(async () => { resolveOld(json(page)); await oldResponse })
  expect(screen.getByText('Current result')).toBeInTheDocument()
  expect(screen.queryByText('Diagram')).not.toBeInTheDocument()
  expect(fetcher.mock.calls[0][1].signal.aborted).toBe(true)
})

it('paginates and resets the offset when filtering', async () => {
  const second = { ...item, resource_id: 'res-2', title: 'Second page' }
  const fetcher = vi.fn()
    .mockResolvedValueOnce(json({ ...page, total: 31 }))
    .mockResolvedValueOnce(json({ ...page, items: [second], total: 31, offset: 30 }))
    .mockResolvedValueOnce(json({ ...page, items: [], total: 0 }))
  vi.stubGlobal('fetch', fetcher)
  render(<ResourceCatalog />)
  expect(await screen.findByText('Diagram')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'resources.previous' })).toBeDisabled()
  fireEvent.click(screen.getByRole('button', { name: 'resources.next' }))
  expect(await screen.findByText('Second page')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'resources.next' })).toBeDisabled()
  expect(new URL(String(fetcher.mock.calls[1][0]), window.location.origin).searchParams.get('offset')).toBe('30')
  fireEvent.change(screen.getByPlaceholderText('resources.search'), { target: { value: 'missing' } })
  expect(await screen.findByText('resources.noMatches')).toBeInTheDocument()
  const params = new URL(String(fetcher.mock.calls[2][0]), window.location.origin).searchParams
  expect(params.get('offset')).toBe('0')
  expect(params.get('q')).toBe('missing')
})

it('shows a recoverable list error and retries', async () => {
  vi.stubGlobal('fetch', vi.fn().mockRejectedValueOnce(new Error('network')).mockResolvedValueOnce(json(page)))
  render(<ResourceCatalog />)
  expect(await screen.findByRole('alert')).toHaveTextContent('resources.loadError')
  fireEvent.click(screen.getByRole('button', { name: 'resources.retry' }))
  expect(await screen.findByText('Diagram')).toBeInTheDocument()
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
})

it('shows a recoverable preview error and retries', async () => {
  Object.defineProperty(HTMLDialogElement.prototype, 'showModal', { configurable: true, value() { this.setAttribute('open', '') } })
  vi.stubGlobal('fetch', vi.fn().mockResolvedValueOnce(json(page)).mockRejectedValueOnce(new Error('network')).mockResolvedValueOnce(json({ type: 'text', content: 'Preview text' })))
  render(<ResourceCatalog />)
  fireEvent.click(await screen.findByRole('button', { name: 'resources.preview' }))
  expect(await within(screen.getByRole('dialog')).findByRole('alert')).toHaveTextContent('resources.previewError')
  fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'resources.retry' }))
  expect(await within(screen.getByRole('dialog')).findByText('Preview text')).toBeInTheDocument()
})
