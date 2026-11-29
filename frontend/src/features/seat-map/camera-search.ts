import { z } from 'zod'

import { FITTED, type SavedView } from './camera'

// The camera in the URL (frontend design 5): absent when the whole map is shown. A value that cannot be one is dropped.
export const cameraSearch = z.object({
  z: z.number().min(1).max(100).optional().catch(undefined),
  x: z.number().min(-1).max(2).optional().catch(undefined),
  y: z.number().min(-1).max(2).optional().catch(undefined),
})

export type CameraSearch = z.output<typeof cameraSearch>

export function viewFromSearch(search: CameraSearch): SavedView {
  return { z: search.z ?? FITTED.z, x: search.x ?? FITTED.x, y: search.y ?? FITTED.y }
}

const round = (value: number) => Math.round(value * 1000) / 1000

export function searchFromView(view: SavedView): CameraSearch {
  if (round(view.z) <= 1) return { z: undefined, x: undefined, y: undefined }
  return { z: round(view.z), x: round(view.x), y: round(view.y) }
}
