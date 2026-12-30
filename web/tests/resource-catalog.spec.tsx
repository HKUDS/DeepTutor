import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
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

it('labels only formal lessons differently while keeping the shared video filter and count', async () => {
  const clips = [
    { ...item, resource_id: 'lesson', kind: 'video', subtype: 'html', title: 'Formal lesson', preview_descriptor: { type: 'source' } },
    { ...item, resource_id: 'clip', kind: 'video', subtype: 'mp4', title: 'Ordinary clip', preview_descriptor: { type: 'video' } },
    { ...item, resource_id: 'animation', kind: 'video', subtype: 'manim_video', title: 'Math animation', preview_descriptor: { type: 'video' } },
  ]
  const fetcher = vi.fn().mockImplementation(() => Promise.resolve(json({
    ...page, items: clips, total: clips.length, counts: { ...page.counts, all: 3, video: 3, visualization: 0 },
  })))
  vi.stubGlobal('fetch', fetcher)
  render(<ResourceCatalog />)
  const lesson = (await screen.findByText('Formal lesson')).closest('li')!
  expect(within(lesson).getByText('Video Lesson / html')).toBeInTheDocument()
  expect(within(screen.getByText('Ordinary clip').closest('li')!).getByText('resources.kinds.video / mp4')).toBeInTheDocument()
  expect(within(screen.getByText('Math animation').closest('li')!).getByText('resources.kinds.video / manim_video')).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'resources.kinds.video 3' }))
  expect(await screen.findAllByRole('listitem')).toHaveLength(3)
  expect(screen.getByRole('button', { name: 'resources.kinds.video 3' })).toHaveAttribute('aria-pressed', 'true')
  expect(new URL(String(fetcher.mock.calls[1][0]), window.location.origin).searchParams.get('kind')).toBe('video')
})

const mermaid = vi.hoisted(() => ({
  initialize: vi.fn(),
  mermaidAPI: { getConfig: vi.fn(() => ({})) },
  detectType: vi.fn(() => 'flowchart'),
  render: vi.fn(),
}))
vi.mock('mermaid/dist/mermaid.esm.mjs', () => ({ default: mermaid }))

const chart = 'graph TD\nA[小学五年级英语语法大全] --> B[第三人称单数]\n\nB -->|规则| C[规则变化: work → works]\nC --> D[do/does: Do you like apples?]\nB --> E["合力、质量（F = ma）"]'
const diagramSvg = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 100"><text>起点</text></svg>'

async function openPreview(resource: Omit<typeof item, 'message_id'> & { message_id: string | null }, preview: unknown) {
  Object.defineProperty(HTMLDialogElement.prototype, 'showModal', { configurable: true, value() { this.setAttribute('open', '') } })
  vi.stubGlobal('fetch', vi.fn().mockResolvedValueOnce(json({ ...page, items: [resource] })).mockResolvedValueOnce(json(preview)))
  render(<ResourceCatalog />)
  fireEvent.click(await screen.findByRole('button', { name: 'resources.preview' }))
  return screen.getByRole('dialog')
}

it('renders an authorized Chinese flowchart as a non-interactive image', async () => {
  mermaid.render.mockReset()
  mermaid.initialize.mockClear()
  const bindFunctions = vi.fn()
  mermaid.render.mockResolvedValueOnce({ svg: diagramSvg, bindFunctions })
  const dialog = await openPreview(item, { type: 'mermaid', content: chart })
  const image = await within(dialog).findByRole('img', { name: 'Diagram' })
  expect(image.getAttribute('src')).toMatch(/^data:image\/svg\+xml/)
  expect(dialog.querySelector('svg, iframe')).toBeNull()
  const source = within(dialog).getByText('Show source').closest('details')
  expect(source).not.toHaveAttribute('open')
  expect(source?.querySelector('pre')?.textContent).toBe(chart)
  expect(image.parentElement).toHaveAttribute('tabindex', '0')
  expect(image.parentElement).toHaveAccessibleName('Diagram')
  expect(mermaid.render.mock.calls[0]?.[1]).toBe(chart)
  expect(mermaid.initialize).toHaveBeenCalledWith(expect.objectContaining({
    securityLevel: 'strict', startOnLoad: false, htmlLabels: false,
    secure: expect.arrayContaining(['secure', 'securityLevel', 'maxTextSize', 'maxEdges', 'htmlLabels']),
    maxTextSize: expect.any(Number), maxEdges: expect.any(Number),
  }))
  expect(bindFunctions).not.toHaveBeenCalled()
  fireEvent.error(image)
  expect(within(dialog).getByText('resources.mermaidError')).toBeInTheDocument()
})

it.each([
  { name: 'other diagram syntax', content: 'not a flowchart', showSource: true },
  { name: 'diagram frontmatter', content: '---\ntitle: Draft\n---\ngraph TD\nA --> B', showSource: true },
  { name: 'too many edges', content: `graph TD\n${'A --> B\n'.repeat(121)}`, showSource: true },
  { name: 'oversized source', content: 'A'.repeat(250_001), showSource: false },
])('falls back without rendering Mermaid with $name', async ({ content, showSource }) => {
  mermaid.render.mockClear()
  const dialog = await openPreview(item, { type: 'mermaid', content })
  expect(await within(dialog).findByText('resources.mermaidError')).toBeInTheDocument()
  expect(mermaid.render).not.toHaveBeenCalled()
  const summary = within(dialog).queryByText('Show source')
  if (showSource) {
    expect(summary).not.toBeNull()
    expect(summary?.closest('details')).not.toHaveAttribute('open')
    expect(summary?.parentElement?.querySelector('pre')?.textContent).toBe(content)
  } else {
    expect(summary).toBeNull()
  }
})

it('does not start live rendering if Mermaid identifies another diagram type', async () => {
  mermaid.detectType.mockReturnValueOnce('sequence')
  mermaid.render.mockClear()
  const dialog = await openPreview(item, { type: 'mermaid', content: chart })
  expect(await within(dialog).findByText('resources.mermaidError')).toBeInTheDocument()
  expect(mermaid.detectType).toHaveBeenCalledWith(chart, expect.any(Object))
  expect(mermaid.render).not.toHaveBeenCalled()
})

it('previews a static flowchart with a circle, semicolon separators, and diagram names in labels', async () => {
  const content = 'flowchart TD; A((Review classDiagram)); A --> B[Read sequenceDiagram; next page]; B --> C[Read flowchart-v2]'
  mermaid.detectType.mockReturnValueOnce('flowchart-v2')
  mermaid.render.mockReset().mockResolvedValueOnce({ svg: diagramSvg })
  const dialog = await openPreview(item, { type: 'mermaid', content })
  expect(await within(dialog).findByRole('img', { name: 'Diagram' })).toBeInTheDocument()
  expect(mermaid.render.mock.calls[0]?.[1]).toBe(content)
})

it('falls back to expandable Mermaid source on a renderer failure', async () => {
  mermaid.render.mockReset().mockRejectedValueOnce(new Error('render error'))
  const dialog = await openPreview(item, { type: 'mermaid', content: chart })
  expect(await within(dialog).findByText('resources.mermaidError')).toBeInTheDocument()
  const summary = within(dialog).getByText('Show source')
  expect(summary.parentElement?.querySelector('pre')?.textContent).toBe(chart)
})

it('ignores a diagram that finishes rendering after closing and opening another resource', async () => {
  let resolveDiagram!: (value: { svg: string }) => void
  const rendering = new Promise<{ svg: string }>(resolve => { resolveDiagram = resolve })
  mermaid.render.mockReset().mockReturnValueOnce(rendering)
  Object.defineProperty(HTMLDialogElement.prototype, 'showModal', { configurable: true, value() { this.setAttribute('open', '') } })
  const other = { ...item, resource_id: 'res-2', title: 'Study notes' }
  vi.stubGlobal('fetch', vi.fn()
    .mockResolvedValueOnce(json({ ...page, items: [item, other] }))
    .mockResolvedValueOnce(json({ type: 'mermaid', content: chart }))
    .mockResolvedValueOnce(json({ type: 'text', content: 'New preview' })))
  render(<ResourceCatalog />)
  const buttons = await screen.findAllByRole('button', { name: 'resources.preview' })
  fireEvent.click(buttons[0])
  await waitFor(() => expect(mermaid.render).toHaveBeenCalledOnce())
  fireEvent(screen.getByRole('dialog'), new Event('close'))
  expect(screen.queryByRole('dialog')).toBeNull()
  fireEvent.click(buttons[1])
  const current = screen.getByRole('dialog')
  expect(await within(current).findByText('New preview')).toBeInTheDocument()
  await act(async () => { resolveDiagram({ svg: diagramSvg }); await rendering })
  expect(within(current).queryByRole('img')).not.toBeInTheDocument()
  expect(within(current).getByText('New preview')).toBeInTheDocument()
})

it('offers a verified HTML lesson a playback link to its exact source message', async () => {
  const resource = { ...item, kind: 'video', subtype: 'html', session_id: 'session a', message_id: 'abc/1' }
  const dialog = await openPreview(resource, { type: 'source', reason: 'video_lesson' })
  expect(await within(dialog).findByText('resources.videoLessonSource')).toBeInTheDocument()
  expect(within(dialog).getByRole('link', { name: 'resources.playInSourceSession' })).toHaveAttribute('href', '/chat/session%20a?message_id=abc%2F1')
  expect(dialog.querySelector('iframe, video, script')).toBeNull()
})

it.each([
  ['wrong reason', 'abc/1', { type: 'source', reason: 'other' }],
  ['extra response fields', 'abc/1', { type: 'source', reason: 'video_lesson', url: '/lessons' }],
  ['missing source message', null, { type: 'source', reason: 'video_lesson' }],
])('does not offer lesson playback for %s', async (_case, message_id, preview) => {
  const dialog = await openPreview({ ...item, kind: 'video', subtype: 'html', message_id }, preview)
  expect(await within(dialog).findByText('resources.unsupported')).toBeInTheDocument()
  expect(within(dialog).queryByRole('link', { name: 'resources.playInSourceSession' })).toBeNull()
})

it('shows the verified-only coverage notice when results are present', async () => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(json({ ...page, history_coverage: 'verified_only' })))
  render(<ResourceCatalog />)
  expect(await screen.findByText('Diagram')).toBeInTheDocument()
  expect(screen.getByText('resources.verifiedOnlyCoverage')).toBeInTheDocument()
})

it('shows the coverage notice for an empty verified-only catalog', async () => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(json({ ...page, items: [], total: 0, counts: { ...page.counts, all: 0, visualization: 0 }, history_coverage: 'verified_only' })))
  render(<ResourceCatalog />)
  expect(await screen.findByText('resources.emptyVerified')).toBeInTheDocument()
  expect(screen.getByText('resources.verifiedOnlyCoverage')).toBeInTheDocument()
  expect(screen.queryByText('resources.empty')).not.toBeInTheDocument()
})

it('keeps the coverage notice when a search has no matches', async () => {
  const fetcher = vi.fn().mockResolvedValueOnce(json({ ...page, history_coverage: 'verified_only' }))
    .mockResolvedValueOnce(json({ ...page, items: [], total: 0, counts: { ...page.counts, all: 0, visualization: 0 }, history_coverage: 'verified_only' }))
  vi.stubGlobal('fetch', fetcher)
  render(<ResourceCatalog />)
  expect(await screen.findByText('Diagram')).toBeInTheDocument()
  fireEvent.change(screen.getByPlaceholderText('resources.search'), { target: { value: 'missing' } })
  expect(await screen.findByText('resources.noMatches')).toBeInTheDocument()
  expect(screen.getByText('resources.verifiedOnlyCoverage')).toBeInTheDocument()
})

it('keeps the coverage notice when a category has no matches', async () => {
  const fetcher = vi.fn().mockResolvedValueOnce(json({ ...page, history_coverage: 'verified_only' }))
    .mockResolvedValueOnce(json({ ...page, items: [], total: 0, history_coverage: 'verified_only' }))
  vi.stubGlobal('fetch', fetcher)
  render(<ResourceCatalog />)
  expect(await screen.findByText('Diagram')).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: /resources\.kinds\.video/ }))
  expect(await screen.findByText('resources.noMatches')).toBeInTheDocument()
  expect(screen.getByText('resources.verifiedOnlyCoverage')).toBeInTheDocument()
})

it.each([undefined, 'other'])('does not show the notice for coverage %s', async coverage => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(json({ ...page, items: [], total: 0, counts: { ...page.counts, all: 0, visualization: 0 }, history_coverage: coverage })))
  render(<ResourceCatalog />)
  expect(await screen.findByText('resources.empty')).toBeInTheDocument()
  expect(screen.queryByText('resources.verifiedOnlyCoverage')).not.toBeInTheDocument()
})

it('shows an HTTP 503 as an error and clears stale coverage until a successful retry', async () => {
  const fetcher = vi.fn().mockResolvedValueOnce(json({ ...page, history_coverage: 'verified_only' }))
    .mockResolvedValueOnce(new Response('Unavailable', { status: 503 }))
    .mockResolvedValueOnce(json(page))
  vi.stubGlobal('fetch', fetcher)
  render(<ResourceCatalog />)
  expect(await screen.findByText('resources.verifiedOnlyCoverage')).toBeInTheDocument()
  fireEvent.change(screen.getByPlaceholderText('resources.search'), { target: { value: 'test' } })
  expect(await screen.findByRole('alert')).toHaveTextContent('resources.loadError')
  expect(screen.queryByText('resources.verifiedOnlyCoverage')).not.toBeInTheDocument()
  expect(screen.queryByText('resources.empty')).not.toBeInTheDocument()
  expect(screen.queryByText('resources.noMatches')).not.toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'resources.retry' }))
  expect(await screen.findByText('Diagram')).toBeInTheDocument()
  expect(screen.queryByText('resources.verifiedOnlyCoverage')).not.toBeInTheDocument()
})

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
  const html = '<div class="example" style="color: red"><h2>Study</h2><p>Read <strong>carefully</strong> <a href="/lessons">here</a></p><table><tr><th>Topic</th><td>Example</td></tr></table><img src="/example.png"></div>'
  const document = { ...item, kind: 'document', subtype: 'html', preview_descriptor: { type: 'file_text' } }
  const fetcher = vi.fn().mockResolvedValueOnce(json({ ...page, items: [document] })).mockResolvedValueOnce(json({ type: 'html', content: html }))
  vi.stubGlobal('fetch', fetcher)
  render(<ResourceCatalog />)
  fireEvent.click(await screen.findByRole('button', { name: 'resources.preview' }))
  const dialog = screen.getByRole('dialog')
  expect(await within(dialog).findByRole('heading', { name: 'Study' })).toBeInTheDocument()
  expect(within(dialog).getByText('carefully').tagName).toBe('STRONG')
  const projected = within(dialog).getByText('carefully').closest('div')!
  expect(projected).toHaveTextContent('here')
  expect(within(projected).getByRole('columnheader', { name: 'Topic' })).toBeInTheDocument()
  expect(within(projected).getByRole('cell', { name: 'Example' })).toBeInTheDocument()
  expect(projected.querySelector('img, iframe, script, style, a')).toBeNull()
  expect(projected.querySelector('[style], [class], [onclick], [href], [src]')).toBeNull()
  expect(within(dialog).getAllByRole('link')).toHaveLength(1)
  expect(within(dialog).getByRole('link', { name: 'Lesson' })).toHaveAttribute('href', '/chat/s1')
  expect(dialog.querySelector('[download], [target]')).toBeNull()
  expect(fetcher).toHaveBeenCalledTimes(2)
})

it.each([
  '<div><section></section></div>',
  '<main><article>  </article></main>',
  '<main></main>',
  '<main><template><p>Hidden</p></template></main>',
  '',
])('falls back to inert source for HTML with no readable projection: %s', async content => {
  Object.defineProperty(HTMLDialogElement.prototype, 'showModal', { configurable: true, value() { this.setAttribute('open', '') } })
  const fetcher = vi.fn().mockResolvedValueOnce(json(page)).mockResolvedValueOnce(json({ type: 'html', content }))
  vi.stubGlobal('fetch', fetcher)
  render(<ResourceCatalog />)
  fireEvent.click(await screen.findByRole('button', { name: 'resources.preview' }))
  const dialog = screen.getByRole('dialog')
  expect(await within(dialog).findByText('resources.inertMarkup')).toBeInTheDocument()
  expect(dialog.querySelector('pre')?.textContent).toBe(content)
  expect(within(dialog).queryByText('resources.missing')).not.toBeInTheDocument()
  expect(within(dialog).queryByText('resources.invalid')).not.toBeInTheDocument()
  expect(fetcher).toHaveBeenCalledTimes(2)
})

it.each(['missing', 'invalid'] as const)('shows a distinct unavailable reason for %s files', async reason => {
  Object.defineProperty(HTMLDialogElement.prototype, 'showModal', { configurable: true, value() { this.setAttribute('open', '') } })
  vi.stubGlobal('fetch', vi.fn().mockResolvedValueOnce(json(page)).mockResolvedValueOnce(json({ type: 'unavailable', reason })))
  render(<ResourceCatalog />)
  fireEvent.click(await screen.findByRole('button', { name: 'resources.preview' }))
  const dialog = screen.getByRole('dialog')
  expect(await within(dialog).findByText(`resources.${reason}`)).toBeInTheDocument()
  expect(within(dialog).queryByText('resources.inertMarkup')).not.toBeInTheDocument()
  expect(dialog.querySelector('pre')).toBeNull()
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
  await act(async () => { resolveOld(json({ ...page, history_coverage: 'verified_only' })); await oldResponse })
  expect(screen.getByText('Current result')).toBeInTheDocument()
  expect(screen.queryByText('resources.verifiedOnlyCoverage')).not.toBeInTheDocument()
  expect(screen.queryByText('Diagram')).not.toBeInTheDocument()
  expect(fetcher.mock.calls[0][1].signal.aborted).toBe(true)
})

it('keeps the new workspace coverage when an old workspace response arrives late', async () => {
  let resolveOld!: (response: Response) => void
  const oldResponse = new Promise<Response>(resolve => { resolveOld = resolve })
  window.history.replaceState({}, '', '/?dt_workspace=old')
  const fetcher = vi.fn().mockReturnValueOnce(oldResponse)
    .mockResolvedValueOnce(json({ ...page, history_coverage: 'verified_only' }))
  vi.stubGlobal('fetch', fetcher)
  const old = render(<ResourceCatalog />)
  old.unmount()
  window.history.replaceState({}, '', '/?dt_workspace=new')
  render(<ResourceCatalog />)
  expect(await screen.findByText('resources.verifiedOnlyCoverage')).toBeInTheDocument()
  await act(async () => { resolveOld(json(page)); await oldResponse })
  expect(screen.getByText('resources.verifiedOnlyCoverage')).toBeInTheDocument()
  expect(fetcher.mock.calls[0][1].signal.aborted).toBe(true)
  expect(new URL(String(fetcher.mock.calls[1][0]), window.location.origin).searchParams.get('dt_workspace')).toBe('new')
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

it('displays and searches for a generated visualization title in the catalog', async () => {
  const generated = { ...item, title: 'Damped harmonic motion', session_title: 'Lesson 17' }
  const legacy = { ...item, resource_id: 'legacy', title: 'SVG' }
  const fetcher = vi.fn().mockResolvedValueOnce(json({ ...page, items: [generated, legacy], total: 2 }))
    .mockResolvedValueOnce(json({ ...page, items: [generated] }))
  vi.stubGlobal('fetch', fetcher)
  render(<ResourceCatalog />)
  expect(await screen.findByText('Damped harmonic motion')).toBeInTheDocument()
  expect(screen.getByText('SVG')).toBeInTheDocument()
  const input = screen.getByPlaceholderText('resources.search')
  fireEvent.change(input, { target: { value: 'Damped' } })
  fireEvent.change(input, { target: { value: 'Damped harmonic motion' } })
  expect(fetcher).toHaveBeenCalledTimes(1)
  await waitFor(() => expect(fetcher).toHaveBeenCalledTimes(2))
  expect(new URL(String(fetcher.mock.calls[1][0]), window.location.origin).searchParams.get('q')).toBe('Damped harmonic motion')
  await waitFor(() => expect(screen.queryByText('SVG')).not.toBeInTheDocument())
  expect(screen.getByText('Damped harmonic motion')).toBeInTheDocument()
})
