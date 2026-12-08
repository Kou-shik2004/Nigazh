import { type ReactNode, useSyncExternalStore } from 'react'

// Clerk's own script cannot be loaded in a test, so a test file replaces its SDK at the edge:
//
//   vi.mock('@clerk/react', async () => (await import('@/test/fake-clerk')).fakeClerkModule)
//
// and sets what Clerk "is" through `fakeClerk`. The code of the app that talks to the API, the router and the guards
// stays real. The sign-in itself is the app run and the Playwright tests against a real Clerk development instance.
type Emission = { session?: unknown }

const watchers = new Set<() => void>()
const listeners = new Set<(emission: Emission) => void>()

type Session = { getToken: (options?: { skipCache?: boolean }) => Promise<string | null> }

// One object per change, kept here: `useSyncExternalStore` renders again for ever if its snapshot is a new object each time.
let snapshot = {
  isLoaded: true,
  isSignedIn: false,
  status: 'ready' as 'loading' | 'ready' | 'error',
}

export const fakeClerk = {
  // What `useAuth` reports. Changing it re-renders every component that reads it, as Clerk does.
  set(next: Partial<typeof snapshot>) {
    // As in Clerk, `isLoaded` is false while its script loads and when it failed to; `status` says which.
    const status =
      next.status ??
      (next.isLoaded === undefined ? snapshot.status : next.isLoaded ? 'ready' : 'loading')
    snapshot = { ...snapshot, ...next, status }
    watchers.forEach((notify) => notify())
  },
  // The instance `useClerk` gives back: its script's state and the `status` event, as Clerk's own.
  get status() {
    return snapshot.status
  },
  on: (_event: 'status', handler: () => void) => {
    watchers.add(handler)
  },
  off: (_event: 'status', handler: () => void) => {
    watchers.delete(handler)
  },
  session: null as Session | null,
  signOut: (_options: { redirectUrl: string }) => Promise.resolve(),
  addListener: (callback: (emission: Emission) => void) => {
    listeners.add(callback)
    return () => {
      listeners.delete(callback)
    }
  },
  emit: (emission: Emission) => listeners.forEach((callback) => callback(emission)),
  listenerCount: () => listeners.size,
  // What the components were given.
  providerProps: undefined as Record<string, unknown> | undefined,
  signInProps: undefined as Record<string, unknown> | undefined,
  signUpProps: undefined as Record<string, unknown> | undefined,
  userProfileProps: undefined as Record<string, unknown> | undefined,
  reset() {
    snapshot = { isLoaded: true, isSignedIn: false, status: 'ready' }
    fakeClerk.session = null
    fakeClerk.signOut = () => Promise.resolve()
    fakeClerk.providerProps = undefined
    fakeClerk.signInProps = undefined
    fakeClerk.signUpProps = undefined
    fakeClerk.userProfileProps = undefined
  },
}

function useAuth() {
  return useSyncExternalStore(
    (notify) => {
      watchers.add(notify)
      return () => {
        watchers.delete(notify)
      }
    },
    () => snapshot,
  )
}

// Clerk's own control components: they show their children while its script is still loading, or when it failed to load.
function ClerkLoading({ children }: { children: ReactNode }) {
  return useAuth().status === 'loading' ? children : null
}

function ClerkFailed({ children }: { children: ReactNode }) {
  return useAuth().status === 'error' ? children : null
}

export const fakeClerkModule = {
  ClerkLoading,
  ClerkFailed,
  ClerkProvider: (props: { children: ReactNode } & Record<string, unknown>) => {
    const { children, ...rest } = props
    fakeClerk.providerProps = rest
    return children
  },
  useClerk: () => fakeClerk,
  useAuth,
  SignIn: (props: Record<string, unknown>) => {
    fakeClerk.signInProps = props
    return <p>The Clerk sign-in form</p>
  },
  SignUp: (props: Record<string, unknown>) => {
    fakeClerk.signUpProps = props
    return <p>The Clerk sign-up form</p>
  },
  UserProfile: (props: Record<string, unknown>) => {
    fakeClerk.userProfileProps = props
    return <p>The Clerk profile</p>
  },
}
