import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'

import { ThemeSwitch } from '@/components/theme-switch'
import { useThemeStore } from '@/lib/theme'
import { style } from '@/test/helpers'

// The header's theme switch (20-01; DESIGN.md, Colors): light, dark or the system's choice. The expected colours are
// DESIGN.md's `background` and `foreground` of each theme, converted to rgb by hand. The headless browser of these tests
// prefers light, so "System" is the light theme here.
const DARK = { 'background-color': 'rgb(18, 18, 18)', color: 'rgb(245, 245, 245)' }
const LIGHT = { 'background-color': 'rgb(250, 250, 250)', color: 'rgb(18, 18, 18)' }

const radio = (name: string) =>
  within(screen.getByRole('group', { name: 'Change theme' })).getByRole<HTMLInputElement>('radio', {
    name,
  })

const page = () => style(document.body, 'background-color', 'color')

beforeEach(() => useThemeStore.getState().choose('system'))
afterEach(() => useThemeStore.getState().choose('system'))

describe('the theme switch', () => {
  it("starts on the system's choice and stores nothing", () => {
    render(<ThemeSwitch />)

    expect(radio('System').checked).toBe(true)
    expect(page()).toEqual(LIGHT)
    expect(localStorage.getItem('theme')).toBeNull()
  })

  it('applies and stores a chosen theme, and forgets it on "System"', async () => {
    const user = userEvent.setup()
    render(<ThemeSwitch />)

    await user.click(radio('Dark'))
    expect(radio('Dark').checked).toBe(true)
    expect(document.documentElement.dataset.theme).toBe('dark')
    expect(page()).toEqual(DARK)
    expect(localStorage.getItem('theme')).toBe('dark')

    await user.click(radio('Light'))
    expect(page()).toEqual(LIGHT)
    expect(localStorage.getItem('theme')).toBe('light')

    await user.click(radio('System'))
    expect(radio('System').checked).toBe(true)
    expect(localStorage.getItem('theme')).toBeNull()
  })

  it('is one tab stop, and the arrow keys change the theme', async () => {
    const user = userEvent.setup()
    render(<ThemeSwitch />)

    await user.tab()
    expect(document.activeElement).toBe(radio('System'))
    await user.keyboard('{ArrowLeft}')

    expect(radio('Dark').checked).toBe(true)
    expect(page()).toEqual(DARK)
  })
})
