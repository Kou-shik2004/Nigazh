import { z } from 'zod'

// The pass of a queued Show (3.8; frontend design 3): signed by the server, kept by the browser per Show in
// `sessionStorage` until its end, so a reload keeps it. Sign-out empties the whole `sessionStorage` (`lib/api.ts`).
// The server checks the pass; the schema here only keeps a bad value out of the pages.

const passShape = z.object({ pass: z.string().min(1), passEndsAt: z.int() })
export type QueuePass = z.infer<typeof passShape>

const kept = passShape.extend({ version: z.literal(1) })

// One shape so far: an unknown version goes through the same check as any stored value.
function migrate(stored: unknown): unknown {
  return stored
}

function key(showId: string): string {
  return `queue-pass:${showId}`
}

// The data of a stream's `admitted` message.
export function parsePass(data: string): QueuePass {
  return passShape.parse(JSON.parse(data))
}

export function savePass(showId: string, pass: QueuePass): void {
  sessionStorage.setItem(key(showId), JSON.stringify({ version: 1, ...pass }))
}

export function removePass(showId: string): void {
  sessionStorage.removeItem(key(showId))
}

function parseJson(text: string): unknown {
  try {
    return JSON.parse(text)
  } catch {
    // Edited by hand: as good as none.
    return null
  }
}

// `now` is the server's clock. A value that fails the check, or has ended, is dropped as if none were stored.
export function readPass(showId: string, now: number): QueuePass | null {
  const stored = sessionStorage.getItem(key(showId))
  if (stored === null) return null
  const read = kept.safeParse(migrate(parseJson(stored)))
  if (!read.success || read.data.passEndsAt <= now) {
    removePass(showId)
    return null
  }
  return { pass: read.data.pass, passEndsAt: read.data.passEndsAt }
}
