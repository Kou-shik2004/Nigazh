import type { Camera } from './camera'

const ANIMATION_MS = 200

// Moves the camera there over a fifth of a second; a person who asked for less motion sees it jump (frontend design 5).
// Returns the function that stops it.
export function glide(
  from: Camera,
  to: Camera,
  show: (camera: Camera) => void,
  arrived: () => void,
): () => void {
  if (matchMedia('(prefers-reduced-motion: reduce)').matches) {
    show(to)
    arrived()
    return () => undefined
  }
  const start = performance.now()
  let frame: number
  const step = (time: number) => {
    const done = Math.min(1, Math.max(0, (time - start) / ANIMATION_MS))
    const eased = 1 - (1 - done) ** 3
    const mix = (a: number, b: number) => a + (b - a) * eased
    show({
      zoom: from.zoom * (to.zoom / from.zoom) ** eased,
      cx: mix(from.cx, to.cx),
      cy: mix(from.cy, to.cy),
    })
    if (done < 1) frame = requestAnimationFrame(step)
    else arrived()
  }
  frame = requestAnimationFrame(step)
  return () => cancelAnimationFrame(frame)
}
