import { type Camera, type Frame, originOf, reveal } from './camera'
import { seatAt, type SeatPlace } from './hit-test'

// The keyboard's Seat on the canvas: where its button lies, and moving the camera to follow it.

// A held arrow key must not write the URL at every step.
const SETTLE_AFTER_MS = 300

type Host = {
  button: () => HTMLElement | null
  current: () => { frame: Frame; camera: Camera } | null
  show: (camera: Camera) => void
  interrupt: () => void
  settle: () => void
  redraw: () => void
}

// Covers the Seat, at least 44 px as every button here is; taps go through it to the canvas.
function putButton(element: HTMLElement, frame: Frame, camera: Camera, place: SeatPlace) {
  const origin = originOf(camera, frame)
  const size = Math.max(camera.zoom, 44)
  const x = origin.x + place.x * camera.zoom - size / 2
  const y = origin.y + place.y * camera.zoom - size / 2
  element.style.width = `${size}px`
  element.style.height = `${size}px`
  element.style.transform = `translate(${x}px, ${y}px)`
}

export function createKeyboardFocus(host: Host) {
  let index = 0
  let ring = false
  let later: ReturnType<typeof setTimeout> | undefined

  function placeButton() {
    const now = host.current()
    const place = now && seatAt(now.frame.layout, index)
    const element = host.button()
    if (now && place && element) putButton(element, now.frame, now.camera, place)
  }

  function follow() {
    const now = host.current()
    const place = now && seatAt(now.frame.layout, index)
    if (!now || !place) return
    host.interrupt()
    const camera = reveal(now.camera, now.frame, place)
    if (camera.cx === now.camera.cx && camera.cy === now.camera.cy) return
    host.show(camera)
    clearTimeout(later)
    later = setTimeout(host.settle, SETTLE_AFTER_MS)
  }

  return {
    // The Seat to draw the ring around, `null` when the map has no focus.
    ringed: () => (ring ? index : null),
    placeButton,
    set: (next: number, shown: boolean) => {
      const moved = next !== index
      index = next
      ring = shown
      if (shown) follow()
      placeButton()
      // The page scrolls to it, so the ring is never under the panel (WCAG 2.4.11).
      if (shown && moved) host.button()?.scrollIntoView({ block: 'nearest', inline: 'nearest' })
      host.redraw()
    },
    destroy: () => clearTimeout(later),
  }
}
