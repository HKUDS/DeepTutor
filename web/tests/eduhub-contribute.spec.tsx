import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import { AgentSteps } from '@/components/eduhub/AgentSteps'
import { EduHubContribute } from '@/components/eduhub/EduHubContribute'
import { copyText } from '@/lib/clipboard'
import { downloadText } from '@/lib/download-text'

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, args?: Record<string, unknown>) =>
      args ? `${key} ${Object.values(args).join(' ')}` : key,
  }),
}))
vi.mock('@/components/eduhub/ShareSkillDialog', () => ({
  ShareSkillDialog: ({ name }: { name: string }) => <p>share {name}</p>,
}))
vi.mock('@/lib/clipboard', () => ({ copyText: vi.fn(async () => undefined) }))
vi.mock('@/lib/download-text', () => ({ downloadText: vi.fn() }))
vi.mock('@/lib/skills-api', () => ({ getSkill: vi.fn(async () => ({ content: '# Quiz' })) }))
vi.mock('@/lib/html-pages-api', () => ({ readHtmlPage: vi.fn(async () => '<p>hi</p>') }))

beforeEach(() => vi.clearAllMocks())
const button = (name: string) => screen.getByRole('button', { name })

it('opens the share form for a skill', () => {
  render(<EduHubContribute kind="skill" name="note-quiz" />)
  fireEvent.click(button('eduhub.share.title'))
  expect(screen.getByText('share note-quiz')).toBeVisible()
})

it('hands over the skill file and a prompt that names it', async () => {
  render(<AgentSteps kind="skill" name="note-quiz" />)
  fireEvent.click(button('SKILL.md'))
  await waitFor(() =>
    expect(downloadText).toHaveBeenCalledWith('SKILL.md', '# Quiz', 'text/markdown')
  )
  fireEvent.click(button('eduhub.copyPrompt'))
  expect(await screen.findByRole('button', { name: 'eduhub.copied' })).toBeVisible()
  expect(copyText).toHaveBeenCalledWith('eduhub.prompt.skill note-quiz SKILL.md')
  expect(screen.getByRole('link', { name: 'eduhub.rules' })).toHaveAttribute(
    'href',
    expect.stringContaining('#how-to-submit-a-skill')
  )
})

it('hands over a page, and says so when copying fails', async () => {
  vi.mocked(copyText).mockRejectedValueOnce(new Error('blocked'))
  render(<EduHubContribute kind="html" name="wave" />)
  fireEvent.click(button('eduhub.contribute'))
  fireEvent.click(button('wave.html'))
  await waitFor(() =>
    expect(downloadText).toHaveBeenCalledWith('wave.html', '<p>hi</p>', 'text/html')
  )
  fireEvent.click(button('eduhub.copyPrompt'))
  expect(await screen.findByText('eduhub.failed')).toBeVisible()
})
