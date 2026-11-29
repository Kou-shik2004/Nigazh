import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { toast } from 'sonner'
import { afterEach, describe, expect, it } from 'vitest'
import { commands, userEvent as pointer } from 'vitest/browser'

import { createQueryClient } from '@/lib/query-client'
import { createAppRouter } from '@/router'
import { must, style } from '@/test/helpers'

// The look of the components as a person sees it: computed styles in a real browser. Every expected colour is a hex
// value of frontend/DESIGN.md converted to rgb by hand; every size and font is the value DESIGN.md names.
async function renderPage() {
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
const MONO = '"JetBrains Mono", "JetBrains Mono Fallback", monospace'

afterEach(() => commands.emulateReducedMotion(false))

describe('the buttons', () => {
  it.each([
    ['primary', 'rgb(255, 79, 154)', 'rgb(20, 4, 11)'],
    ['secondary', 'rgb(21, 22, 27)', 'rgb(244, 244, 245)'],
    ['destructive', 'rgb(255, 106, 92)', 'rgb(26, 5, 3)'],
    ['link', 'rgba(0, 0, 0, 0)', 'rgb(255, 79, 154)'],
  ])('%s has its colours', async (variant, background, color) => {
    await renderPage()

    expect(style(stateButton(variant, 'Idle'), 'background-color', 'color')).toEqual({
      'background-color': background,
      color,
    })
  })

  it('is a 44 px pill with an 18 px side padding and a 13 px mono label', async () => {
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
      'font-family': MONO,
      'font-size': '13px',
      'font-weight': '500',
    })
  })

  // DESIGN.md, `link`: label-lg, Hanken Grotesk 14 px 600. `cn` could not drop the mono style the pills use, so the link
  // variant once rendered in mono 13 px 500 and no test said so.
  it('sets the link variant in the 14 px text face, not the mono face of the pills', async () => {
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
        'border-top-color': 'rgb(122, 125, 140)',
        'border-top-width': '1px',
      },
    )
  })

  // WCAG 2.5.8 asks for 24 px; DESIGN.md (Layout) asks for 44 px.
  it('makes every button at least 44 px tall, and the icon button 44 px wide', async () => {
    await renderPage()

    const sizes = screen.getAllByRole('button').map((button) => {
      const box = button.getBoundingClientRect()
      return {
        name: button.textContent || button.getAttribute('aria-label'),
        width: box.width,
        height: box.height,
      }
    })

    expect(sizes.filter((size) => size.height < 44)).toEqual([])
    expect(sizes.find((size) => size.name === 'Copy request ID')).toEqual({
      name: 'Copy request ID',
      width: 44,
      height: 44,
    })
  })

  it('dims a disabled button to half and keeps a loading button at full strength', async () => {
    await renderPage()

    expect(style(stateButton('primary', 'Disabled'), 'opacity')).toEqual({ opacity: '0.5' })
    expect(style(stateButton('primary', 'Loading'), 'opacity')).toEqual({ opacity: '1' })
  })
})

describe('the pinned states', () => {
  // `data-preview` shows a state with no pointer, so the page can be photographed. The pinned look must be the real
  // look: the same colour a pointer gives (read after the 120 ms transition), the same ring, a 1 px press.
  it('shows the hover colour of the real pointer on the pinned hover button', async () => {
    await renderPage()
    const pinned = stateButton('primary', 'Hover')

    await expect
      .poll(() => getComputedStyle(pinned).backgroundColor)
      .toBe('oklab(0.692128 0.219523 -0.00550491 / 0.85)')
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

  it('moves the pinned pressed button down by 1 px', async () => {
    await renderPage()

    await expect
      .poll(() => getComputedStyle(stateButton('primary', 'Pressed')).translate)
      .toBe('0px 1px')
    expect(getComputedStyle(stateButton('primary', 'Idle')).translate).toBe('none')
  })
})

describe('the other components', () => {
  it('draws the cards on their surfaces with a 2 px corner and 16 px padding', async () => {
    await renderPage()

    const card = must(screen.getByRole('heading', { name: 'Card' }).closest('[data-slot=card]'))
    const raised = must(
      screen.getByRole('heading', { name: 'Raised card' }).closest('[data-slot=card]'),
    )

    expect(
      style(card, 'background-color', 'border-top-left-radius', 'padding-top', 'box-shadow'),
    ).toEqual({
      'background-color': 'rgb(21, 22, 27)',
      'border-top-left-radius': '2px',
      'padding-top': '16px',
      'box-shadow': 'none',
    })
    expect(style(raised, 'background-color')).toEqual({ 'background-color': 'rgb(31, 33, 40)' })
  })

  it('draws the date tab in the accent with square corners and a 26 px headline', async () => {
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
      'border-top-left-radius': '0px',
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
      'rgb(244, 244, 245)',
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
  it('sets the body in the text face on the ink-black page', async () => {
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
      'background-color': 'rgb(12, 13, 16)',
      color: 'rgb(244, 244, 245)',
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

  it('sets the footer email as a 14 px link and the wordmark as a 44 px target', async () => {
    await renderPage()

    const email = within(screen.getByRole('contentinfo')).getByRole('link', {
      name: 'help@rowlight.invalid',
    })
    const wordmark = within(screen.getByRole('banner')).getByRole('link')

    expect(style(email, 'font-family', 'font-size', 'font-weight')).toEqual({
      'font-family': HANKEN,
      'font-size': '14px',
      'font-weight': '600',
    })
    expect(wordmark.getBoundingClientRect().height).toBeGreaterThanOrEqual(44)
  })
})

describe('focus', () => {
  // DESIGN.md, Do's and Don'ts: a visible ring on every control, 2 px `ring` with a 2 px gap.
  it('draws the white 2 px ring with a 2 px gap on every tab stop of the page', async () => {
    const user = userEvent.setup()
    await renderPage()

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

    // Counted from the page: skip link, wordmark, 4 idle buttons, 4 loading buttons (they keep focus; the pinned
    // pictures and the native disabled ones are not tab stops), the disabled-with-reason button, the icon button,
    // 2 buttons in the empty states, 2 toast buttons, 2 dialog triggers, the footer email, and the footer's two links to
    // the notices, and the seat map's 3 zoom buttons and focus button.
    expect(stops.length).toBe(25)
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
  it('lightens the secondary button to the raised surface when the pointer is over it', async () => {
    await renderPage()
    const button = stateButton('secondary', 'Idle')

    await pointer.hover(button)

    await expect.poll(() => getComputedStyle(button).backgroundColor).toBe('rgb(31, 33, 40)')
  })

  it('makes the primary button 85% opaque when the pointer is over it', async () => {
    await renderPage()
    const button = stateButton('primary', 'Idle')

    await pointer.hover(button)

    await expect
      .poll(() => getComputedStyle(button).backgroundColor)
      .toBe('oklab(0.692128 0.219523 -0.00550491 / 0.85)')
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
          if (rule.selectorText.includes(':hover') && !rule.selectorText.includes('[data-sonner')) {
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
      'transition-duration': '0.12s',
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
