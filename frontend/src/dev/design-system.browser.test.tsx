import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { toast } from 'sonner'
import { afterEach, describe, expect, it } from 'vitest'
import { commands, userEvent as pointer } from 'vitest/browser'

import { createQueryClient } from '@/lib/query-client'
import { useThemeStore } from '@/lib/theme'
import { createAppRouter } from '@/router'
import { must, style } from '@/test/helpers'

// The look of the components as a person sees it: computed styles in a real browser. Every expected colour is a hex
// value of frontend/DESIGN.md converted to rgb by hand; every size and font is the value DESIGN.md names. These are the
// dark theme's values; the light theme and the switch are tested in `theme.browser.test.tsx`.
async function renderPage() {
  useThemeStore.getState().choose('dark')
  const router = createAppRouter({
    queryClient: createQueryClient(),
    history: createMemoryHistory({ initialEntries: ['/dev/components'] }),
  })
  render(<RouterProvider router={router} />)
  await screen.findByRole('heading', { level: 1, name: 'Components' })
}

// The button of one cell of the state grid: a variant (its fieldset) and a state (its figure caption).
function stateButton(variant: string, state: string) {
  const group = within(screen.getByRole('group', { name: `variant="${variant}"` }))
  return must(group.getByRole('figure', { name: state }).querySelector('button'))
}

function spinner() {
  return must(document.querySelector('[data-slot=spinner]'))
}

const HANKEN = '"Hanken Grotesk", "Hanken Grotesk Fallback", sans-serif'
const SOFIA = '"Sofia Sans Extra Condensed", "Sofia Sans Extra Condensed Fallback", sans-serif'

afterEach(async () => {
  useThemeStore.getState().choose('system')
  await commands.emulateReducedMotion(false)
})

describe('the buttons', () => {
  it.each([
    ['primary', 'rgb(255, 79, 154)', 'rgb(20, 4, 11)'],
    ['secondary', 'rgb(24, 24, 24)', 'rgb(245, 245, 245)'],
    ['destructive', 'rgb(255, 106, 92)', 'rgb(26, 5, 3)'],
    ['link', 'rgba(0, 0, 0, 0)', 'rgb(255, 79, 154)'],
  ])('%s has its colours', async (variant, background, color) => {
    await renderPage()

    expect(style(stateButton(variant, 'Idle'), 'background-color', 'color')).toEqual({
      'background-color': background,
      color,
    })
  })

  it('is a 44 px pill with an 18 px side padding and a 14 px label in the text face', async () => {
    await renderPage()

    expect(
      style(
        stateButton('primary', 'Idle'),
        'height',
        'border-top-left-radius',
        'padding-left',
        'padding-right',
        'font-family',
        'font-size',
        'font-weight',
      ),
    ).toEqual({
      height: '44px',
      'border-top-left-radius': '9999px',
      'padding-left': '18px',
      'padding-right': '18px',
      'font-family': HANKEN,
      'font-size': '14px',
      'font-weight': '600',
    })
  })

  // DESIGN.md, `link`: label-lg, Hanken Grotesk 14 px 600.
  it('sets the link variant in the 14 px text face', async () => {
    await renderPage()

    expect(
      style(stateButton('link', 'Idle'), 'font-family', 'font-size', 'font-weight', 'line-height'),
    ).toEqual({
      'font-family': HANKEN,
      'font-size': '14px',
      'font-weight': '600',
      'line-height': '19.6px',
    })
  })

  it('has a secondary edge in the field-edge colour', async () => {
    await renderPage()

    expect(style(stateButton('secondary', 'Idle'), 'border-top-color', 'border-top-width')).toEqual(
      {
        'border-top-color': 'rgb(113, 113, 122)',
        'border-top-width': '1px',
      },
    )
  })

  // WCAG 2.5.8 asks for 24 px; DESIGN.md (Layout) asks for 44 px.
  it('makes every button at least 44 px tall, and the icon button 44 px wide', async () => {
    await renderPage()

    // The layout's size: the pinned pressed button is drawn at 97%, and its target is still the whole button.
    const sizes = screen.getAllByRole('button').map((button) => ({
      name: button.textContent || button.getAttribute('aria-label'),
      width: button.offsetWidth,
      height: button.offsetHeight,
    }))

    expect(sizes.filter((size) => size.height < 44)).toEqual([])
    expect(sizes.find((size) => size.name === 'Copy request ID')).toEqual({
      name: 'Copy request ID',
      width: 44,
      height: 44,
    })
  })

  it('turns a disabled primary button neutral, dims the others, and keeps a loading one full', async () => {
    await renderPage()

    expect(
      style(stateButton('primary', 'Disabled'), 'background-color', 'color', 'opacity'),
    ).toEqual({
      'background-color': 'rgb(32, 32, 32)',
      color: 'rgb(161, 161, 170)',
      opacity: '1',
    })
    expect(style(stateButton('secondary', 'Disabled'), 'opacity')).toEqual({ opacity: '0.5' })
    expect(style(stateButton('primary', 'Loading'), 'background-color', 'opacity')).toEqual({
      'background-color': 'rgb(255, 79, 154)',
      opacity: '1',
    })
  })
})

describe('the pinned states', () => {
  // `data-preview` shows a state with no pointer, so the page can be photographed. The pinned look must be the real
  // look: the same colour a pointer gives (read after the 120 ms transition), the same ring, a 1 px press.
  it('shows on the pinned hover button the look a real pointer gives', async () => {
    await renderPage()
    const pinned = stateButton('primary', 'Hover')

    await expect
      .poll(() => style(pinned, 'filter', 'translate'))
      .toEqual({ filter: 'brightness(1.1)', translate: '0px -2px' })
  })

  it('shows the white focus ring on the pinned focus button without focusing it', async () => {
    await renderPage()
    const pinned = stateButton('primary', 'Focus')

    expect(document.activeElement).not.toBe(pinned)
    expect(
      style(pinned, 'outline-color', 'outline-width', 'outline-style', 'outline-offset'),
    ).toEqual({
      'outline-color': 'rgb(255, 255, 255)',
      'outline-width': '2px',
      'outline-style': 'solid',
      'outline-offset': '2px',
    })
  })

  it('shrinks the pinned pressed button to 97%', async () => {
    await renderPage()

    await expect.poll(() => getComputedStyle(stateButton('primary', 'Pressed')).scale).toBe('0.97')
    expect(getComputedStyle(stateButton('primary', 'Idle')).scale).toBe('none')
  })
})

describe('the other components', () => {
  it('draws the cards on their surfaces with an 18 px corner and 16 px padding', async () => {
    await renderPage()

    const card = must(screen.getByRole('heading', { name: 'Card' }).closest('[data-slot=card]'))
    const raised = must(
      screen.getByRole('heading', { name: 'Raised card' }).closest('[data-slot=card]'),
    )

    expect(
      style(card, 'background-color', 'border-top-left-radius', 'padding-top', 'box-shadow'),
    ).toEqual({
      'background-color': 'rgb(24, 24, 24)',
      'border-top-left-radius': '18px',
      'padding-top': '16px',
      'box-shadow': 'none',
    })
    expect(style(raised, 'background-color')).toEqual({ 'background-color': 'rgb(32, 32, 32)' })
  })

  it('draws the date tab in the accent with 8 px corners and a 26 px headline', async () => {
    await renderPage()

    expect(
      style(
        screen.getByText('12 Dec'),
        'background-color',
        'color',
        'border-top-left-radius',
        'font-family',
        'font-size',
        'font-weight',
      ),
    ).toEqual({
      'background-color': 'rgb(255, 79, 154)',
      color: 'rgb(20, 4, 11)',
      'border-top-left-radius': '8px',
      'font-family': SOFIA,
      'font-size': '26px',
      'font-weight': '800',
    })
  })

  it('colours the error icon with the status colour', async () => {
    await renderPage()

    const empty = must(screen.getByText('Something went wrong').closest('[data-slot=empty]'))
    const media = must(empty.querySelector('[data-slot=empty-media]'))

    expect(style(media, 'color')).toEqual({ color: 'rgb(255, 106, 92)' })
  })

  // DESIGN.md: "Nothing else is pink". The success icon is in the text colour, the error icon in the status colour.
  it('draws the toast icons in the text colour and the status colour, never the accent', async () => {
    const user = userEvent.setup()
    await renderPage()

    await user.click(screen.getByRole('button', { name: 'Show success toast' }))
    await user.click(screen.getByRole('button', { name: 'Show error toast' }))
    const toasts = await screen.findAllByRole('listitem')
    const icons = toasts
      .filter((toast) => toast.hasAttribute('data-sonner-toast'))
      .map((toast) => must(style(must(toast.querySelector('svg')), 'color').color))

    expect(icons.toSorted((a, b) => a.localeCompare(b))).toEqual([
      'rgb(245, 245, 245)',
      'rgb(255, 106, 92)',
    ])

    // Sonner keeps its toasts in a store that outlives the test, and a toast is a tab stop: dismiss them, or the next
    // test finds them in its page.
    toast.dismiss()
    await expect.poll(() => document.querySelectorAll('[data-sonner-toast]').length).toBe(0)
  })

  it('fades the tooltip in at 120 ms, a duration of the Motion list', async () => {
    const user = userEvent.setup()
    await renderPage()

    await user.hover(screen.getByRole('button', { name: 'Copy request ID' }))
    const popup = await screen.findByText('Copy request ID')

    expect(style(popup, 'animation-duration')).toEqual({ 'animation-duration': '0.12s' })
  })
})

describe('the page', () => {
  it('sets the body in the text face on the black page', async () => {
    await renderPage()

    expect(
      style(
        document.body,
        'background-color',
        'color',
        'font-family',
        'font-size',
        'font-weight',
        'line-height',
      ),
    ).toEqual({
      'background-color': 'rgb(18, 18, 18)',
      color: 'rgb(245, 245, 245)',
      'font-family': HANKEN,
      'font-size': '16px',
      'font-weight': '400',
      'line-height': '23.2px',
    })
  })

  it('sets a headline in the condensed face at 54 px with a 0.9 line height', async () => {
    await renderPage()

    expect(
      style(
        screen.getByRole('heading', { level: 1 }),
        'font-family',
        'font-size',
        'font-weight',
        'line-height',
      ),
    ).toEqual({
      'font-family': SOFIA,
      'font-size': '54px',
      'font-weight': '800',
      'line-height': '48.6px',
    })
  })

  it('sets a footer link in the 14 px text face and the wordmark as a 44 px target', async () => {
    await renderPage()

    const link = within(screen.getByRole('contentinfo')).getByRole('link', {
      name: 'Privacy notice',
    })
    const wordmark = within(screen.getByRole('banner')).getByRole('link', { name: 'Nigazh' })

    expect(style(link, 'font-family', 'font-size')).toEqual({
      'font-family': HANKEN,
      'font-size': '14px',
    })
    expect(wordmark.getBoundingClientRect().height).toBeGreaterThanOrEqual(44)
  })
})

describe('focus', () => {
  // DESIGN.md, Do's and Don'ts: a visible ring on every control, 2 px `ring` with a 2 px gap.
  it('draws the white 2 px ring with a 2 px gap on every tab stop of the page', async () => {
    const user = userEvent.setup()
    await renderPage()
    // The ring grows in over the 150 ms of a button's transition; with less motion it is there at once.
    await commands.emulateReducedMotion(true)

    const stops: Record<string, string>[] = []
    for (let tab = 0; tab < 40; tab += 1) {
      await user.tab()
      if (document.activeElement === document.body) break
      stops.push(
        style(
          must(document.activeElement),
          'outline-color',
          'outline-width',
          'outline-style',
          'outline-offset',
        ),
      )
    }

    // Counted from the page: skip link, wordmark, "Sell tickets", the theme switch (one stop for its three radios),
    // 6 idle buttons, 6 loading buttons (they keep focus; the pinned pictures and the native disabled ones are not tab
    // stops), the disabled-with-reason button, the icon button, 2 buttons in the empty states, 2 toast buttons, the
    // seat map's 3 zoom buttons and focus button, 2 dialog triggers and the footer's three links (the two notices and
    // the contact address).
    expect(stops.length).toBe(31)
    expect(new Set(stops.map((stop) => JSON.stringify(stop)))).toEqual(
      new Set([
        JSON.stringify({
          'outline-color': 'rgb(255, 255, 255)',
          'outline-width': '2px',
          'outline-style': 'solid',
          'outline-offset': '2px',
        }),
      ]),
    )
  })
})

describe('hover', () => {
  // The pointer is the browser's own (Playwright): it sets the real `:hover` state, which Testing Library's
  // userEvent does not. The colour is read after the 120 ms transition.
  it('gives the secondary button the raised surface and a foreground edge', async () => {
    await renderPage()
    const button = stateButton('secondary', 'Idle')

    await pointer.hover(button)

    await expect
      .poll(() => style(button, 'background-color', 'border-top-color'))
      .toEqual({
        'background-color': 'rgb(32, 32, 32)',
        'border-top-color': 'rgb(245, 245, 245)',
      })
  })

  it('brightens the primary button, lifts it 2 px and makes it glow', async () => {
    await renderPage()
    const button = stateButton('primary', 'Idle')
    expect(style(button, 'filter', 'translate')).toEqual({ filter: 'none', translate: 'none' })

    await pointer.hover(button)

    await expect
      .poll(() => style(button, 'filter', 'translate'))
      .toEqual({ filter: 'brightness(1.1)', translate: '0px -2px' })
    // The glow: 10 px down, 30 px blur (the `shadow-glow` effect).
    expect(getComputedStyle(button).boxShadow).toContain('0px 10px 30px -10px')
  })

  // Tailwind 4 wraps `hover:` in `@media (hover: hover)`; this checks every `:hover` rule of the stylesheet, so a
  // component added later is covered too (DESIGN.md, Motion). The `data-preview` pin is a second selector with no
  // `:hover` in it.
  it('applies every :hover rule only on devices that can hover', async () => {
    await renderPage()

    const unwrapped: string[] = []
    let hoverRules = 0
    function walk(rules: CSSRuleList, media: string[]) {
      for (const rule of Array.from(rules)) {
        if (rule instanceof CSSMediaRule) {
          walk(rule.cssRules, [...media, rule.conditionText])
        } else if (rule instanceof CSSStyleRule) {
          // Sonner puts its own stylesheet in the page; its two `:hover` rules are for a close button this app does
          // not show (no `closeButton` prop), so they are not ours to wrap.
          // An escaped `\:hover` is part of a class name (the pinned state's own selector), not the pseudo-class.
          if (
            /(?<!\\):hover/.test(rule.selectorText) &&
            !rule.selectorText.includes('[data-sonner')
          ) {
            hoverRules += 1
            if (!media.includes('(hover: hover)')) unwrapped.push(rule.selectorText)
          }
          walk(rule.cssRules, media)
        } else if ('cssRules' in rule) {
          walk((rule as CSSGroupingRule).cssRules, media)
        }
      }
    }
    for (const sheet of Array.from(document.styleSheets)) walk(sheet.cssRules, [])

    // At least the four hover styles of the components: primary, secondary and destructive buttons, and the link.
    expect(hoverRules).toBeGreaterThanOrEqual(4)
    expect(unwrapped).toEqual([])
  })
})

describe('reduced motion', () => {
  it('moves at the design speeds when the person has not asked for less motion', async () => {
    await renderPage()

    expect(style(stateButton('primary', 'Idle'), 'transition-duration')).toEqual({
      'transition-duration': '0.15s',
    })
    expect(style(spinner(), 'animation-duration', 'animation-iteration-count')).toEqual({
      'animation-duration': '1s',
      'animation-iteration-count': 'infinite',
    })
  })

  it('stops every transition and animation when the person asks for less motion', async () => {
    await renderPage()
    await commands.emulateReducedMotion(true)

    expect(style(stateButton('primary', 'Idle'), 'transition-duration')).toEqual({
      'transition-duration': '0s',
    })
    expect(style(spinner(), 'animation-duration', 'animation-iteration-count')).toEqual({
      'animation-duration': '0s',
      'animation-iteration-count': '1',
    })
  })
})
