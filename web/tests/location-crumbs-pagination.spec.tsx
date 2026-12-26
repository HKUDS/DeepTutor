import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'

import { InstanceCrumb, type CrumbItem } from '@/components/layout/LocationCrumbs'
import { initI18n } from '@/i18n/init'

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn() }),
}))

initI18n('en')

function makeItems(count: number): CrumbItem[] {
  return Array.from({ length: count }, (_, index) => ({
    id: `doc-${index}`,
    label: `Document ${String(index).padStart(2, '0')}`,
  }))
}

describe('InstanceCrumb pagination', () => {
  it('shows a Show more button with count when more than 60 items exist and reveals the rest on click', async () => {
    const items = makeItems(97)
    const onSelect = vi.fn()

    render(
      <InstanceCrumb
        label="Document 00"
        menuLabel="Documents"
        currentId="doc-0"
        load={async () => items}
        onSelect={onSelect}
      />
    )

    fireEvent.click(screen.getByRole('button', { name: 'Document 00' }))

    await waitFor(() => {
      expect(screen.getByRole('menuitem', { name: 'Document 59' })).toBeTruthy()
    })

    expect(screen.queryByRole('menuitem', { name: 'Document 60' })).toBeNull()
    const showMore = screen.getByRole('menuitem', { name: /Show more/i })
    expect(showMore.textContent).toContain('60 / 97')

    fireEvent.click(showMore)

    expect(screen.getByRole('menuitem', { name: 'Document 96' })).toBeTruthy()
    expect(screen.queryByRole('menuitem', { name: /Show more/i })).toBeNull()

    fireEvent.click(screen.getByRole('menuitem', { name: 'Document 96' }))
    expect(onSelect).toHaveBeenCalledWith(items[96])
  })

  it('paginates local filter results beyond 60 and resets when query changes', async () => {
    const items = makeItems(97)

    render(
      <InstanceCrumb
        label="Document 00"
        menuLabel="Documents"
        currentId="doc-0"
        load={async () => items}
      />
    )

    fireEvent.click(screen.getByRole('button', { name: 'Document 00' }))
    await waitFor(() => {
      expect(screen.getByRole('menuitem', { name: 'Document 59' })).toBeTruthy()
    })

    const searchInput = screen.getByRole('textbox', { name: 'Search' })
    fireEvent.change(searchInput, { target: { value: 'Document' } })

    const showMore = screen.getByRole('menuitem', { name: /Show more/i })
    expect(showMore.textContent).toContain('60 / 97')

    fireEvent.click(showMore)
    expect(screen.getByRole('menuitem', { name: 'Document 96' })).toBeTruthy()

    // Changing the query resets the visible window back to 60.
    fireEvent.change(searchInput, { target: { value: 'Doc' } })
    expect(screen.queryByRole('menuitem', { name: 'Document 96' })).toBeNull()
    expect(screen.getByRole('menuitem', { name: /Show more/i }).textContent).toContain('60 / 97')
  })

  it('does not render Show more when total items do not exceed 60', async () => {
    const items = makeItems(5)

    render(
      <InstanceCrumb
        label="Document 00"
        menuLabel="Documents"
        currentId="doc-0"
        load={async () => items}
      />
    )

    fireEvent.click(screen.getByRole('button', { name: 'Document 00' }))
    await waitFor(() => {
      expect(screen.getByRole('menuitem', { name: 'Document 04' })).toBeTruthy()
    })

    expect(screen.queryByRole('menuitem', { name: /Show more/i })).toBeNull()
  })

  it('moves keyboard focus to the first newly revealed row on Enter for partial and final expansions', async () => {
    const user = userEvent.setup()
    const items = makeItems(140)
    const onSelect = vi.fn()

    render(
      <InstanceCrumb
        label="Document 00"
        menuLabel="Documents"
        currentId="doc-0"
        load={async () => items}
        onSelect={onSelect}
      />
    )

    fireEvent.click(screen.getByRole('button', { name: 'Document 00' }))
    await waitFor(() => {
      expect(screen.getByRole('menuitem', { name: 'Document 59' })).toBeTruthy()
      // Wait for the async Search auto-focus effect before moving focus to Show more.
      expect(document.activeElement).toBe(screen.getByRole('textbox', { name: 'Search' }))
    })

    // Partial expansion (60 -> 120): pressing Enter on Show more focuses Document 60.
    const firstShowMore = screen.getByRole('menuitem', { name: /Show more/i })
    expect(firstShowMore.textContent).toContain('60 / 140')
    firstShowMore.focus()
    expect(document.activeElement).toBe(firstShowMore)
    await user.keyboard('{Enter}')

    const doc60 = screen.getByRole('menuitem', { name: 'Document 60' })
    expect(document.activeElement).toBe(doc60)

    await user.keyboard('{ArrowDown}')
    expect(document.activeElement).toBe(screen.getByRole('menuitem', { name: 'Document 61' }))

    // Final expansion (120 -> 140): Show more unmounts and focus moves to Document 120.
    const finalShowMore = screen.getByRole('menuitem', { name: /Show more/i })
    expect(finalShowMore.textContent).toContain('120 / 140')
    finalShowMore.focus()
    await user.keyboard('{Enter}')

    expect(screen.queryByRole('menuitem', { name: /Show more/i })).toBeNull()
    const doc120 = screen.getByRole('menuitem', { name: 'Document 120' })
    expect(document.activeElement).toBe(doc120)

    await user.keyboard('{ArrowDown}')
    expect(document.activeElement).toBe(screen.getByRole('menuitem', { name: 'Document 121' }))

    await user.keyboard('{Enter}')
    expect(onSelect).toHaveBeenCalledWith(items[121])
  })
})
