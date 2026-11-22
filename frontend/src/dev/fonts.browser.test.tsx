import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'
import { commands } from 'vitest/browser'

import { createQueryClient } from '@/lib/query-client'
import { createAppRouter } from '@/router'

const FAMILIES = ['Sofia Sans Extra Condensed', 'Hanken Grotesk', 'JetBrains Mono']

function loadedFiles() {
  return [...document.fonts].filter(
    (face) => face.status === 'loaded' && FAMILIES.includes(face.family.replaceAll('"', '')),
  )
}

type Box = { left: number; top: number; width: number; height: number }

// Where every element that holds text sits on the page.
function textBoxes(): Box[] {
  return [...document.querySelectorAll('body *')]
    .filter((element) =>
      [...element.childNodes].some(
        (node) => node.nodeType === Node.TEXT_NODE && node.textContent?.trim(),
      ),
    )
    .map((element) => {
      const { left, top, width, height } = element.getBoundingClientRect()
      return { left, top: top + window.scrollY, width, height }
    })
}

// The layout shift score of the Layout Instability spec: the part of the viewport the moved elements cover (before and
// after) times the distance of the farthest move as a part of the viewport's longer side. It is worked out here
// because this test runs inside an iframe and Chromium reports `layout-shift` entries to the top frame only: a
// PerformanceObserver here sees nothing, and a test built on it can never fail (tried: it passed with the font
// fallbacks removed). Areas are added, not merged, and the whole page counts, not only what is on screen, so the
// score can only be higher than the browser's.
function layoutShiftScore(before: Box[], after: Box[]) {
  let area = 0
  let farthest = 0
  before.forEach((box, index) => {
    const now = after[index]
    if (!now) return
    const distance = Math.max(Math.abs(now.left - box.left), Math.abs(now.top - box.top))
    if (distance > 0) {
      area += box.width * box.height + now.width * now.height
      farthest = Math.max(farthest, distance)
    }
  })
  const viewport = window.innerWidth * window.innerHeight
  return Math.min(area / viewport, 1) * (farthest / Math.max(window.innerWidth, window.innerHeight))
}

function sleep(ms: number) {
  return new Promise((resolve) => setTimeout(resolve, ms))
}

afterEach(() => commands.releaseFonts())

describe('the fonts', () => {
  // Core Web Vitals call a page good at 0.1 in total (frontend design 9, performance targets). The font swap alone
  // gets a tenth of that: it must not spend a page's budget.
  it('arrive after the first paint and shift the page by less than 0.01', async () => {
    await commands.holdFonts()
    render(
      <RouterProvider
        router={createAppRouter({
          queryClient: createQueryClient(),
          history: createMemoryHistory({ initialEntries: ['/dev/components'] }),
        })}
      />,
    )
    await screen.findByRole('heading', { level: 1, name: 'Components' })
    await sleep(300)
    expect(loadedFiles()).toEqual([])
    const before = textBoxes()

    await commands.releaseFonts()
    await expect.poll(() => loadedFiles().length).toBe(3)
    await sleep(300)
    const after = textBoxes()

    expect(after.length).toBe(before.length)
    expect(layoutShiftScore(before, after)).toBeLessThan(0.01)
  })
})
