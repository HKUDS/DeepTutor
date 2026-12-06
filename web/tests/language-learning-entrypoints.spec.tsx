import { fireEvent, render, screen } from '@testing-library/react'
import { beforeAll, expect, it, vi } from 'vitest'
import LanguageLearningPage from '@/app/(workspace)/learning/language/page'
import ListeningPage from '@/app/(workspace)/learning/language/listening/page'
import SpeakingPage from '@/app/(workspace)/learning/language/speaking/page'
import ReadingPage from '@/app/(workspace)/learning/language/reading/page'
import WritingPage from '@/app/(workspace)/learning/language/writing/page'
import { PageBar } from '@/components/sidebar/PageBar'
import { ensureLanguage, initI18n } from '@/i18n/init'

vi.mock('next/navigation', () => ({ usePathname: () => '/learning/language' }))
vi.mock('@/hooks/useAuthStatus', () => ({ useAuthStatus: () => ({ learningPolicy: null }) }))
vi.mock('@/hooks/useDevice', () => ({ useDevice: () => ({ isMobile: false }) }))
vi.mock('@/features/capabilities/useCapabilityCatalog', () => ({
  useCapabilityFilter: () => null,
}))

const routes = [
  { slug: 'listening', label: '听力', Page: ListeningPage },
  { slug: 'speaking', label: '口语', Page: SpeakingPage },
  { slug: 'reading', label: '阅读', Page: ReadingPage },
  { slug: 'writing', label: '写作', Page: WritingPage },
]

beforeAll(async () => {
  const i18n = initI18n('zh')
  await ensureLanguage('zh')
  await i18n.changeLanguage('zh')
})

it('links from language learning to all four modules and back to new learning', () => {
  render(<LanguageLearningPage />)
  expect(screen.getByRole('heading', { level: 1, name: '语言学习' })).toBeVisible()
  expect(screen.getByRole('link', { name: '新建学习' })).toHaveAttribute('href', '/learning/new')
  for (const { slug, label } of routes) {
    expect(screen.getByRole('link', { name: label })).toHaveAttribute(
      'href',
      `/learning/language/${slug}`
    )
  }
})

it('shows Language Learning as the active feature in the page bar', () => {
  render(<PageBar />)
  fireEvent.click(screen.getByRole('button', { name: '语言学习' }))
  expect(screen.getByRole('menuitem', { name: '语言学习' })).toHaveAttribute('aria-current', 'page')
  expect(screen.getByRole('menuitem', { name: '全部学习' })).toHaveAttribute('href', '/learning')
})

it.each(routes)('opens $slug as a standalone page with a return to the chooser', ({ label, Page }) => {
  render(<Page />)
  expect(screen.getByRole('heading', { level: 1, name: label })).toBeVisible()
  expect(screen.getByText('敬请期待')).toBeVisible()
  expect(screen.getByRole('link', { name: '语言学习' })).toHaveAttribute('href', '/learning/language')
})
