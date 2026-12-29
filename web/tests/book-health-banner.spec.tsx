import { render, screen } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import BookHealthBanner from '@/app/(shell)/(workspace)/learning/books/components/BookHealthBanner'

const health = vi.hoisted(() => vi.fn())
vi.mock('@/lib/book-api', () => ({ bookApi: { health } }))
vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}))

it('distinguishes local animation deadlines from provider failures', async () => {
  health.mockResolvedValue({
    generation: { failed_blocks: 1, failure_categories: { animation_repair_timeout: 1 } },
  })
  render(<BookHealthBanner bookId="book" refreshKey={1} />)
  expect(
    await screen.findByText('Animation code repair exceeded the local time limit.')
  ).toBeInTheDocument()
  expect(screen.queryByText(/model provider/i)).not.toBeInTheDocument()
})
