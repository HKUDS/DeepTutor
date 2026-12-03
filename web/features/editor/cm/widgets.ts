import { WidgetType, type EditorView } from '@codemirror/view'
import katex from 'katex'
import { safeNoteUrl } from '../../notes/model/urls'

export class TaskCheckboxWidget extends WidgetType {
  constructor(
    readonly checked: boolean,
    readonly pos: number
  ) {
    super()
  }

  override eq(other: TaskCheckboxWidget): boolean {
    return other.checked === this.checked && other.pos === this.pos
  }

  override toDOM(view: EditorView): HTMLElement {
    const input = document.createElement('input')
    input.type = 'checkbox'
    input.className = 'cm-dt-checkbox'
    input.checked = this.checked
    input.setAttribute('aria-label', this.checked ? 'Checked task' : 'Unchecked task')
    input.addEventListener('mousedown', event => {
      if (event.button === 0) {
        event.preventDefault()
      }
    })
    input.addEventListener('change', () => {
      if (view.state.readOnly) return
      const next = input.checked ? '[x]' : '[ ]'
      view.dispatch({
        changes: { from: this.pos, to: this.pos + 3, insert: next },
      })
    })
    return input
  }

  override ignoreEvent(): boolean {
    return true
  }
}

export class BulletMarkerWidget extends WidgetType {
  override eq(): boolean {
    return true
  }

  override toDOM(): HTMLElement {
    const span = document.createElement('span')
    span.className = 'cm-dt-bullet'
    span.setAttribute('aria-hidden', 'true')
    span.textContent = '•'
    return span
  }
}

export class HrWidget extends WidgetType {
  override eq(): boolean {
    return true
  }

  override toDOM(): HTMLElement {
    const wrap = document.createElement('div')
    wrap.className = 'cm-dt-hr-wrap'
    wrap.setAttribute('aria-hidden', 'true')
    const hr = document.createElement('hr')
    hr.className = 'cm-dt-hr'
    wrap.appendChild(hr)
    return wrap
  }
}

function attachWidgetClickToEdit(
  el: HTMLElement,
  view: EditorView,
  editPos: number
): void {
  let downX = 0
  let downY = 0
  let tracking = false

  el.addEventListener('mousedown', event => {
    if (event.button !== 0) {
      tracking = false
      return
    }
    tracking = true
    downX = event.clientX
    downY = event.clientY
  })

  el.addEventListener('click', event => {
    if (!tracking || view.state.readOnly || event.button !== 0 || event.shiftKey) return
    tracking = false
    const moved =
      Math.hypot(event.clientX - downX, event.clientY - downY) > 5
    if (moved || !view.state.selection.main.empty) return
    view.dispatch({
      selection: { anchor: editPos },
    })
    view.focus()
  })
}

export class MathWidget extends WidgetType {
  constructor(
    readonly formula: string,
    readonly displayMode: boolean,
    readonly editPos: number
  ) {
    super()
  }

  override eq(other: MathWidget): boolean {
    return (
      other.formula === this.formula &&
      other.displayMode === this.displayMode &&
      other.editPos === this.editPos
    )
  }

  override toDOM(view: EditorView): HTMLElement {
    const el = document.createElement(this.displayMode ? 'div' : 'span')
    el.className = this.displayMode ? 'cm-dt-math-block' : 'cm-dt-math-inline'
    try {
      el.innerHTML = katex.renderToString(this.formula.trim() || '\\;', {
        displayMode: this.displayMode,
        throwOnError: false,
        trust: false,
      })
    } catch {
      el.textContent = this.displayMode ? `$$\n${this.formula}\n$$` : `$${this.formula}$`
    }
    attachWidgetClickToEdit(el, view, this.editPos)
    return el
  }

  override ignoreEvent(): boolean {
    return true
  }
}

export class ImageWidget extends WidgetType {
  constructor(
    readonly alt: string,
    readonly url: string,
    readonly editPos: number
  ) {
    super()
  }

  override eq(other: ImageWidget): boolean {
    return (
      other.alt === this.alt &&
      other.url === this.url &&
      other.editPos === this.editPos
    )
  }

  override toDOM(view: EditorView): HTMLElement {
    const safe = safeNoteUrl(this.url)
    const figure = document.createElement('figure')
    figure.className = 'cm-dt-image-block'

    if (safe) {
      const img = document.createElement('img')
      img.src = safe
      img.alt = this.alt || ''
      img.loading = 'lazy'
      img.addEventListener('error', () => {
        img.style.display = 'none'
        const fallback = document.createElement('div')
        fallback.className = 'cm-dt-image-error'
        fallback.textContent = this.alt || this.url
        figure.appendChild(fallback)
      })
      figure.appendChild(img)
    } else {
      const fallback = document.createElement('div')
      fallback.className = 'cm-dt-image-error'
      fallback.textContent = this.alt || this.url
      figure.appendChild(fallback)
    }

    if (this.alt) {
      const caption = document.createElement('figcaption')
      caption.textContent = this.alt
      figure.appendChild(caption)
    }

    attachWidgetClickToEdit(figure, view, this.editPos)

    return figure
  }

  override ignoreEvent(): boolean {
    return true
  }
}

export class TableWidget extends WidgetType {
  constructor(
    readonly rows: string[][],
    readonly editPos: number
  ) {
    super()
  }

  override eq(other: TableWidget): boolean {
    return (
      other.editPos === this.editPos &&
      JSON.stringify(other.rows) === JSON.stringify(this.rows)
    )
  }

  override toDOM(view: EditorView): HTMLElement {
    const wrap = document.createElement('div')
    wrap.className = 'cm-dt-table-wrap'

    const table = document.createElement('table')
    table.className = 'cm-dt-table'

    const [header, ...body] = this.rows
    if (header) {
      const thead = document.createElement('thead')
      const tr = document.createElement('tr')
      for (const cell of header) {
        const th = document.createElement('th')
        th.textContent = cell
        tr.appendChild(th)
      }
      thead.appendChild(tr)
      table.appendChild(thead)
    }

    if (body.length) {
      const tbody = document.createElement('tbody')
      for (const row of body) {
        const tr = document.createElement('tr')
        for (const cell of row) {
          const td = document.createElement('td')
          td.textContent = cell
          tr.appendChild(td)
        }
        tbody.appendChild(tr)
      }
      table.appendChild(tbody)
    }

    wrap.appendChild(table)
    attachWidgetClickToEdit(wrap, view, this.editPos)
    return wrap
  }

  override ignoreEvent(): boolean {
    return true
  }
}

let mermaidRenderSeq = 0
const mermaidSvgCache = new Map<string, string>()

export class MermaidWidget extends WidgetType {
  constructor(
    readonly code: string,
    readonly editPos: number
  ) {
    super()
  }

  override eq(other: MermaidWidget): boolean {
    return other.code === this.code && other.editPos === this.editPos
  }

  override toDOM(view: EditorView): HTMLElement {
    const wrap = document.createElement('div')
    wrap.className = 'cm-dt-mermaid-block'

    const canvas = document.createElement('div')
    canvas.className = 'cm-dt-mermaid-canvas'
    wrap.appendChild(canvas)

    const cached = mermaidSvgCache.get(this.code)
    if (cached) {
      canvas.innerHTML = cached
    } else {
      canvas.textContent = 'Mermaid'
      void import('mermaid')
        .then(async mod => {
          const mermaid = mod.default
          mermaid.initialize({ startOnLoad: false, securityLevel: 'strict' })
          mermaidRenderSeq += 1
          const id = `cm-dt-mermaid-${mermaidRenderSeq}`
          const { svg } = await mermaid.render(id, this.code)
          mermaidSvgCache.set(this.code, svg)
          if (canvas.isConnected) {
            canvas.innerHTML = svg
          }
        })
        .catch(() => {
          if (canvas.isConnected) {
            canvas.textContent = this.code
          }
        })
    }

    attachWidgetClickToEdit(wrap, view, this.editPos)

    return wrap
  }

  override ignoreEvent(): boolean {
    return true
  }
}

type CalloutTone = 'note' | 'tip' | 'warning' | 'danger' | 'quote' | 'success' | 'example'

const CALLOUT_TONE_MAP: Record<string, CalloutTone> = {
  note: 'note',
  info: 'note',
  todo: 'note',
  abstract: 'tip',
  summary: 'tip',
  tip: 'tip',
  hint: 'tip',
  important: 'tip',
  warning: 'warning',
  caution: 'warning',
  attention: 'warning',
  danger: 'danger',
  error: 'danger',
  bug: 'danger',
  fail: 'danger',
  quote: 'quote',
  cite: 'quote',
  success: 'success',
  check: 'success',
  done: 'success',
  example: 'example',
  question: 'warning',
}

const CALLOUT_ICON_PATHS: Record<CalloutTone, string> = {
  note: '<circle cx="12" cy="12" r="9"/><path d="M12 16v-4"/><path d="M12 8h.01"/>',
  tip: '<path d="M9 18h6"/><path d="M10 22h4"/><path d="M15.09 14c.18-.98.65-1.74 1.41-2.5A4.65 4.65 0 0 0 18 8 6 6 0 0 0 6 8c0 1 .23 2.23 1.5 3.5A4.61 4.61 0 0 1 8.91 14"/>',
  warning: '<path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3Z"/><path d="M12 9v4"/><path d="M12 17h.01"/>',
  danger: '<polygon points="7.86 2 16.14 2 22 7.86 22 16.14 16.14 22 7.86 22 2 16.14 2 7.86 7.86 2"/><line x1="12" x2="12" y1="8" y2="12"/><line x1="12" x2="12.01" y1="16" y2="16"/>',
  quote: '<path d="M3 21c3 0 7-1 7-8V5c0-1.25-.756-2.017-2-2H4c-1.25 0-2 .75-2 1.972V11c0 1.25.75 2 2 2 1 0 1 0 1 1v1c0 1-1 2-2 2s-1 .008-1 1.031V20c0 1 0 1 1 1z"/><path d="M15 21c3 0 7-1 7-8V5c0-1.25-.757-2.017-2-2h-4c-1.25 0-2 .75-2 1.972V11c0 1.25.75 2 2 2h.75c0 2.25.25 4-2.75 4v3c0 1 0 1 1 1z"/>',
  success: '<polyline points="20 6 9 17 4 12"/>',
  example: '<line x1="8" x2="21" y1="6" y2="6"/><line x1="8" x2="21" y1="12" y2="12"/><line x1="8" x2="21" y1="18" y2="18"/><line x1="3" x2="3.01" y1="6" y2="6"/><line x1="3" x2="3.01" y1="12" y2="12"/><line x1="3" x2="3.01" y1="18" y2="18"/>',
}

function appendInlineMarkdownNodes(parent: HTMLElement, text: string): void {
  const tokenRe = /(\*\*[^*]+\*\*|\*[^*\n]+\*|`[^`]+`)/g
  let lastIndex = 0
  for (const match of text.matchAll(tokenRe)) {
    const idx = match.index ?? 0
    if (idx > lastIndex) {
      parent.appendChild(document.createTextNode(text.slice(lastIndex, idx)))
    }
    const token = match[0]
    if (token.startsWith('**') && token.endsWith('**')) {
      const strong = document.createElement('strong')
      strong.textContent = token.slice(2, -2)
      parent.appendChild(strong)
    } else if (token.startsWith('*') && token.endsWith('*')) {
      const em = document.createElement('em')
      em.textContent = token.slice(1, -1)
      parent.appendChild(em)
    } else if (token.startsWith('`') && token.endsWith('`')) {
      const code = document.createElement('code')
      code.textContent = token.slice(1, -1)
      parent.appendChild(code)
    }
    lastIndex = idx + token.length
  }
  if (lastIndex < text.length) {
    parent.appendChild(document.createTextNode(text.slice(lastIndex)))
  }
}

export class CalloutWidget extends WidgetType {
  constructor(
    readonly calloutType: string,
    readonly title: string,
    readonly bodyLines: string[],
    readonly editPos: number
  ) {
    super()
  }

  override eq(other: CalloutWidget): boolean {
    return (
      other.calloutType === this.calloutType &&
      other.title === this.title &&
      other.editPos === this.editPos &&
      other.bodyLines.length === this.bodyLines.length &&
      other.bodyLines.every((line, idx) => line === this.bodyLines[idx])
    )
  }

  override toDOM(view: EditorView): HTMLElement {
    const lowerType = this.calloutType.toLowerCase()
    const tone: CalloutTone = CALLOUT_TONE_MAP[lowerType] ?? 'note'
    const card = document.createElement('div')
    card.className = `cm-dt-callout cm-dt-callout--${tone}`
    card.setAttribute('data-callout', lowerType)

    const header = document.createElement('div')
    header.className = 'cm-dt-callout-title'

    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg')
    svg.setAttribute('width', '15')
    svg.setAttribute('height', '15')
    svg.setAttribute('viewBox', '0 0 24 24')
    svg.setAttribute('fill', 'none')
    svg.setAttribute('stroke', 'currentColor')
    svg.setAttribute('stroke-width', '2')
    svg.setAttribute('stroke-linecap', 'round')
    svg.setAttribute('stroke-linejoin', 'round')
    svg.setAttribute('aria-hidden', 'true')
    svg.innerHTML = CALLOUT_ICON_PATHS[tone]
    header.appendChild(svg)

    const titleSpan = document.createElement('span')
    titleSpan.textContent =
      this.title.trim() ||
      `${lowerType.charAt(0).toUpperCase()}${lowerType.slice(1)}`
    header.appendChild(titleSpan)
    card.appendChild(header)

    if (this.bodyLines.length > 0) {
      const body = document.createElement('div')
      body.className = 'cm-dt-callout-body'
      let currentList: HTMLUListElement | null = null

      for (const rawLine of this.bodyLines) {
        const bulletMatch = /^\s*[-*+]\s+(.*)$/.exec(rawLine)
        if (bulletMatch) {
          if (!currentList) {
            currentList = document.createElement('ul')
            body.appendChild(currentList)
          }
          const li = document.createElement('li')
          appendInlineMarkdownNodes(li, bulletMatch[1])
          currentList.appendChild(li)
        } else {
          currentList = null
          if (!rawLine.trim()) {
            const spacer = document.createElement('div')
            spacer.className = 'cm-dt-callout-spacer'
            body.appendChild(spacer)
          } else {
            const p = document.createElement('p')
            appendInlineMarkdownNodes(p, rawLine)
            body.appendChild(p)
          }
        }
      }

      card.appendChild(body)
    }

    attachWidgetClickToEdit(card, view, this.editPos)
    return card
  }

  override ignoreEvent(): boolean {
    return true
  }
}
