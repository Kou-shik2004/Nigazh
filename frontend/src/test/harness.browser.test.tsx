import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { useState } from 'react'
import { describe, expect, it } from 'vitest'

import { worker } from '@/test/worker'

// One small component that touches every tool of the browser project: a real browser, Testing Library queries by
// role, `userEvent`, and MSW answering the request the click sends.
function Ping() {
  const [answer, setAnswer] = useState('nothing yet')
  async function ping() {
    const response = await fetch('/api/ping')
    setAnswer(await response.text())
  }
  return (
    <>
      <button onClick={ping}>Ping</button>
      <output>{answer}</output>
    </>
  )
}

describe('the browser test setup', () => {
  it('answers a request with the handler a test adds', async () => {
    worker.use(http.get('/api/ping', () => HttpResponse.text('pong')))
    const user = userEvent.setup()
    render(<Ping />)

    await user.click(screen.getByRole('button', { name: 'Ping' }))

    expect((await screen.findByText('pong')).textContent).toBe('pong')
  })

  // MSW 3 prints the error and answers a request with no handler with a 500; it never reaches the dev server.
  it('answers a request that no handler answers with a 500', async () => {
    const response = await fetch('/api/nothing-answers-this')

    expect(response.status).toBe(500)
  })

  // The first test above added /api/ping; this one runs after it in the same file and must not see it.
  it('drops the handlers of the previous test', async () => {
    const response = await fetch('/api/ping')

    expect(response.status).toBe(500)
  })
})
