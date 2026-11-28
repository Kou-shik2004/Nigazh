import { createMemoryHistory } from '@tanstack/react-router'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { AppRouter } from '@/components/app-router'
import type { DemoLogin } from '@/env'
import { configureApi } from '@/lib/api'
import { createQueryClient } from '@/lib/query-client'
import { createAppRouter } from '@/router'
import { meAnswer, noShowsAnswer } from '@/test/answers'
import { fakeClerk } from '@/test/fake-clerk'
import { worker } from '@/test/worker'

vi.mock('@clerk/react', async () => (await import('@/test/fake-clerk')).fakeClerkModule)

function renderApp(path: string, demoLogins: DemoLogin[] = []) {
  const router = createAppRouter({
    queryClient: createQueryClient(),
    history: createMemoryHistory({ initialEntries: [path] }),
    demoLogins,
  })
  render(<AppRouter router={router} />)
  return router
}

beforeEach(() => {
  configureApi()
  fakeClerk.reset()
  worker.use(
    http.get('/api/v1/me', () => HttpResponse.json(meAnswer)),
    http.get('/api/v1/shows', () => HttpResponse.json(noShowsAnswer)),
  )
})

describe('the sign-up page', () => {
  it('is public and sends a new Buyer to the Show list', async () => {
    renderApp('/sign-up')

    await screen.findByText('The Clerk sign-up form')

    expect(fakeClerk.signUpProps).toMatchObject({
      routing: 'path',
      path: '/sign-up',
      signInUrl: '/sign-in',
      forceRedirectUrl: '/shows',
    })
    expect(document.title).toBe('Sign up · Rowlight')
  })

  it('is linked from sign-in', async () => {
    renderApp('/sign-in')

    await screen.findByText('The Clerk sign-in form')

    expect(fakeClerk.signInProps).toMatchObject({ signUpUrl: '/sign-up' })
  })
})

describe('the demo logins beside sign-in', () => {
  it('shows each login’s email and password', async () => {
    renderApp('/sign-in', [
      { role: 'buyer', email: 'buyer@demo.invalid', password: 'buyer-words' },
      { role: 'organizer', email: 'organizer@demo.invalid', password: 'organizer-words' },
    ])

    const box = await screen.findByRole('region', { name: 'Try the demo' })

    expect(within(box).getByText('Demo Buyer')).toBeTruthy()
    expect(within(box).getByText('buyer@demo.invalid')).toBeTruthy()
    expect(within(box).getByText('buyer-words')).toBeTruthy()
    expect(within(box).getByText('Demo Organizer')).toBeTruthy()
    expect(within(box).getByText('organizer@demo.invalid')).toBeTruthy()
    expect(within(box).getByText('organizer-words')).toBeTruthy()
  })

  it('is not there when no login is set', async () => {
    renderApp('/sign-in')

    await screen.findByText('The Clerk sign-in form')

    expect(screen.queryByRole('region', { name: 'Try the demo' })).toBeNull()
  })
})

describe('the account page', () => {
  it('shows Clerk’s profile with path routing to a signed-in person', async () => {
    fakeClerk.set({ isSignedIn: true })
    renderApp('/account')

    await screen.findByText('The Clerk profile')

    expect(fakeClerk.userProfileProps).toMatchObject({ routing: 'path', path: '/account' })
    expect(screen.getByRole('heading', { level: 1, name: 'Account' })).toBeTruthy()
    expect(document.title).toBe('Account · Rowlight')
  })

  it('sends a signed-out visitor to sign-in', async () => {
    const router = renderApp('/account')

    await screen.findByText('The Clerk sign-in form')

    expect(router.state.location.search).toEqual({ redirect: '/account' })
  })
})

describe('the header', () => {
  it('links to the account and signs out to the sign-in page', async () => {
    fakeClerk.set({ isSignedIn: true })
    const signOut = vi.fn<(options: { redirectUrl: string }) => Promise<void>>(() =>
      Promise.resolve(),
    )
    fakeClerk.signOut = signOut
    renderApp('/shows')
    const user = userEvent.setup()

    const link = await screen.findByRole('link', { name: 'Account' })
    expect(link.getAttribute('href')).toBe('/account')
    await user.click(screen.getByRole('button', { name: 'Sign out' }))

    await waitFor(() => expect(signOut).toHaveBeenCalledWith({ redirectUrl: '/sign-in' }))
  })

  it('offers neither to a signed-out visitor', async () => {
    renderApp('/privacy')

    await screen.findByRole('heading', { level: 1 })

    expect(screen.queryByRole('link', { name: 'Account' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Sign out' })).toBeNull()
  })
})
