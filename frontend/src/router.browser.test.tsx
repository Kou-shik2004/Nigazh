import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'

import { createAppRouter } from '@/router'
import { style } from '@/test/helpers'

async function renderAt(path: string) {
  const router = createAppRouter(createMemoryHistory({ initialEntries: [path] }))
  render(<RouterProvider router={router} />)
  await screen.findByRole('main')
}

describe('the app shell', () => {
  it('has a header, a main area with the page, and a footer', async () => {
    await renderAt('/')

    const header = screen.getByRole('banner')
    expect(within(header).getByRole('link', { name: 'Rowlight' }).getAttribute('href')).toBe('/')
    expect(
      within(screen.getByRole('main')).getByRole('heading', { level: 1, name: 'Rowlight' })
        .textContent,
    ).toBe('Rowlight')
    expect(screen.getByRole('contentinfo')).toBeTruthy()
  })

  // WCAG 3.2.6: help is in the same place on every page.
  it('shows the contact email in the footer as a mail link', async () => {
    await renderAt('/')

    const link = within(screen.getByRole('contentinfo')).getByRole('link', {
      name: 'help@rowlight.invalid',
    })

    expect(link.getAttribute('href')).toBe('mailto:help@rowlight.invalid')
  })

  // WCAG 2.4.1: the first Tab stop skips the header and lands on the page.
  it('has a skip link as the first Tab stop that moves focus to the main area', async () => {
    const user = userEvent.setup()
    await renderAt('/')

    await user.tab()
    const skip = screen.getByRole('link', { name: 'Skip to main content' })
    expect(document.activeElement).toBe(skip)
    await user.keyboard('{Enter}')

    expect(skip.getAttribute('href')).toBe('#main')
    expect(document.activeElement).toBe(screen.getByRole('main'))
  })
})

describe('the skip link, once it shows', () => {
  // DESIGN.md: a control is a 44 px pill with 18 px padding. The `sr-only` clip once took the padding off the focused
  // link: 156 × 18 px, under the 24 px of WCAG 2.5.8.
  it('is a 44 px pill with the 18 px padding of a button', async () => {
    const user = userEvent.setup()
    await renderAt('/')

    await user.tab()
    const skip = screen.getByRole('link', { name: 'Skip to main content' })

    expect(
      style(skip, 'height', 'padding-left', 'padding-right', 'border-top-left-radius'),
    ).toEqual({
      height: '44px',
      'padding-left': '18px',
      'padding-right': '18px',
      'border-top-left-radius': '9999px',
    })
  })

  // `main` takes focus so the next Tab starts in the page; it is a landmark, and a white frame round the whole page is
  // not a focus ring for a control.
  it('moves focus to the main area without drawing a ring round the page', async () => {
    const user = userEvent.setup()
    await renderAt('/')

    await user.tab()
    await user.keyboard('{Enter}')

    expect(style(screen.getByRole('main'), 'outline-style')).toEqual({ 'outline-style': 'none' })
  })
})
