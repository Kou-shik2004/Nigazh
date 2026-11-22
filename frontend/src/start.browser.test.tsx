import { act, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { client } from '@/client/client.gen'
import { start } from '@/start'

function putRootInPage() {
  // The app reads the browser's address; the test page's own address is not a route of the app.
  window.history.replaceState(null, '', '/')
  const root = document.createElement('div')
  document.body.replaceChildren(root)
  return root
}

describe('start', () => {
  afterEach(() => {
    vi.unstubAllEnvs()
    document.body.replaceChildren()
  })

  it('renders the app when the settings are valid', async () => {
    vi.stubEnv('VITE_ENVIRONMENT', 'development')

    start(putRootInPage())

    expect((await screen.findByRole('heading', { level: 1, name: 'Rowlight' })).textContent).toBe(
      'Rowlight',
    )
  })

  // The config is changed first, so the check cannot pass on what an earlier test left in the shared client.
  it('configures the API client before the first page asks it for anything', async () => {
    vi.stubEnv('VITE_ENVIRONMENT', 'development')
    client.setConfig({ baseUrl: 'https://elsewhere.example', throwOnError: false })

    start(putRootInPage())

    await screen.findByRole('heading', { level: 1, name: 'Rowlight' })
    expect(client.getConfig()).toMatchObject({ baseUrl: '', throwOnError: true })
  })

  // `act` runs whatever React scheduled, so a render started before the check would be in the page afterwards.
  it('stops before it renders anything when a setting is wrong', async () => {
    vi.stubEnv('VITE_ENVIRONMENT', 'prod')
    const root = putRootInPage()

    await act(async () => {
      expect(() => start(root)).toThrow(
        'VITE_ENVIRONMENT: must be one of development, staging, production',
      )
    })

    expect(root.childElementCount).toBe(0)
  })

  it('stops when the page has no #root element', () => {
    vi.stubEnv('VITE_ENVIRONMENT', 'development')

    expect(() => start(null)).toThrow('index.html has no #root element')
  })
})
