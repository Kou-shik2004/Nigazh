import { afterEach, describe, expect, it, vi } from 'vitest'

import { parseEnv, readEnv } from '@/env'

const header =
  'Invalid frontend settings (the VITE_ settings are public and are checked before dev and build):\n'
const environmentLine = '  VITE_ENVIRONMENT: must be one of development, staging, production'
const keyLine =
  '  VITE_CLERK_PUBLISHABLE_KEY: must be a Clerk publishable key (it starts with pk_test_ or pk_live_)'

// Made-up keys that only have the shape of Clerk's (`pk_`, the mode, something). They are written so a secret scanner
// does not take them for real ones: gitleaks reads the whole history, and one hit would stay red for good.
const testKey = 'pk_test_example-not-a-real-key'
const liveKey = 'pk_live_example-not-a-real-key'
const valid = { VITE_ENVIRONMENT: 'staging', VITE_CLERK_PUBLISHABLE_KEY: testKey }

describe('parseEnv', () => {
  it.each(['development', 'staging', 'production'])('accepts the environment %s', (value) => {
    expect(parseEnv({ ...valid, VITE_ENVIRONMENT: value })).toEqual({
      VITE_ENVIRONMENT: value,
      VITE_CLERK_PUBLISHABLE_KEY: testKey,
    })
  })

  it.each([testKey, liveKey])('accepts the publishable key %s', (key) => {
    expect(parseEnv({ ...valid, VITE_CLERK_PUBLISHABLE_KEY: key })).toEqual({
      VITE_ENVIRONMENT: 'staging',
      VITE_CLERK_PUBLISHABLE_KEY: key,
    })
  })

  it.each([
    ['is missing', undefined],
    ['is empty', ''],
    ['is not one of the names', 'prod'],
    ['has the wrong case', 'Production'],
    ['is not a string', 1],
  ])('refuses an environment that %s, and names it', (_name, value) => {
    expect(() => parseEnv({ ...valid, VITE_ENVIRONMENT: value })).toThrow(header + environmentLine)
  })

  it.each([
    ['is missing', undefined],
    ['is empty', ''],
    ['has nothing after the prefix', 'pk_test_'],
    ['has another prefix', 'pk_staging_example-not-a-real-key'],
    ['has the wrong case', 'PK_TEST_example-not-a-real-key'],
    ['is not a string', 7],
  ])('refuses a Clerk key that %s, and names it', (_name, value) => {
    expect(() => parseEnv({ ...valid, VITE_CLERK_PUBLISHABLE_KEY: value })).toThrow(
      header + keyLine,
    )
  })

  // The two keys look alike in Clerk's dashboard. A secret key in a VITE_ setting would ship to every browser, so it is
  // refused, and the message must not print it (it would reach the terminal and the CI log).
  it('refuses a Clerk secret key and does not print it', () => {
    const secret = 'sk_test_' + 'ThisIsTheSecretValue'.repeat(2)

    let message = ''
    try {
      parseEnv({ ...valid, VITE_CLERK_PUBLISHABLE_KEY: secret })
    } catch (error) {
      message = error instanceof Error ? error.message : ''
    }

    expect(message).toBe(header + keyLine)
    expect(message).not.toContain('ThisIsTheSecretValue')
  })

  it('names every wrong setting in one message', () => {
    expect(() => parseEnv({})).toThrow(header + environmentLine + '\n' + keyLine)
  })

  // Vite hands over every VITE_ variable; a setting a later ticket adds must not break an older checkout.
  it('ignores a setting it does not know and does not return it', () => {
    expect(parseEnv({ ...valid, VITE_OTHER: 'x' })).toEqual({
      VITE_ENVIRONMENT: 'staging',
      VITE_CLERK_PUBLISHABLE_KEY: testKey,
    })
  })
})

describe('readEnv', () => {
  afterEach(() => {
    vi.unstubAllEnvs()
  })

  it('reads the settings Vite puts on import.meta.env', () => {
    vi.stubEnv('VITE_ENVIRONMENT', 'production')
    vi.stubEnv('VITE_CLERK_PUBLISHABLE_KEY', liveKey)

    expect(readEnv()).toEqual({
      VITE_ENVIRONMENT: 'production',
      VITE_CLERK_PUBLISHABLE_KEY: liveKey,
    })
  })

  it('refuses a missing setting with the same message', () => {
    vi.stubEnv('VITE_ENVIRONMENT', '')
    vi.stubEnv('VITE_CLERK_PUBLISHABLE_KEY', testKey)

    expect(() => readEnv()).toThrow(header + environmentLine)
  })
})
