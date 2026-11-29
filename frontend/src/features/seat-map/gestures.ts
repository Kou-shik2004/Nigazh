import { type Camera, type Frame, panBy, type Point, zoomAt } from './camera'

// Our own gestures on Pointer Events (frontend design 5): one pointer drags, two pinch, Ctrl or Cmd with the wheel
// zooms.

// A pointer that moved less than this between down and up is a tap, not a drag: a finger never holds perfectly still.
const TAP_SLOP = 8
// The wheel sends many events; the view is saved once they stop.
const WHEEL_REST_MS = 300
// One wheel notch is about 100 units, capped here: a factor of about 1.28. A trackpad pinch sends small steps.
const WHEEL_CAP = 25

export type Target = {
  // The camera and the canvas's geometry now, `null` before the first draw.
  current: () => { frame: Frame; camera: Camera } | null
  show: (camera: Camera) => void
  // Ends an animation: the hand wins.
  interrupt: () => void
  settle: () => void
  hover: (point: Point | null) => void
  tap: (point: Point) => void
}

type Pointer = { at: Point; start: Point }

function pinchOf(pointers: Map<number, Pointer>) {
  const [a, b] = [...pointers.values()]
  if (!a || !b) return null
  return {
    distance: Math.hypot(a.at.x - b.at.x, a.at.y - b.at.y),
    middle: { x: (a.at.x + b.at.x) / 2, y: (a.at.y + b.at.y) / 2 },
  }
}

function pointIn(canvas: HTMLCanvasElement, event: MouseEvent): Point {
  const box = canvas.getBoundingClientRect()
  return { x: event.clientX - box.left, y: event.clientY - box.top }
}

function listenToPointers(canvas: HTMLCanvasElement, target: Target, signal: AbortSignal) {
  // The pointers that are down: where each is and where it started.
  const pointers = new Map<number, Pointer>()
  let moved = false

  function down(event: PointerEvent) {
    if (event.button !== 0) return
    target.interrupt()
    canvas.setPointerCapture(event.pointerId)
    const at = pointIn(canvas, event)
    moved = pointers.size > 0
    pointers.set(event.pointerId, { at, start: at })
  }

  function move(event: PointerEvent) {
    const at = pointIn(canvas, event)
    const pointer = pointers.get(event.pointerId)
    if (!pointer) {
      if (event.pointerType !== 'touch') target.hover(at)
      return
    }
    const before = pinchOf(pointers)
    const from = pointer.at
    pointer.at = at
    const now = target.current()
    if (!now) return
    const after = pinchOf(pointers)
    if (before && after) {
      const zoomed = zoomAt(now.camera, now.frame, after.distance / before.distance, before.middle)
      const dx = after.middle.x - before.middle.x
      const dy = after.middle.y - before.middle.y
      target.show(panBy(zoomed, now.frame, dx, dy))
      return
    }
    moved ||= Math.hypot(at.x - pointer.start.x, at.y - pointer.start.y) >= TAP_SLOP
    if (moved) target.show(panBy(now.camera, now.frame, at.x - from.x, at.y - from.y))
  }

  function up(event: PointerEvent) {
    if (!pointers.delete(event.pointerId) || pointers.size > 0) return
    if (moved) target.settle()
    else if (event.type === 'pointerup') target.tap(pointIn(canvas, event))
  }

  canvas.addEventListener('pointerdown', down, { signal })
  canvas.addEventListener('pointermove', move, { signal })
  canvas.addEventListener('pointerup', up, { signal })
  canvas.addEventListener('pointercancel', up, { signal })
  canvas.addEventListener('pointerleave', () => target.hover(null), { signal })
}

// A plain wheel scrolls the page; with Ctrl or Cmd it zooms (a trackpad pinch arrives so too).
function listenToWheel(canvas: HTMLCanvasElement, target: Target, signal: AbortSignal) {
  let rest: ReturnType<typeof setTimeout> | undefined
  function wheel(event: WheelEvent) {
    if (!event.ctrlKey && !event.metaKey) return
    event.preventDefault()
    const now = target.current()
    if (!now) return
    target.interrupt()
    const delta = Math.max(-WHEEL_CAP, Math.min(WHEEL_CAP, event.deltaY))
    target.show(zoomAt(now.camera, now.frame, Math.exp(-delta / 100), pointIn(canvas, event)))
    clearTimeout(rest)
    rest = setTimeout(target.settle, WHEEL_REST_MS)
  }
  canvas.addEventListener('wheel', wheel, { signal, passive: false })
  signal.addEventListener('abort', () => clearTimeout(rest))
}

export function listenToGestures(canvas: HTMLCanvasElement, target: Target, signal: AbortSignal) {
  listenToPointers(canvas, target, signal)
  listenToWheel(canvas, target, signal)
}
