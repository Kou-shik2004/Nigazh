import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import { Card, CardTitle } from '@/components/ui/card'
import { EmptyTitle } from '@/components/ui/empty'

// A title is a heading at the level its place in the page needs: a default, and `level` to change it (04-08's
// full-page states need an h1).
describe('the titles of the card and the empty state', () => {
  it('are an h3 and an h2 unless the page says otherwise', () => {
    render(
      <Card>
        <CardTitle>Card title</CardTitle>
        <EmptyTitle>Empty title</EmptyTitle>
      </Card>,
    )

    expect(screen.getByRole('heading', { level: 3, name: 'Card title' })).toBeTruthy()
    expect(screen.getByRole('heading', { level: 2, name: 'Empty title' })).toBeTruthy()
  })

  it('take the level the page gives them', () => {
    render(
      <>
        <EmptyTitle level={1}>Page title</EmptyTitle>
        <CardTitle level={5}>Deep title</CardTitle>
      </>,
    )

    expect(screen.getByRole('heading', { level: 1, name: 'Page title' })).toBeTruthy()
    expect(screen.getByRole('heading', { level: 5, name: 'Deep title' })).toBeTruthy()
  })

  it('keep their style when the element changes', () => {
    render(<EmptyTitle level={1}>Page title</EmptyTitle>)

    expect(getComputedStyle(screen.getByRole('heading', { level: 1 })).fontSize).toBe('36px')
  })
})
