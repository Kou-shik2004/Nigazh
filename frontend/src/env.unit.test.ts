import { afterEach, describe, expect, it, vi } from 'vitest'

import { parseEnv, readEnv } from '@/env'

const message =
  'Invalid frontend settings (the VITE_ settings are public and are checked before dev and build):\n' +
  '  VITE_ENVIRONMENT: must be one of development, staging, production'

describe('parseEnv', () => {
  it.each(['development', 'staging', 'production'])('accepts %s', (value) => {
    expect(parseEnv({ VITE_ENVIRONMENT: value })).toEqual({ VITE_ENVIRONMENT: value })
  })

  it.each([
    ['is missing', {}],
    ['is empty', { VITE_ENVIRONMENT: '' }],
    ['is not one of the names', { VITE_ENVIRONMENT: 'prod' }],
    ['has the wrong case', { VITE_ENVIRONMENT: 'Production' }],
    ['is not a string', { VITE_ENVIRONMENT: 1 }],
  ])('refuses a setting that %s, and names it', (_name, source) => {
    expect(() => parseEnv(source)).toThrow(message)
  })

  // Vite hands over every VITE_ variable; a setting a later ticket adds must not break an older checkout.
  it('ignores a setting it does not know and does not return it', () => {
    expect(parseEnv({ VITE_ENVIRONMENT: 'staging', VITE_OTHER: 'x' })).toEqual({
      VITE_ENVIRONMENT: 'staging',
    })
  })
})

describe('readEnv', () => {
  afterEach(() => {
    vi.unstubAllEnvs()
  })

  it('reads the settings Vite puts on import.meta.env', () => {
    vi.stubEnv('VITE_ENVIRONMENT', 'production')

    expect(readEnv()).toEqual({ VITE_ENVIRONMENT: 'production' })
  })

  it('refuses a missing setting with the same message', () => {
    vi.stubEnv('VITE_ENVIRONMENT', '')

    expect(() => readEnv()).toThrow(message)
  })
})
