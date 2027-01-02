import { render, waitFor } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { UserMessage } from '@/features/chat/messages/ChatMessageList'
import { initI18n } from '@/i18n/init'

initI18n('en')

const question = 'Choose the different sound.\n\nA. **th**ree\nB. **th**is\nC. **th**ink\nD. **th**ank'

describe('chat user message formatting', () => {
  it('preserves emphasized syllables and option line breaks in a solve question', () => {
    const { container } = render(
      <UserMessage
        index={0}
        msg={{ role: 'user', content: question, capability: 'deep_solve' }}
      />,
    )

    const body = container.querySelector('.md-renderer')
    expect(body?.closest('.whitespace-pre-wrap')).toBeNull()
    expect(body).toHaveClass('[&_p]:whitespace-pre-line', '[&>p]:my-1')
    expect(body?.querySelectorAll(':scope > p')).toHaveLength(2)
    expect(Array.from(body?.querySelectorAll('strong') ?? [], (word) => word.textContent))
      .toEqual(['th', 'th', 'th', 'th'])
    expect(body?.textContent).toContain('A. three\nB. this\nC. think\nD. thank')
  })

  it('retains one newline per Markdown hard break', () => {
    const content = ['A. first  ', 'B. second\\', 'C. third', 'D. fourth'].join('\n')
    const { container } = render(
      <UserMessage index={0} msg={{ role: 'user', content, capability: 'deep_solve' }} />,
    )

    const body = container.querySelector('.md-renderer')
    expect(body).toHaveClass('[&_p_br]:hidden')
    const hardBreaks = Array.from(body?.querySelectorAll('p br') ?? [])
    expect(hardBreaks).toHaveLength(2)
    for (const lineBreak of hardBreaks) {
      expect(lineBreak.nextSibling?.textContent).toMatch(/^\n/)
    }
    expect(body?.textContent).toBe('A. first\nB. second\nC. third\nD. fourth')
  })

  it('renders math for a saved solve turn without inserting raw HTML', async () => {
    const content = 'Solve $x^2=4$. <span data-user-injected>Raw HTML</span>'
    const { container } = render(
      <UserMessage
        index={0}
        msg={{
          role: 'user',
          content,
          requestSnapshot: {
            capability: 'deep_solve',
            content,
            enabledTools: [],
            knowledgeBases: [],
            language: 'en',
          },
        }}
      />,
    )

    await waitFor(() => expect(container.querySelector('.katex')).not.toBeNull())
    expect(container.querySelector('[data-user-injected]')).toBeNull()
  })

  it('displays Markdown punctuation literally in ordinary chat', () => {
    const { container } = render(
      <UserMessage index={0} msg={{ role: 'user', content: question, capability: 'chat' }} />,
    )

    expect(container.querySelector('.md-renderer')).toBeNull()
    expect(container.textContent).toContain('A. **th**ree')
  })
})
