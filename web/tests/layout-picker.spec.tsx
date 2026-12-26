import { fireEvent, render, screen } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import { LayoutPicker } from '@/components/settings/LayoutPicker'

const stage = vi.hoisted(() => vi.fn())
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }))
vi.mock('@/features/settings/store/useStagedSettings', () => ({
  useStagedSettings: (_key: string, value: unknown) => [value, stage],
}))

beforeEach(() => {
  localStorage.clear()
  stage.mockClear()
})

it('shows the current layout as chosen and drafts another one', () => {
  render(<LayoutPicker />)
  expect(screen.getAllByRole('button')).toHaveLength(3)
  expect(screen.getByRole('button', { name: /layout.focus/ })).toHaveAttribute('aria-pressed', 'true')

  fireEvent.click(screen.getByRole('button', { name: /layout.modern/ }))

  expect(stage).toHaveBeenCalledWith('modern')
})
