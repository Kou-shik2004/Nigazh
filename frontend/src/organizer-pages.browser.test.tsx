import { createMemoryHistory } from '@tanstack/react-router'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { AppRouter } from '@/components/app-router'
import { configureApi } from '@/lib/api'
import { createQueryClient } from '@/lib/query-client'
import { createAppRouter } from '@/router'
import { meAnswer, noShowsAnswer } from '@/test/answers'
import { fakeClerk } from '@/test/fake-clerk'
import { worker } from '@/test/worker'

vi.mock('@clerk/react', async () => (await import('@/test/fake-clerk')).fakeClerkModule)

const profile = {
  id: '7a3d9c1a-6c1f-4b7e-9a51-2f2b7d1c0a99',
  organizationName: 'Rasa Live',
  phone: '+91 98765 43210',
  website: null,
  about: 'Concerts in Mumbai.',
  status: 'pending',
  appliedAt: '2026-11-29T09:00:00Z',
  createdAt: '2026-11-29T09:00:00Z',
  updatedAt: '2026-11-29T09:00:00Z',
}

type Me = Omit<typeof meAnswer, 'role' | 'organizerProfileStatus'> & {
  role: string
  organizerProfileStatus: string | null
}

// `/me` answers what the test last set, so a page that reads it again sees the change.
function signedInAs(role: string, organizerProfileStatus: string | null) {
  const state = { me: { ...meAnswer, role, organizerProfileStatus } as Me, meReads: 0 }
  worker.use(
    http.get('/api/v1/me', () => {
      state.meReads += 1
      return HttpResponse.json(state.me)
    }),
  )
  return state
}

function renderApp(path: string) {
  const queryClient = createQueryClient()
  queryClient.setDefaultOptions({ queries: { retry: false } })
  const router = createAppRouter({
    queryClient,
    history: createMemoryHistory({ initialEntries: [path] }),
  })
  render(<AppRouter router={router} />)
  return router
}

const field = (name: RegExp) => screen.getByRole('textbox', { name })
const send = () => screen.getByRole('button', { name: 'Send application' })

async function fill(user: ReturnType<typeof userEvent.setup>) {
  await user.type(await screen.findByRole('textbox', { name: /Organization name/ }), 'Rasa Live')
  await user.type(field(/Phone/), '+91 98765 43210')
  await user.type(field(/About/), 'Concerts in Mumbai.')
}

beforeEach(() => {
  configureApi()
  fakeClerk.reset()
  fakeClerk.set({ isSignedIn: true })
})

describe('the Organizer sign-up page', () => {
  it('is public and leads on to the apply page', async () => {
    fakeClerk.set({ isSignedIn: false })
    renderApp('/organizer/sign-up')

    await screen.findByText('The Clerk sign-up form')

    expect(fakeClerk.signUpProps).toMatchObject({
      routing: 'path',
      path: '/organizer/sign-up',
      forceRedirectUrl: '/organizer/apply',
      signInUrl: '/sign-in?redirect_url=%2Forganizer%2Fapply',
    })
  })
})

describe('the apply form', () => {
  it('sends the profile with an empty website as null, then shows it is pending', async () => {
    const state = signedInAs('buyer', null)
    const bodies: unknown[] = []
    worker.use(
      http.put('/api/v1/organizer/profile', async ({ request }) => {
        bodies.push(await request.json())
        state.me = { ...state.me, role: 'organizer', organizerProfileStatus: 'pending' }
        return HttpResponse.json(profile)
      }),
    )
    renderApp('/organizer/apply')
    const user = userEvent.setup()
    await fill(user)

    await user.click(send())

    expect(await screen.findByText('We’ll email you as soon as there is an answer.')).toBeTruthy()
    expect(bodies).toEqual([
      {
        organizationName: 'Rasa Live',
        phone: '+91 98765 43210',
        website: null,
        about: 'Concerts in Mumbai.',
      },
    ])
    expect(state.meReads).toBe(2)
  })

  it('checks a field when it is left, with its own words', async () => {
    signedInAs('buyer', null)
    renderApp('/organizer/apply')
    const user = userEvent.setup()
    const phone = await screen.findByRole('textbox', { name: /Phone/ })

    await user.type(phone, 'abc')
    await user.tab()

    expect(
      await screen.findByText('Enter a phone number of 7 to 20 digits, such as +91 98765 43210.'),
    ).toBeTruthy()
    expect(phone.getAttribute('aria-invalid')).toBe('true')
  })

  it('sends nothing when a field is wrong, and puts the focus on the first one', async () => {
    signedInAs('buyer', null)
    renderApp('/organizer/apply')
    const user = userEvent.setup()
    await screen.findByRole('textbox', { name: /Organization name/ })

    await user.click(send())

    await waitFor(() => expect(document.activeElement).toBe(field(/Organization name/)))
    expect(
      screen.getByText('Enter the name of your organization (up to 200 characters).'),
    ).toBeTruthy()
  })

  it('puts a server error on its field and any other in the general error', async () => {
    signedInAs('buyer', null)
    worker.use(
      http.put('/api/v1/organizer/profile', () =>
        HttpResponse.json(
          {
            code: 'VALIDATION_FAILED',
            message: 'Some fields are not valid',
            status: 400,
            errors: [
              { field: 'phone', error: 'the server dislikes this phone' },
              { field: 'taxNumber', error: 'is required' },
            ],
            override: false,
            action: null,
          },
          { status: 400 },
        ),
      ),
    )
    renderApp('/organizer/apply')
    const user = userEvent.setup()
    await fill(user)

    await user.click(send())

    expect(await screen.findByText('the server dislikes this phone')).toBeTruthy()
    expect(screen.getByRole('alert').textContent).toBe('taxNumber: is required')
    expect(document.activeElement).toBe(field(/Phone/))
  })

  it('tells a Buyer who has paid why the account stays a Buyer', async () => {
    signedInAs('buyer', null)
    worker.use(
      http.put('/api/v1/organizer/profile', () =>
        HttpResponse.json(
          {
            code: 'ACCOUNT_HAS_PAYMENTS',
            message: 'An account that has made a payment cannot become an Organizer.',
            status: 409,
            errors: [],
            override: false,
            action: null,
          },
          { status: 409 },
        ),
      ),
    )
    renderApp('/organizer/apply')
    const user = userEvent.setup()
    await fill(user)

    await user.click(send())

    expect((await screen.findByRole('alert')).textContent).toBe(
      'This account has bought tickets, so it stays a buyer account. Sign up with another email to be an organizer.',
    )
  })

  it('is busy and sends once while the answer is on the way', async () => {
    signedInAs('buyer', null)
    let sent = 0
    let release = () => {}
    const held = new Promise<void>((resolve) => {
      release = resolve
    })
    worker.use(
      http.put('/api/v1/organizer/profile', async () => {
        sent += 1
        await held
        return HttpResponse.json(profile)
      }),
    )
    renderApp('/organizer/apply')
    const user = userEvent.setup()
    await fill(user)

    await user.click(send())
    await waitFor(() => expect(send().getAttribute('aria-busy')).toBe('true'))
    await user.click(send())

    expect(send().getAttribute('aria-disabled')).toBe('true')
    expect(sent).toBe(1)
    release()
  })

  it('lets a rejected Organizer apply again with the earlier details filled in', async () => {
    signedInAs('organizer', 'rejected')
    worker.use(
      http.get('/api/v1/organizer/profile', () =>
        HttpResponse.json({ ...profile, status: 'rejected' }),
      ),
    )
    renderApp('/organizer/apply')
    const user = userEvent.setup()

    expect(await screen.findByText('Your application was not accepted.')).toBeTruthy()
    // Enabled once the earlier details have arrived.
    const again = screen.getByRole('button', { name: 'Apply again' })
    await waitFor(() => expect(again.hasAttribute('disabled')).toBe(false))
    await user.click(again)

    expect(await screen.findByRole('textbox', { name: /Organization name/ })).toHaveProperty(
      'value',
      'Rasa Live',
    )
  })

  it('does not let the Admin apply, and says why', async () => {
    signedInAs('admin', null)
    renderApp('/organizer/apply')

    expect(
      await screen.findByText('This is the admin account. Use another email to sell tickets.'),
    ).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Send application' })).toBeNull()
  })
})

describe('the Organizer guards', () => {
  it.each(['buyer', 'admin'])('refuses the Shows table to the %s', async (role) => {
    signedInAs(role, null)
    renderApp('/organizer/shows')

    expect(
      await screen.findByRole('heading', { level: 1, name: "You don't have access to this page." }),
    ).toBeTruthy()
  })

  it('sends a pending Organizer to the apply page', async () => {
    signedInAs('organizer', 'pending')
    const router = renderApp('/organizer/shows')

    expect(await screen.findByText('We’ll email you as soon as there is an answer.')).toBeTruthy()
    expect(router.state.location.pathname).toBe('/organizer/apply')
  })

  it('lets an approved Organizer in', async () => {
    signedInAs('organizer', 'approved')
    worker.use(http.get('/api/v1/organizer/shows', () => HttpResponse.json(noShowsAnswer)))
    renderApp('/organizer/shows')

    expect(await screen.findByRole('heading', { level: 1, name: 'Your shows' })).toBeTruthy()
  })
})

describe('leaving a half-filled apply form', () => {
  it('asks first, keeps the text when the person stays, and leaves when they say so', async () => {
    signedInAs('buyer', null)
    const router = renderApp('/organizer/apply')
    const user = userEvent.setup()
    await fill(user)

    await user.click(screen.getByRole('link', { name: 'Account' }))
    await screen.findByRole('alertdialog', { name: 'Leave this form?' })
    await user.click(screen.getByRole('button', { name: 'Stay here' }))

    await waitFor(() => expect(screen.queryByRole('alertdialog')).toBeNull())
    expect(router.state.location.pathname).toBe('/organizer/apply')
    expect(field(/About/)).toHaveProperty('value', 'Concerts in Mumbai.')

    await user.click(screen.getByRole('link', { name: 'Account' }))
    await user.click(await screen.findByRole('button', { name: 'Leave' }))
    await waitFor(() => expect(router.state.location.pathname).toBe('/account'))
  })

  it('does not ask when nothing was typed', async () => {
    signedInAs('buyer', null)
    const router = renderApp('/organizer/apply')
    const user = userEvent.setup()
    await screen.findByRole('textbox', { name: /Organization name/ })

    await user.click(screen.getByRole('link', { name: 'Account' }))

    await waitFor(() => expect(router.state.location.pathname).toBe('/account'))
  })
})
