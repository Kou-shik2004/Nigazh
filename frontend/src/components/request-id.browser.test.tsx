import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { RequestId } from '@/components/request-id'
import { must, style } from '@/test/helpers'

afterEach(() => {
  vi.restoreAllMocks()
})

describe('RequestId', () => {
  it('shows the ID as text a person can select and read out', () => {
    render(<RequestId id="9f1c2d" />)

    const id = screen.getByText('9f1c2d')

    expect(id.closest('p')?.textContent).toBe('Request ID: 9f1c2d')
    expect(style(id, 'user-select')['user-select']).not.toBe('none')
  })

  it('has a status region from the start, empty, so a screen reader hears the change', () => {
    render(<RequestId id="9f1c2d" />)

    const status = screen.getByRole('status')

    expect(status.textContent).toBe('')
    expect(status.getAttribute('aria-live')).toBe('polite')
  })

  it('copies the ID and says "Copied"', async () => {
    // `setup()` puts its own clipboard on the page, so the spy goes on after it.
    const user = userEvent.setup()
    const write = vi.spyOn(navigator.clipboard, 'writeText').mockResolvedValue()
    render(<RequestId id="9f1c2d" />)

    await user.click(screen.getByRole('button', { name: 'Copy request ID' }))

    expect(write).toHaveBeenCalledExactlyOnceWith('9f1c2d')
    await waitFor(() => expect(screen.getByRole('status').textContent).toBe('Copied'))
  })

  // A refused clipboard (no permission, an insecure page) cannot be made any other way, so it is simulated.
  it('says the copy was refused, and where the ID is', async () => {
    const user = userEvent.setup()
    vi.spyOn(navigator.clipboard, 'writeText').mockRejectedValue(
      new DOMException('denied', 'NotAllowedError'),
    )
    render(<RequestId id="9f1c2d" />)

    await user.click(screen.getByRole('button', { name: 'Copy request ID' }))

    await waitFor(() =>
      expect(screen.getByRole('status').textContent).toBe('Could not copy. Select the ID instead.'),
    )
    expect(must(screen.getByText('9f1c2d'))).toBeTruthy()
  })

  it('says the copy was refused when the page has no clipboard at all', async () => {
    const user = userEvent.setup()
    Object.defineProperty(navigator, 'clipboard', { value: undefined, configurable: true })
    render(<RequestId id="9f1c2d" />)

    await user.click(screen.getByRole('button', { name: 'Copy request ID' }))

    await waitFor(() =>
      expect(screen.getByRole('status').textContent).toBe('Could not copy. Select the ID instead.'),
    )
    Reflect.deleteProperty(navigator, 'clipboard')
  })

  it('goes back to "Copied" after a refusal when a later copy works', async () => {
    const user = userEvent.setup()
    const write = vi
      .spyOn(navigator.clipboard, 'writeText')
      .mockRejectedValueOnce(new DOMException('denied', 'NotAllowedError'))
      .mockResolvedValueOnce()
    render(<RequestId id="9f1c2d" />)
    const button = screen.getByRole('button', { name: 'Copy request ID' })

    await user.click(button)
    await waitFor(() => expect(screen.getByRole('status').textContent).toContain('Could not copy'))
    await user.click(button)

    await waitFor(() => expect(screen.getByRole('status').textContent).toBe('Copied'))
    expect(write).toHaveBeenCalledTimes(2)
  })
})
