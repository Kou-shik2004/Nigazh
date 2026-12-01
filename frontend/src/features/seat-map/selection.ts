import { z } from 'zod'
import { createJSONStorage, persist } from 'zustand/middleware'
import { createStore } from 'zustand/vanilla'

// The Seats clicked and not yet sent to reserve (frontend design 3 and 5): it lives only in this tab, one store per
// Show. The canvas reads it outside React's render, which is why it is a store (frontend design 1).

const KEPT_MS = 30 * 60_000

type Kept = { seats: number[]; savedAt: number }

export type Selection = Kept & {
  // `'limit'` when the Show allows no more; nothing is selected then.
  toggle: (index: number) => 'added' | 'removed' | 'limit'
  remove: (indexes: number[]) => void
  // The Seats of a reserve on its way: the stream may show them reserved, by this Buyer, before its answer.
  sending: number[]
  setSending: (indexes: number[]) => void
}

export type SelectionStore = ReturnType<typeof createSelectionStore>

export function createSelectionStore(showId: string, limit: number, seatCount: number) {
  const kept = z.object({
    seats: z
      .array(
        z
          .int()
          .min(0)
          .max(seatCount - 1),
      )
      .max(limit),
    savedAt: z.number(),
  })
  return createStore<Selection>()(
    persist(
      (set, get) => ({
        seats: [],
        savedAt: 0,
        sending: [],
        setSending: (sending) => set({ sending }),
        toggle: (index) => {
          const { seats, remove } = get()
          if (seats.includes(index)) {
            remove([index])
            return 'removed'
          }
          if (seats.length >= limit) return 'limit'
          set({ seats: [...seats, index], savedAt: Date.now() })
          return 'added'
        },
        remove: (indexes) =>
          set({
            seats: get().seats.filter((seat) => !indexes.includes(seat)),
            savedAt: Date.now(),
          }),
      }),
      {
        name: `seat-selection:${showId}`,
        version: 1,
        // There is one shape so far: an unknown version goes through the same check as any stored value.
        migrate: (stored) => stored as Kept,
        storage: createJSONStorage(() => sessionStorage),
        partialize: ({ seats, savedAt }): Kept => ({ seats, savedAt }),
        merge: (stored, current) => {
          const read = kept.safeParse(stored)
          if (!read.success || Date.now() - read.data.savedAt > KEPT_MS) return current
          return { ...current, ...read.data }
        },
      },
    ),
  )
}
