import { act, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { FailureScreen } from '@/components/failure-screen'
import type { Failure } from '@/lib/failure'

afterEach(() => {
  vi.useRealTimers()
})

function show(failure: Failure) {
  const onReload = vi.fn<() => void>()
  const onTryAgain = vi.fn<() => void>()
  render(<FailureScreen failure={failure} onReload={onReload} onTryAgain={onTryAgain} />)
  return { onReload, onTryAgain }
}

describe('the suspended account page', () => {
  it('says so, shows the contact email, and never reloads or signs anyone out', () => {
    vi.useFakeTimers()
    const { onReload } = show({ kind: 'suspended' })

    expect(screen.getByRole('heading', { level: 1 }).textContent).toBe('Your account is suspended')
    expect(screen.getByText(/If you think this is a mistake, write to/).textContent).toContain(
      'help@rowlight.invalid',
    )
    expect(screen.getByRole('link', { name: 'help@rowlight.invalid' }).getAttribute('href')).toBe(
      'mailto:help@rowlight.invalid',
    )
    act(() => {
      vi.advanceTimersByTime(10 * 60_000)
    })
    expect(onReload).not.toHaveBeenCalled()
  })
})

describe.each([
  ['the "back soon" page', 'backSoon', 'We will be back in a few minutes'],
  ['the "sign-in is unavailable" page', 'signInUnavailable', 'Sign-in is unavailable right now'],
] as const)('%s', (_name, kind, title) => {
  it('says what is wrong in plain words', () => {
    show({ kind, retryAfter: 30 })

    expect(screen.getByRole('heading', { level: 1 }).textContent).toBe(title)
  })

  it('reloads after the seconds the API asked for, not a second sooner', () => {
    vi.useFakeTimers()
    const { onReload } = show({ kind, retryAfter: 12 })

    act(() => {
      vi.advanceTimersByTime(11_999)
    })
    expect(onReload).not.toHaveBeenCalled()
    act(() => {
      vi.advanceTimersByTime(1)
    })

    expect(onReload).toHaveBeenCalledOnce()
  })

  it('reloads once, then lets the new page take over', () => {
    vi.useFakeTimers()
    const { onReload } = show({ kind, retryAfter: 5 })

    act(() => {
      vi.advanceTimersByTime(60_000)
    })

    expect(onReload).toHaveBeenCalledOnce()
  })

  it('does not reload after the person has gone to another page', () => {
    vi.useFakeTimers()
    const onReload = vi.fn<() => void>()
    const { unmount } = render(
      <FailureScreen
        failure={{ kind, retryAfter: 5 }}
        onReload={onReload}
        onTryAgain={vi.fn<() => void>()}
      />,
    )

    unmount()
    act(() => {
      vi.advanceTimersByTime(60_000)
    })

    expect(onReload).not.toHaveBeenCalled()
  })

  it('starts the wait again for a new answer with another Retry-After', () => {
    vi.useFakeTimers()
    const onReload = vi.fn<() => void>()
    const { rerender } = render(
      <FailureScreen
        failure={{ kind, retryAfter: 5 }}
        onReload={onReload}
        onTryAgain={vi.fn<() => void>()}
      />,
    )

    act(() => {
      vi.advanceTimersByTime(4_000)
    })
    rerender(
      <FailureScreen
        failure={{ kind, retryAfter: 20 }}
        onReload={onReload}
        onTryAgain={vi.fn<() => void>()}
      />,
    )
    act(() => {
      vi.advanceTimersByTime(19_999)
    })
    expect(onReload).not.toHaveBeenCalled()
    act(() => {
      vi.advanceTimersByTime(1)
    })

    expect(onReload).toHaveBeenCalledOnce()
  })
})

describe('the plain message', () => {
  it('shows our text, the request ID and a Try again button that asks the page to load again', async () => {
    const user = userEvent.setup()
    const { onTryAgain, onReload } = show({
      kind: 'other',
      offline: false,
      message: 'Something went wrong on our side. Please try again.',
      requestId: 'req-42',
    })

    expect(screen.getByRole('heading', { level: 1 }).textContent).toBe(
      'Something went wrong on our side',
    )
    expect(screen.getByText('Something went wrong on our side. Please try again.')).toBeTruthy()
    expect(screen.getByText('req-42')).toBeTruthy()
    await user.click(screen.getByRole('button', { name: 'Try again' }))

    expect(onTryAgain).toHaveBeenCalledOnce()
    expect(onReload).not.toHaveBeenCalled()
  })

  it('says the person seems to be offline, when the request got no answer', () => {
    show({
      kind: 'other',
      offline: true,
      message: 'We could not reach the server. Check your connection and try again.',
      requestId: null,
    })

    expect(screen.getByRole('heading', { level: 1 }).textContent).toBe('You seem to be offline')
  })

  it('shows no request ID when the answer had none', () => {
    show({ kind: 'other', offline: true, message: 'x', requestId: null })

    expect(screen.queryByText(/Request ID/)).toBeNull()
    expect(screen.queryByRole('button', { name: 'Copy request ID' })).toBeNull()
  })

  it('never reloads by itself', () => {
    vi.useFakeTimers()
    const { onReload } = show({ kind: 'other', offline: false, message: 'x', requestId: null })

    act(() => {
      vi.advanceTimersByTime(10 * 60_000)
    })

    expect(onReload).not.toHaveBeenCalled()
  })
})
