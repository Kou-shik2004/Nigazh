import { MutationObserver, QueryObserver, type QueryClient } from '@tanstack/react-query'
import { http, HttpResponse } from 'msw'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { accountsReadMeOptions, organizersApplyMutation } from '@/client/@tanstack/react-query.gen'
import { configureApi } from '@/lib/api'
import { ApiError } from '@/lib/errors'
import { createQueryClient } from '@/lib/query-client'
import { must } from '@/test/helpers'
import { worker } from '@/test/worker'

const me = { id: 'f0a1', role: 'buyer' }

function errorBody(code: string, status: number) {
  return { code, message: 'a message', status, override: false, errors: [] }
}

// The retry delay is the library's (1 s, then 2 s). Most tests make it 1 ms; one test below keeps the real one.
function quickClient(): QueryClient {
  const queryClient = createQueryClient()
  queryClient.setDefaultOptions({
    ...queryClient.getDefaultOptions(),
    queries: { ...queryClient.getDefaultOptions().queries, retryDelay: 1 },
  })
  return queryClient
}

// Answers `GET /me` with the next of the given answers (the last one repeats) and counts the calls.
function answerWith(...answers: Array<() => Response>) {
  const calls: number[] = []
  worker.use(
    http.get('/api/v1/me', () => {
      calls.push(Date.now())
      return must(answers[Math.min(calls.length, answers.length) - 1])()
    }),
  )
  return calls
}

const serverError = (status: number) => () =>
  HttpResponse.json(errorBody('INTERNAL_SERVER_ERROR', status), { status })
const ok = () => HttpResponse.json(me)

function settle(queryClient: QueryClient) {
  return new Promise<{ status: string; data: unknown; error: unknown }>((resolve) => {
    const observer = new QueryObserver(queryClient, accountsReadMeOptions())
    const unsubscribe = observer.subscribe((result) => {
      if (result.status === 'pending') return
      unsubscribe()
      resolve({ status: result.status, data: result.data, error: result.error })
    })
  })
}

beforeEach(() => configureApi())

describe('how many times a read is tried', () => {
  it('succeeds on the third try after two 500 answers', async () => {
    const calls = answerWith(serverError(500), serverError(500), ok)

    const result = await settle(quickClient())

    expect(calls).toHaveLength(3)
    expect(result).toMatchObject({ status: 'success', data: me })
  })

  it.each([
    ['500', serverError(500)],
    ['503', serverError(503)],
    ['a network failure', () => HttpResponse.error()],
  ])('stops after exactly three tries when every answer is %s', async (_name, answer) => {
    const calls = answerWith(answer)

    const result = await settle(quickClient())

    expect(calls).toHaveLength(3)
    expect(result.status).toBe('error')
  })

  it.each([400, 401, 403, 404, 429])('does not retry a %i', async (status) => {
    const calls = answerWith(() => HttpResponse.json(errorBody('SOME_CODE', status), { status }))

    const result = await settle(quickClient())

    expect(calls).toHaveLength(1)
    expect(result.error).toBeInstanceOf(ApiError)
    expect(result.error).toMatchObject({ status })
  })

  // The delay is the library's default: 1 s after the first failure, 2 s after the second. A client that turned it
  // off would hammer a server that is already failing.
  it('waits longer before each retry', async () => {
    const calls = answerWith(serverError(503))

    await settle(createQueryClient())

    expect(calls).toHaveLength(3)
    const [first, second, third] = calls as [number, number, number]
    expect(second - first).toBeGreaterThanOrEqual(950)
    expect(third - second).toBeGreaterThanOrEqual(1950)
  }, 10_000)
})

describe('how many times a change is tried', () => {
  it('never retries a mutation, even after a 500', async () => {
    let calls = 0
    worker.use(
      http.put('/api/v1/organizer/profile', () => {
        calls += 1
        return HttpResponse.json(errorBody('INTERNAL_SERVER_ERROR', 500), { status: 500 })
      }),
    )
    const observer = new MutationObserver(quickClient(), organizersApplyMutation())

    await observer
      .mutate({
        body: {
          organizationName: 'Night Owls',
          phone: '+91 98765 43210',
          about: 'Club nights in Pune',
        },
      })
      .catch(() => undefined)

    expect(calls).toBe(1)
  })
})

describe('how fresh a read stays when it states nothing', () => {
  afterEach(() => vi.useRealTimers())

  // 30 s: the shortest non-zero time of frontend design 3's freshness table, so a query that forgets to say its own is
  // never older than the table allows.
  it.each([
    [29_999, 1],
    [30_001, 2],
  ])('after %i ms the next read makes %i call(s) in all', async (elapsed, callsInAll) => {
    vi.useFakeTimers({ toFake: ['Date'] })
    const calls = answerWith(ok)
    const queryClient = createQueryClient()

    await queryClient.fetchQuery(accountsReadMeOptions())
    vi.setSystemTime(Date.now() + elapsed)
    await queryClient.fetchQuery(accountsReadMeOptions())

    expect(calls).toHaveLength(callsInAll)
  })
})
