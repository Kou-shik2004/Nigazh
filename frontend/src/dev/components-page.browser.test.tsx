import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'

import { createQueryClient } from '@/lib/query-client'
import { createAppRouter } from '@/router'
import { must } from '@/test/helpers'

async function renderPage() {
  const router = createAppRouter({
    queryClient: createQueryClient(),
    history: createMemoryHistory({ initialEntries: ['/dev/components'] }),
  })
  render(<RouterProvider router={router} />)
  await screen.findByRole('heading', { level: 1, name: 'Components' })
}

function variantGroup(variant: string) {
  return within(screen.getByRole('group', { name: `variant="${variant}"` }))
}

function stateButton(variant: string, state: string, name: string) {
  const figure = variantGroup(variant).getByRole('figure', { name: state })
  return within(figure).getByRole('button', { name })
}

describe('the component page', () => {
  it('has a section for every component and reference', async () => {
    await renderPage()

    const names = screen.getAllByRole('heading', { level: 2 }).map((heading) => heading.textContent)

    expect(names).toEqual([
      'Buttons',
      'Disabled with a reason',
      'Icon button',
      'Cards',
      'Date tab',
      'Empty',
      'Loading',
      'Toast',
      'Seat map',
      'Confirm dialog',
      'Type',
      'Colour',
      'Not built yet',
    ])
  })

  it.each(['primary', 'secondary', 'destructive', 'link'])(
    'shows the %s button in six named states',
    async (variant) => {
      await renderPage()

      const states = variantGroup(variant)
        .getAllByRole('figure')
        .map((figure) => figure.querySelector('figcaption')?.textContent)

      expect(states).toEqual(['Idle', 'Hover', 'Focus', 'Pressed', 'Disabled', 'Loading'])
    },
  )

  it.each(['primary', 'secondary', 'destructive', 'link'])(
    'shows the %s button idle, disabled and loading',
    async (variant) => {
      await renderPage()

      const idle = stateButton(variant, 'Idle', 'Continue') as HTMLButtonElement
      const disabled = stateButton(variant, 'Disabled', 'Unavailable') as HTMLButtonElement
      // The name is the text alone: the spinner is a picture, so a screen reader does not say "Loading Saving".
      const loading = stateButton(variant, 'Loading', 'Saving') as HTMLButtonElement

      expect(idle.disabled).toBe(false)
      expect(disabled.disabled).toBe(true)
      // Loading is not a native disabled button: it keeps keyboard focus when a submit starts.
      expect(loading.disabled).toBe(false)
      expect(loading.getAttribute('aria-disabled')).toBe('true')
      expect(loading.getAttribute('aria-busy')).toBe('true')
      expect(within(loading).queryByRole('status')).toBeNull()
    },
  )

  it('keeps keyboard focus on a loading button', async () => {
    const user = userEvent.setup()
    await renderPage()
    const loading = stateButton('primary', 'Loading', 'Saving')

    loading.focus()

    expect(document.activeElement).toBe(loading)
    await user.keyboard('{Enter}')
    expect(document.activeElement).toBe(loading)
  })

  it('does not make the pinned hover, focus and pressed pictures tab stops', async () => {
    await renderPage()

    for (const state of ['Hover', 'Focus', 'Pressed']) {
      expect(stateButton('primary', state, 'Continue').tabIndex).toBe(-1)
    }
  })

  it('gives a disabled button its reason as text it is described by', async () => {
    await renderPage()
    const button = within(
      must(
        screen
          .getByRole('heading', { level: 2, name: 'Disabled with a reason' })
          .closest('section'),
      ),
    ).getByRole('button', { name: 'Continue' })

    const reason = document.getElementById(button.getAttribute('aria-describedby') ?? '')

    expect(button.getAttribute('aria-disabled')).toBe('true')
    expect(reason?.textContent).toBe('Choose a Seat first.')
  })

  // Base UI's tooltip is a visual label: the button's own `aria-label` is its name, and the popup has no role.
  it('names the icon button and shows its tooltip on hover only', async () => {
    const user = userEvent.setup()
    await renderPage()
    expect(screen.queryByText('Copy request ID')).toBeNull()

    await user.hover(screen.getByRole('button', { name: 'Copy request ID' }))

    expect((await screen.findByText('Copy request ID')).textContent).toBe('Copy request ID')
  })

  it('shows the tooltip on keyboard focus too', async () => {
    const user = userEvent.setup()
    await renderPage()
    const button = screen.getByRole('button', { name: 'Copy request ID' })

    while (document.activeElement !== button) {
      await user.tab()
    }

    expect((await screen.findByText('Copy request ID')).textContent).toBe('Copy request ID')
  })

  it('shows a raised card inside a card, each title at its own heading level', async () => {
    await renderPage()

    expect(screen.getByRole('heading', { level: 3, name: 'Card' })).toBeTruthy()
    expect(screen.getByRole('heading', { level: 4, name: 'Raised card' })).toBeTruthy()
  })

  it('shows the date tab on the corner of a poster-shaped box', async () => {
    await renderPage()

    const date = screen.getByText('12 Dec')

    expect(date.tagName).toBe('TIME')
    expect(date.getAttribute('datetime')).toBe('2026-12-12')
    expect(date.parentElement?.getBoundingClientRect().top).toBe(date.getBoundingClientRect().top)
    expect(date.parentElement?.getBoundingClientRect().left).toBe(date.getBoundingClientRect().left)
  })

  it('shows both empty states with their titles as headings', async () => {
    await renderPage()

    expect(screen.getByRole('heading', { level: 3, name: 'Nothing here yet' })).toBeTruthy()
    expect(screen.getByRole('heading', { level: 3, name: 'Something went wrong' })).toBeTruthy()
  })

  it('shows a spinner and a skeleton as the loading states', async () => {
    await renderPage()

    const loading = within(screen.getByRole('group', { name: 'Loading states' }))

    expect(loading.getByRole('status', { name: 'Loading' })).toBeTruthy()
    expect(loading.getByRole('region', { name: 'Loading content' }).getAttribute('aria-busy')).toBe(
      'true',
    )
  })

  it('lists the ten type styles and the eighteen colours of DESIGN.md', async () => {
    await renderPage()

    expect(
      within(must(screen.getByRole('heading', { name: 'Type' }).closest('section'))).getAllByRole(
        'term',
      ),
    ).toHaveLength(10)
    expect(
      within(must(screen.getByRole('heading', { name: 'Colour' }).closest('section'))).getAllByRole(
        'listitem',
      ),
    ).toHaveLength(18)
  })

  it.each([
    ['Show success toast', 'Saved'],
    ['Show error toast', 'Could not save'],
  ])('%s shows its toast', async (buttonName, toastText) => {
    const user = userEvent.setup()
    await renderPage()

    await user.click(screen.getByRole('button', { name: buttonName }))

    expect((await screen.findByText(toastText)).textContent).toBe(toastText)
  })
})
