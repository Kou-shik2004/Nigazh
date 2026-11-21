import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import { App } from '@/app'

describe('App', () => {
  it('shows the name of the app as the page heading', () => {
    render(<App />)

    expect(screen.getByRole('heading', { level: 1, name: 'Rowlight' }).textContent).toBe('Rowlight')
  })
})
