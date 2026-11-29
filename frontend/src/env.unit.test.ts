import { afterEach, describe, expect, it, vi } from 'vitest'

import { demoLogins, parseEnv, readEnv } from '@/env'

const header =
  'Invalid frontend settings (the VITE_ settings are public and are checked before dev and build):\n'
const environmentLine = '  VITE_ENVIRONMENT: must be one of development, staging, production'
const keyLine =
  '  VITE_CLERK_PUBLISHABLE_KEY: must be a Clerk publishable key (it starts with pk_test_ or pk_live_)'
const turnstileLine = '  VITE_TURNSTILE_SITE_KEY: must be a Turnstile site key'
const siteLine =
  '  VITE_SITE_URL: must be the address of the site, such as https://example.com (no path, no slash at the end)'

// Made-up keys that only have the shape of Clerk's (`pk_`, the mode, something). They are written so a secret scanner
// does not take them for real ones: gitleaks reads the whole history, and one hit would stay red for good.
const testKey = 'pk_test_example-not-a-real-key'
const liveKey = 'pk_live_example-not-a-real-key'
// The address the site is reached at: Open Graph needs full addresses, and a crawler runs no JavaScript (E11).
const siteUrl = 'https://rowlight.example'
const valid = {
  VITE_ENVIRONMENT: 'staging',
  VITE_CLERK_PUBLISHABLE_KEY: testKey,
  VITE_TURNSTILE_SITE_KEY: '1x00000000000000000000AA',
  VITE_SITE_URL: siteUrl,
}

// A Sentry DSN is a public address (it ships in the page), but a made-up one keeps secret scanners quiet. A production
// build must have the DSN and the release (the commit it was built from), so a crash arrives named and readable (E8).
const dsn = 'https://publicexample@sentry.invalid/1'
const release = '0123456789abcdef0123456789abcdef01234567'
const production = {
  ...valid,
  VITE_ENVIRONMENT: 'production',
  VITE_SENTRY_DSN: dsn,
  VITE_RELEASE: release,
}

// What a production build needs besides (the Sentry settings, below), for the tests that run it.
const forProduction = { VITE_SENTRY_DSN: dsn, VITE_RELEASE: release }

describe('parseEnv', () => {
  // Production needs the two Sentry settings too (below), so it is checked with them.
  it.each(['development', 'staging'])('accepts the environment %s', (value) => {
    expect(parseEnv({ ...valid, VITE_ENVIRONMENT: value })).toEqual({
      VITE_ENVIRONMENT: value,
      VITE_CLERK_PUBLISHABLE_KEY: testKey,
      VITE_TURNSTILE_SITE_KEY: '1x00000000000000000000AA',
      VITE_SITE_URL: siteUrl,
    })
  })

  it('accepts the production environment with its Sentry settings', () => {
    expect(parseEnv(production)).toEqual(production)
  })

  it.each([testKey, liveKey])('accepts the publishable key %s', (key) => {
    expect(parseEnv({ ...valid, VITE_CLERK_PUBLISHABLE_KEY: key })).toEqual({
      VITE_ENVIRONMENT: 'staging',
      VITE_CLERK_PUBLISHABLE_KEY: key,
      VITE_TURNSTILE_SITE_KEY: '1x00000000000000000000AA',
      VITE_SITE_URL: siteUrl,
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
    expect(() => parseEnv({})).toThrow(
      [header + environmentLine, keyLine, turnstileLine, siteLine].join('\n'),
    )
  })

  // Vite hands over every VITE_ variable; a setting a later ticket adds must not break an older checkout.
  it('ignores a setting it does not know and does not return it', () => {
    expect(parseEnv({ ...valid, VITE_OTHER: 'x' })).toEqual({
      VITE_ENVIRONMENT: 'staging',
      VITE_CLERK_PUBLISHABLE_KEY: testKey,
      VITE_TURNSTILE_SITE_KEY: '1x00000000000000000000AA',
      VITE_SITE_URL: siteUrl,
    })
  })
})

describe('parseEnv, the site address', () => {
  it.each([
    ['https', 'https://rowlight.example', 'staging'],
    ['https with a port', 'https://rowlight.example:8443', 'production'],
    ['http on a development machine', 'http://localhost:5173', 'development'],
  ])('accepts %s', (_name, value, environment) => {
    const env = { ...valid, VITE_ENVIRONMENT: environment, VITE_SITE_URL: value, ...forProduction }

    expect(parseEnv(env).VITE_SITE_URL).toBe(value)
  })

  it.each([
    ['is missing', undefined],
    ['is empty', ''],
    ['is not an address', 'rowlight.example'],
    ['is not a string', 5],
    ['ends with a slash', 'https://rowlight.example/'],
    ['has a path', 'https://rowlight.example/app'],
    ['has a query', 'https://rowlight.example?a=1'],
    ['is not http or https', 'ftp://rowlight.example'],
  ])('refuses an address that %s, and names it', (_name, value) => {
    expect(() => parseEnv({ ...valid, VITE_SITE_URL: value })).toThrow(header + siteLine)
  })

  // Staging and production are reached over https, so an http address there is a mistake; `http` is for a developer's
  // own machine.
  it.each(['staging', 'production'])('refuses http in %s', (environment) => {
    expect(() =>
      parseEnv({
        ...valid,
        VITE_ENVIRONMENT: environment,
        VITE_SITE_URL: 'http://rowlight.example',
        ...forProduction,
      }),
    ).toThrow(header + '  VITE_SITE_URL: must start with https:// in staging and production')
  })
})

describe('parseEnv, the Sentry settings', () => {
  const dsnLine = '  VITE_SENTRY_DSN: must be a Sentry DSN (an https address)'
  const releaseLine = '  VITE_RELEASE: must be the commit SHA (7 to 40 hex characters)'

  it.each([
    ['VITE_SENTRY_DSN', '  VITE_SENTRY_DSN: is required in a production build'],
    ['VITE_RELEASE', '  VITE_RELEASE: is required in a production build'],
  ])('refuses a production build without %s, and names it', (name, line) => {
    expect(() => parseEnv({ ...production, [name]: undefined })).toThrow(header + line)
  })

  it('names both when a production build has neither', () => {
    expect(() => parseEnv(productionWithoutSentry())).toThrow(
      header +
        '  VITE_SENTRY_DSN: is required in a production build\n' +
        '  VITE_RELEASE: is required in a production build',
    )
  })

  it('names the Sentry settings together with a wrong Clerk key', () => {
    expect(() =>
      parseEnv({ ...productionWithoutSentry(), VITE_CLERK_PUBLISHABLE_KEY: 'nope' }),
    ).toThrow(
      header +
        keyLine +
        '\n  VITE_SENTRY_DSN: is required in a production build\n' +
        '  VITE_RELEASE: is required in a production build',
    )
  })

  it.each([
    ['is not an address', 'not a url'],
    ['is not https', 'http://publicexample@sentry.invalid/1'],
    ['is empty', ''],
  ])('refuses a DSN that %s', (_name, value) => {
    expect(() => parseEnv({ ...production, VITE_SENTRY_DSN: value })).toThrow(header + dsnLine)
  })

  it.each([
    ['is a branch name', 'main'],
    ['has capital letters', 'ABCDEF1'],
    ['is too short', 'abcdef'],
    ['is too long', 'a'.repeat(41)],
    ['is empty', ''],
  ])('refuses a release that %s', (_name, value) => {
    expect(() => parseEnv({ ...production, VITE_RELEASE: value })).toThrow(header + releaseLine)
  })

  it.each([
    ['the shortest', 'abcdef1'],
    ['the longest', 'a'.repeat(40)],
  ])('accepts %s release', (_name, value) => {
    expect(parseEnv({ ...production, VITE_RELEASE: value }).VITE_RELEASE).toBe(value)
  })

  // Staging and development send nothing to Sentry (E15), so they need neither, and a wrong one is still named.
  it.each(['development', 'staging'])('does not need them in %s', (environment) => {
    expect(parseEnv({ ...valid, VITE_ENVIRONMENT: environment }).VITE_SENTRY_DSN).toBeUndefined()
  })

  it('still checks them when they are given outside production', () => {
    expect(() => parseEnv({ ...valid, VITE_SENTRY_DSN: 'not a url' })).toThrow(header + dsnLine)
  })
})

function productionWithoutSentry() {
  return { ...valid, VITE_ENVIRONMENT: 'production' }
}

describe('readEnv', () => {
  afterEach(() => {
    vi.unstubAllEnvs()
  })

  it('reads the settings Vite puts on import.meta.env', () => {
    vi.stubEnv('VITE_ENVIRONMENT', 'production')
    vi.stubEnv('VITE_CLERK_PUBLISHABLE_KEY', liveKey)
    vi.stubEnv('VITE_TURNSTILE_SITE_KEY', '1x00000000000000000000AA')
    vi.stubEnv('VITE_SITE_URL', siteUrl)
    vi.stubEnv('VITE_SENTRY_DSN', dsn)
    vi.stubEnv('VITE_RELEASE', release)

    expect(readEnv()).toEqual({
      VITE_ENVIRONMENT: 'production',
      VITE_CLERK_PUBLISHABLE_KEY: liveKey,
      VITE_TURNSTILE_SITE_KEY: '1x00000000000000000000AA',
      VITE_SITE_URL: siteUrl,
      VITE_SENTRY_DSN: dsn,
      VITE_RELEASE: release,
    })
  })

  it('refuses a missing setting with the same message', () => {
    vi.stubEnv('VITE_ENVIRONMENT', '')
    vi.stubEnv('VITE_CLERK_PUBLISHABLE_KEY', testKey)
    vi.stubEnv('VITE_TURNSTILE_SITE_KEY', '1x00000000000000000000AA')
    vi.stubEnv('VITE_SITE_URL', siteUrl)

    expect(() => readEnv()).toThrow(header + environmentLine)
  })
})

describe('parseEnv, the Faro address', () => {
  const faroLine = '  VITE_FARO_URL: must be the address Faro sends to (an http or https address)'

  it.each(['http://localhost:12347/collect', 'https://faro.rowlight.example/collect/app-key'])(
    'accepts %s',
    (value) => {
      expect(parseEnv({ ...valid, VITE_FARO_URL: value }).VITE_FARO_URL).toBe(value)
    },
  )

  it.each([
    ['is empty', ''],
    ['is not an address', 'localhost'],
    ['is not http or https', 'ws://localhost:12347/collect'],
  ])('refuses an address that %s', (_name, value) => {
    expect(() => parseEnv({ ...valid, VITE_FARO_URL: value })).toThrow(header + faroLine)
  })
})

describe('the demo logins', () => {
  const buyer = {
    VITE_DEMO_BUYER_EMAIL: 'buyer@demo.invalid',
    VITE_DEMO_BUYER_PASSWORD: 'buyer-words',
  }

  it('lists only the logins whose email and password are set', () => {
    expect(demoLogins(parseEnv({ ...valid, ...buyer, VITE_DEMO_ORGANIZER_EMAIL: '' }))).toEqual([
      { role: 'buyer', email: 'buyer@demo.invalid', password: 'buyer-words' },
    ])
  })

  it('refuses half a login', () => {
    expect(() => parseEnv({ ...valid, VITE_DEMO_ORGANIZER_EMAIL: 'o@demo.invalid' })).toThrow(
      '  VITE_DEMO_ORGANIZER_PASSWORD: set the email and the password, or neither',
    )
  })
})
