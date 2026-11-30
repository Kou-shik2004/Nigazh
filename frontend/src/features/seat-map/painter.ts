import { serverClockOffset } from '@/lib/api'
import { strings } from '@/strings'

import { type Frame, frameFor, type SavedView, toCamera } from './camera'
import { type Colours, drawSeatMap, type Picture, type Scene } from './draw'
import { nextEnd } from './seat-state'

// The draw loop (frontend design 5): at most one draw per animation frame, only when something asked for it.

// A canvas cannot use classes, so the colours are read from the tokens, and again when the theme changes. The legend uses the same tokens as
// classes, which also makes Tailwind keep them in the built CSS.
function coloursOf(element: Element): Colours {
  const style = getComputedStyle(element)
  const token = (name: string) => style.getPropertyValue(`--color-${name}`).trim()
  return {
    stage: token('muted-foreground'),
    name: token('foreground'),
    available: token('seat-available'),
    taken: token('seat-taken'),
    takenMark: token('seat-taken-mark'),
    selected: token('seat-selected'),
    selectedMark: token('seat-selected-mark'),
    ring: token('ring'),
    font: style.fontFamily,
  }
}

// Sizes the canvas to its box and the screen's pixel density.
function measure(canvas: HTMLCanvasElement, scene: Scene): Frame {
  const frame = frameFor(scene.blocks, canvas.clientWidth, window.innerHeight * 0.8)
  const ratio = window.devicePixelRatio
  const width = Math.round(frame.width * ratio)
  const height = Math.round(frame.height * ratio)
  canvas.style.height = `${frame.height}px`
  // Setting a canvas's size clears it and costs memory work, so only when it changed.
  if (canvas.width !== width) canvas.width = width
  if (canvas.height !== height) canvas.height = height
  return frame
}

type Latest = () => { scene: Picture; view: SavedView }

export function createPainter(
  canvas: HTMLCanvasElement,
  latest: Latest,
  onCrash: (error: unknown) => void,
  // After each draw, with the geometry it used: for what is laid over the canvas.
  drawn: () => void,
) {
  let colours = coloursOf(canvas)
  let frame: Frame | null = null
  let pending: number | null = null
  let expiry: ReturnType<typeof setTimeout> | undefined
  let stopped = false

  function redraw() {
    if (!stopped) pending ??= requestAnimationFrame(draw)
  }

  function draw() {
    pending = null
    const { scene, view } = latest()
    const now = Date.now() + serverClockOffset()
    try {
      frame = measure(canvas, scene)
      const context = canvas.getContext('2d')
      if (!context) throw new Error('The canvas has no 2d context')
      const ratio = window.devicePixelRatio
      context.setTransform(ratio, 0, 0, ratio, 0, 0)
      const camera = toCamera(view, frame)
      drawSeatMap(context, scene, frame, camera, strings.seatMap.stage, colours, now)
    } catch (error) {
      onCrash(error)
      return
    }
    drawn()
    // A reserved Seat turns available at its end time, by the server's clock, with no message (frontend design 6).
    clearTimeout(expiry)
    const next = scene.states ? nextEnd(scene.states, now) : null
    if (next !== null) expiry = setTimeout(redraw, next - now)
  }

  const observer = new ResizeObserver(redraw)
  observer.observe(canvas)
  const theme = new MutationObserver(() => {
    colours = coloursOf(canvas)
    redraw()
  })
  theme.observe(document.documentElement, { attributeFilter: ['data-theme'] })
  // The web font may arrive after the first frame; canvas text does not redraw itself.
  void document.fonts.ready.then(redraw)

  return {
    redraw,
    // The geometry of the last draw, `null` before the first.
    frame: () => frame,
    destroy: () => {
      stopped = true
      observer.disconnect()
      theme.disconnect()
      if (pending !== null) cancelAnimationFrame(pending)
      clearTimeout(expiry)
    },
  }
}
