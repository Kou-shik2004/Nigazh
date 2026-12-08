import { createMemoryHistory } from '@tanstack/react-router'
import { act, render, screen, waitFor, within } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { AppRouter } from '@/components/app-router'
import { configureApi, connectClerk } from '@/lib/api'
import { clearFullPage, showFullPage } from '@/lib/page-state'
import { createQueryClient } from '@/lib/query-client'
import { createAppRouter } from '@/router'
import { meAnswer } from '@/test/answers'
import { fakeClerk } from '@/test/fake-clerk'
import { worker } from '@/test/worker'

vi.mock('@clerk/react', async () => (await import('@/test/fake-clerk')).fakeClerkModule)
// A real reload would end the test page.
vi.mock('@/lib/reload', () => ({ reloadPage: vi.fn<() => void>() }))

let disconnect: (() => void) | undefined

beforeEach(() => {
  configureApi()
  fakeClerk.reset()
  fakeClerk.session = { getToken: () => Promise.resolve('token') }
  // What `ApiAuth` does in the app, made before the page renders (see `error-pages.browser.test.tsx`).
  disconnect = connectClerk({
    getToken: (options) => fakeClerk.session?.getToken(options) ?? Promise.resolve(null),
    signOut: (redirectUrl) => fakeClerk.signOut({ redirectUrl }),
    addListener: (callback) => fakeClerk.addListener(callback),
  })
})

afterEach(() => {
  disconnect?.()
  clearFullPage()
})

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

const heading = (level: 1 | 2 = 1) => screen.findByRole('heading', { level })

// The list under the heading with this name, as the texts of its items.
function itemsUnder(name: string) {
  const section = screen.getByRole('heading', { level: 2, name }).closest('section')
  if (!section) throw new Error(`no section for "${name}"`)
  return within(section)
    .getAllByRole('listitem')
    .map((item) => item.textContent)
}

describe('the privacy notice', () => {
  it('opens without signing in, and has its own title', async () => {
    renderApp('/privacy')

    expect((await heading()).textContent).toBe('Privacy notice')
    await waitFor(() => expect(document.title).toBe('Privacy notice · Nigazh'))
    expect(screen.queryByText('The Clerk sign-in form')).toBeNull()
  })

  // E11, and the notice of the DPDP Rules 2025, Rule 3: each item of personal data with its purpose.
  it('lists each item of personal data with what it is used for', async () => {
    renderApp('/privacy')
    await heading()

    expect(itemsUnder('What we collect and why')).toEqual([
      'Name and email: to sign you in, to send your tickets and to write to you about your bookings.',
      'Bookings and tickets: to hold your seats, give you your tickets and pay your refunds.',
      'Payment references: the ID and the status of a payment, to match it to your booking and to refund it. Your card details go to Razorpay. We never see or store them.',
      'Organizer details: what you send when you apply to be an organizer, so the admin can decide on it.',
      'Who booked a show: the organizer of a show sees the name, email, seats and booking code of each person who booked it.',
      'Device ID and IP address: to stop bots and to keep the queue fair.',
      'Crash reports: the error, the address of the page and the type of browser, so we can fix bugs. We do not add your name or email.',
    ])
  })

  it('names every service that handles the data, and what it does', async () => {
    renderApp('/privacy')
    await heading()

    expect(itemsUnder('Who handles your data')).toEqual([
      'Clerk: sign-in and your account.',
      'Razorpay: payments.',
      'Brevo: the emails we send you. It counts how many are opened and which links are clicked, but not who opened or clicked them.',
      'Sentry: crash reports.',
      'Grafana: how fast and how well the site works.',
      'Cloudflare Turnstile: the check that tells people from bots.',
      'Amazon Web Services (AWS): where the site runs and where its data is kept.',
    ])
  })

  it('lists the cookies and the browser storage, and says there is no banner because of them', async () => {
    renderApp('/privacy')
    await heading()

    expect(itemsUnder('Cookies and browser storage')).toEqual([
      'Clerk sign-in cookies: keep you signed in, for up to 7 days.',
      '__Host-device: our own cookie with a random device ID, for the limits that stop bots.',
      'Session ID in your browser tab: Grafana keeps a random ID in session storage, with no account or email in it. It ends when you close the tab.',
    ])
    expect(
      screen.getByText(
        'These are all needed for the site to work. We use no advertising or tracking cookies, so there is no cookie banner.',
      ),
    ).toBeTruthy()
  })

  it('says how to withdraw consent, and what stays after the account is deleted', async () => {
    renderApp('/privacy')
    await heading()

    expect(
      screen.getByText(
        'To withdraw your consent, delete your account: open the Account page and choose Delete account. We start at once and, within 6 hours, erase your name, email and sign-in ID. Bookings, tickets and payment records stay, without your name.',
      ),
    ).toBeTruthy()
  })

  it('says how to use the other rights and where to complain', async () => {
    renderApp('/privacy')
    await heading()

    expect(
      screen.getByText(
        'You can see and correct your data on the Account page and erase it by deleting your account. If something is not solved, you can complain to the Data Protection Board of India.',
      ),
    ).toBeTruthy()
  })

  it('ends with the contact address', async () => {
    renderApp('/privacy')
    await heading()

    const contact = within(
      screen.getByRole('heading', { level: 2, name: 'Contact' }).closest('section') as HTMLElement,
    )
    expect(
      contact.getByText((_, element) =>
        element?.tagName === 'P'
          ? element.textContent ===
            'For questions about a booking or about your data, write to help@nigazh.app.'
          : false,
      ),
    ).toBeTruthy()
    expect(contact.getByRole('link', { name: 'help@nigazh.app' }).getAttribute('href')).toBe(
      'mailto:help@nigazh.app',
    )
    expect(
      contact.getByText(
        'To remove your data, you can also delete your account on the Account page.',
      ),
    ).toBeTruthy()
  })
})

describe('the terms of use', () => {
  it('open without signing in, and have their own title', async () => {
    renderApp('/terms')

    expect((await heading()).textContent).toBe('Terms of use')
    await waitFor(() => expect(document.title).toBe('Terms of use · Nigazh'))
    expect(screen.queryByText('The Clerk sign-in form')).toBeNull()
  })

  // Razorpay test mode: no real money moves, and the terms say so (E11, standards profile).
  it('say this is a demonstration with test payments', async () => {
    renderApp('/terms')
    await heading()

    expect(
      screen.getByText(
        'Nigazh is a demonstration site made as a portfolio project. Its shows are examples, and payments run in test mode: no real money is taken and no ticket is for a real event.',
      ),
    ).toBeTruthy()
  })

  it('cover accounts, booking, refunds, fair use and Organizers, then the contact', async () => {
    renderApp('/terms')
    await heading()

    const headings = screen.getAllByRole('heading', { level: 2 }).map((one) => one.textContent)
    expect(headings).toEqual([
      'What Nigazh is',
      'Your account',
      'Booking and paying',
      'Cancelling and refunds',
      'Fair use',
      'Organizers',
      'Contact',
    ])
    expect(
      screen.getByText(
        "If a show is cancelled, you get a full refund. If its date or time changes, you can ask for a refund for a limited time. You can cancel a whole booking before the organizer's refund deadline.",
      ),
    ).toBeTruthy()
  })

  it('end with the contact address', async () => {
    renderApp('/terms')
    await heading()

    const contact = within(
      screen.getByRole('heading', { level: 2, name: 'Contact' }).closest('section') as HTMLElement,
    )
    expect(
      contact.getByText((_, element) =>
        element?.tagName === 'P'
          ? element.textContent ===
            'For questions about a booking or about your data, write to help@nigazh.app.'
          : false,
      ),
    ).toBeTruthy()
    expect(contact.getByRole('link', { name: 'help@nigazh.app' }).getAttribute('href')).toBe(
      'mailto:help@nigazh.app',
    )
    expect(
      contact.getByText(
        'To remove your data, you can also delete your account on the Account page.',
      ),
    ).toBeTruthy()
  })
})

describe('the sign-in page', () => {
  it('describes the app, as the link preview does, and links the two notices', async () => {
    renderApp('/sign-in')
    await screen.findByText('The Clerk sign-in form')

    const main = within(screen.getByRole('main'))
    expect(
      main.getByText(
        'Concerts and gigs across India. Choose your seats and get your tickets by email.',
      ),
    ).toBeTruthy()
    expect(main.getByRole('link', { name: 'Terms of use' }).getAttribute('href')).toBe('/terms')
    expect(main.getByRole('link', { name: 'Privacy notice' }).getAttribute('href')).toBe('/privacy')
  })
})

// WCAG 3.2.6, and E11: the contact email and the two notices are in the same place on every page, whatever the page is
// showing, a failure included.
describe.each([
  [
    'the sign-in page',
    () => {
      renderApp('/sign-in')
    },
  ],
  [
    'a page behind the guard',
    () => {
      fakeClerk.set({ isSignedIn: true })
      worker.use(http.get('/api/v1/me', () => HttpResponse.json(meAnswer)))
      renderApp('/')
    },
  ],
  [
    'the page that does not exist',
    () => {
      renderApp('/no-such-page')
    },
  ],
  [
    'the "account suspended" page',
    () => {
      fakeClerk.set({ isSignedIn: true })
      worker.use(
        http.get('/api/v1/me', () =>
          HttpResponse.json(
            { code: 'ACCOUNT_SUSPENDED', message: 'x', status: 403, override: false, errors: [] },
            { status: 403 },
          ),
        ),
      )
      renderApp('/')
    },
  ],
  [
    'the "back soon" page',
    () => {
      fakeClerk.set({ isSignedIn: true })
      worker.use(
        http.get('/api/v1/me', () =>
          HttpResponse.json(
            {
              code: 'SERVICE_UNAVAILABLE',
              message: 'x',
              status: 503,
              override: false,
              errors: [],
            },
            { status: 503, headers: { 'Retry-After': '600' } },
          ),
        ),
      )
      renderApp('/')
    },
  ],
  [
    'a failure of a change the person made',
    () => {
      fakeClerk.set({ isSignedIn: true })
      worker.use(http.get('/api/v1/me', () => HttpResponse.json(meAnswer)))
      renderApp('/')
      act(() => {
        showFullPage({ kind: 'backSoon', retryAfter: 600 })
      })
    },
  ],
  [
    'the page shown when Clerk cannot load',
    () => {
      fakeClerk.set({ isLoaded: false, status: 'error' })
      renderApp('/')
    },
  ],
] as const)('the footer on %s', (_name, open) => {
  it('has the two notices and the contact address, and says it is a demo', async () => {
    open()
    const footer = within(await screen.findByRole('contentinfo'))

    expect(footer.getByRole('link', { name: 'Privacy notice' }).getAttribute('href')).toBe(
      '/privacy',
    )
    expect(footer.getByRole('link', { name: 'Terms of use' }).getAttribute('href')).toBe('/terms')
    expect(footer.getByRole('link', { name: 'help@nigazh.app' }).getAttribute('href')).toBe(
      'mailto:help@nigazh.app',
    )
    expect(footer.getByText('Demo site. No real money is charged.')).toBeTruthy()
    expect(footer.getAllByRole('link')).toHaveLength(3)
  })
})
