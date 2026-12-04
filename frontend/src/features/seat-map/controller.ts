import {
  blockCamera,
  type Camera,
  FITTED,
  type Frame,
  GUTTER,
  originOf,
  type Point,
  type SavedView,
  TAP_PITCH,
  toCamera,
  toLayout,
  toView,
  zoomAt,
} from './camera'
import { NUMBERS_FROM, type Scene } from './draw'
import { listenToGestures } from './gestures'
import { glide } from './glide'
import { hitTest, type SeatPlace } from './hit-test'
import { createKeyboardFocus } from './keyboard-focus'
import { createPainter } from './painter'
import type { SelectionStore } from './selection'

// Everything the canvas does outside React (frontend design 5): it holds the camera, and joins the draw loop and the
// gestures. React passes the scene in and hears of taps, hovers and settled views.

const BUTTON_FACTOR = 1.5

export type Hover = { place: SeatPlace }

export type MapEvents = {
  // A tap on a Seat drawn large enough to select.
  onTap: (place: SeatPlace) => void
  // The Seat under a mouse or pen, `null` when none is.
  onHover: (hover: Hover | null) => void
  // A gesture, a button or a key ended: the view to keep.
  onViewSettled: (view: SavedView) => void
  onCrash: (error: unknown) => void
}

export type SeatMapController = {
  setScene: (scene: Scene) => void
  zoomIn: () => void
  zoomOut: () => void
  fit: () => void
  // The Seat the keyboard is on; with `ring` it is drawn, and moving to it brings it into view.
  setFocus: (index: number, ring: boolean) => void
  destroy: () => void
}

// `button` is the focus button laid over the focused Seat.
type Elements = { canvas: HTMLCanvasElement; label: HTMLElement; button: () => HTMLElement | null }

type Now = { frame: Frame; camera: Camera }

// A point on the row letters pinned at the left edge hits nothing: the Seat under them cannot be seen. Unpinned, no
// Seat is that close to the edge either, so the rule needs no check of where each Block is.
function placeAt(now: Now, point: Point): SeatPlace | null {
  if (now.camera.zoom >= NUMBERS_FROM && point.x < now.camera.zoom * GUTTER) return null
  const at = toLayout(now.camera, now.frame, point)
  return hitTest(now.frame.layout, at.x, at.y)
}

// Above the Seat, and to its left on the canvas's right half so that it stays inside.
function putLabel(label: HTMLElement, now: Now, place: SeatPlace) {
  const origin = originOf(now.camera, now.frame)
  const x = origin.x + place.x * now.camera.zoom
  const y = origin.y + (place.y - 0.5) * now.camera.zoom
  const shift = x > now.frame.width / 2 ? '-100%' : '0%'
  label.style.transform = `translate(${x}px, ${y}px) translate(${shift}, -100%)`
}

export function createSeatMapController(
  { canvas, label, button }: Elements,
  // Read at each draw, without a React render (frontend design 1). Absent where nothing can be selected.
  selection: SelectionStore | undefined,
  firstScene: Scene,
  firstView: SavedView,
  events: MapEvents,
): SeatMapController {
  const stop = new AbortController()
  let scene = firstScene
  let view = firstView
  let hovered: number | null = null
  let interrupt: () => void = () => undefined
  const latest = () => ({
    scene: {
      ...scene,
      selected: new Set(selection?.getState().seats),
      focus: keyboard.ringed(),
    },
    view,
  })
  const painter = createPainter(canvas, latest, events.onCrash, () => keyboard.placeButton())
  const unsubscribe = selection?.subscribe(painter.redraw)

  const current = (): Now | null => {
    const frame = painter.frame()
    return frame && { frame, camera: toCamera(view, frame) }
  }

  // The label follows the pointer's Seat; React hears of it only when the Seat changes.
  function hover(point: Point | null) {
    const now = current()
    const place = point && now ? placeAt(now, point) : null
    if (place && now) putLabel(label, now, place)
    if ((place?.index ?? null) === hovered) return
    hovered = place?.index ?? null
    events.onHover(place && { place })
  }

  function show(camera: Camera) {
    const frame = painter.frame()
    if (!frame) return
    view = toView(camera, frame)
    hover(null)
    painter.redraw()
  }

  const settle = () => events.onViewSettled(view)

  function moveTo(target: Camera) {
    const now = current()
    if (!now) return
    interrupt()
    interrupt = glide(now.camera, target, show, settle)
  }

  function zoomBy(factor: number) {
    const now = current()
    if (!now) return
    const middle = { x: now.frame.width / 2, y: now.frame.height / 2 }
    moveTo(zoomAt(now.camera, now.frame, factor, middle))
  }

  function tap(point: Point) {
    const now = current()
    const place = now && placeAt(now, point)
    if (!now || !place) return
    if (now.camera.zoom < TAP_PITCH) moveTo(blockCamera(now.frame, place))
    else events.onTap(place)
  }

  const keyboard = createKeyboardFocus({
    button,
    current,
    show,
    interrupt: () => interrupt(),
    settle,
    redraw: painter.redraw,
  })

  listenToGestures(
    canvas,
    { current, show, interrupt: () => interrupt(), settle, hover, tap },
    stop.signal,
  )

  return {
    setScene: (next) => {
      scene = next
      painter.redraw()
    },
    zoomIn: () => zoomBy(BUTTON_FACTOR),
    zoomOut: () => zoomBy(1 / BUTTON_FACTOR),
    fit: () => {
      const frame = painter.frame()
      if (frame) moveTo(toCamera(FITTED, frame))
    },
    setFocus: keyboard.set,
    destroy: () => {
      keyboard.destroy()
      stop.abort()
      unsubscribe?.()
      interrupt()
      painter.destroy()
    },
  }
}
