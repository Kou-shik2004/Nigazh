import type { Block } from '@/client/types.gen'
import { formatRupees } from '@/lib/format'

import { type Camera, type Frame, originOf, SEAT_SHARE } from './camera'
import { type Layout, seatAt } from './hit-test'
import { freeCount, isFree, type SeatStates } from './seat-state'

// The seat map's drawing (frontend design 5, "How it is drawn"): plain canvas calls, no React.

// CSS pixels of pitch: under the first a Block is one shaded rectangle; from the second a Seat shows its number.
const DETAIL_FROM = 4
const NUMBERS_FROM = 18

export type Colours = {
  stage: string
  name: string
  available: string
  taken: string
  takenMark: string
  selected: string
  selectedMark: string
  ring: string
  font: string
}

export type Scene = { blocks: Block[]; states: SeatStates | undefined }

// What a draw shows: the scene and the Seats the Buyer has selected.
export type Picture = Scene & {
  selected: ReadonlySet<number>
  // The Seat the keyboard is on, `null` when the map has no focus.
  focus: number | null
}

// Where the layout's point 0,0 is on the canvas, and the pitch.
type Placing = { zoom: number; x: number; y: number }

type Box = Layout['blocks'][number]
type Size = { width: number; height: number }

// One Block's Seats: three paths (available outlines, taken fills, taken crosses), so 15,000 Seats are a few draw
// calls. A state is told by shape and fill, never by colour alone (WCAG 1.4.1). Rows outside the canvas are skipped.
function drawSeats(
  context: CanvasRenderingContext2D,
  box: Box,
  { states, selected }: Picture,
  camera: Placing,
  view: Size,
  colours: Colours,
  now: number,
) {
  const { zoom } = camera
  const size = zoom * SEAT_SHARE
  const available = new Path2D()
  const taken = new Path2D()
  const crosses = new Path2D()
  const chosen = new Path2D()
  const checks = new Path2D()
  const numbers: [string, number, number][] = []
  for (let row = 0; row < box.height; row++) {
    const top = camera.y + (box.y + row) * zoom + zoom * 0.1
    if (top + size < 0 || top > view.height) continue
    for (let place = 0; place < box.width; place++) {
      const left = camera.x + (box.x + place) * zoom + zoom * 0.1
      if (left + size < 0 || left > view.width) continue
      const index = box.firstIndex + row * box.width + place
      const free = !states || isFree(states, index, now)
      if (free && selected.has(index)) {
        chosen.rect(left, top, size, size)
        checks.moveTo(left + size * 0.25, top + size * 0.5)
        checks.lineTo(left + size * 0.45, top + size * 0.7)
        checks.lineTo(left + size * 0.75, top + size * 0.3)
      } else if (free) {
        available.rect(left, top, size, size)
        if (zoom >= NUMBERS_FROM) {
          numbers.push([String(place + 1), left + size / 2, top + size / 2])
        }
      } else {
        taken.rect(left, top, size, size)
        crosses.moveTo(left + size * 0.25, top + size * 0.25)
        crosses.lineTo(left + size * 0.75, top + size * 0.75)
        crosses.moveTo(left + size * 0.75, top + size * 0.25)
        crosses.lineTo(left + size * 0.25, top + size * 0.75)
      }
    }
  }
  context.lineWidth = 1
  context.strokeStyle = colours.available
  context.stroke(available)
  context.fillStyle = colours.taken
  context.fill(taken)
  context.strokeStyle = colours.takenMark
  context.stroke(crosses)
  context.fillStyle = colours.selected
  context.fill(chosen)
  context.strokeStyle = colours.selectedMark
  context.stroke(checks)
  context.fillStyle = colours.name
  context.font = `${Math.round(zoom * 0.4)}px ${colours.font}`
  for (const [text, x, y] of numbers) context.fillText(text, x, y)
}

// Zoomed far out, a Block is one rectangle, shaded by its share of free Seats.
function drawShade(
  context: CanvasRenderingContext2D,
  box: Box,
  states: SeatStates | undefined,
  camera: Placing,
  colours: Colours,
  now: number,
) {
  const count = box.width * box.height
  const share = states ? freeCount(states, box.firstIndex, count, now) / count : 0
  const area = [
    camera.x + box.x * camera.zoom,
    camera.y + box.y * camera.zoom,
    box.width * camera.zoom,
    box.height * camera.zoom,
  ] as const
  if (states) {
    context.fillStyle = colours.taken
    context.fillRect(...area)
    context.globalAlpha = share
    context.fillStyle = colours.available
    context.fillRect(...area)
    context.globalAlpha = 1
  }
  context.lineWidth = 1
  context.strokeStyle = colours.available
  context.strokeRect(...area)
}

// On a shaded Block the selected Seats are still shown, at least 3 px so they can be seen.
function drawChosen(
  context: CanvasRenderingContext2D,
  frame: Frame,
  { selected }: Picture,
  placing: Placing,
  colours: Colours,
) {
  const size = Math.max(placing.zoom, 3)
  context.fillStyle = colours.selected
  for (const index of selected) {
    const seat = seatAt(frame.layout, index)
    if (!seat) continue
    const x = placing.x + seat.x * placing.zoom - size / 2
    const y = placing.y + seat.y * placing.zoom - size / 2
    context.fillRect(x, y, size, size)
  }
}

// The keyboard's ring around the focused Seat, at least 8 px so it shows when zoomed far out.
function drawFocus(
  context: CanvasRenderingContext2D,
  frame: Frame,
  index: number,
  placing: Placing,
  colours: Colours,
) {
  const seat = seatAt(frame.layout, index)
  if (!seat) return
  const size = Math.max(placing.zoom, 8)
  const x = placing.x + seat.x * placing.zoom - size / 2
  const y = placing.y + seat.y * placing.zoom - size / 2
  context.lineWidth = 2
  context.strokeStyle = colours.ring
  context.strokeRect(x, y, size, size)
}

// The whole map. Before the seat map read answers, the Blocks are drawn as outlines only (frontend design 4). Block
// names are drawn with the canvas's text call, so a name that looks like markup stays text (coverage 06, item 12).
export function drawSeatMap(
  context: CanvasRenderingContext2D,
  scene: Picture,
  frame: Frame,
  camera: Camera,
  stage: string,
  colours: Colours,
  now: number,
) {
  const view = { width: frame.width, height: frame.height }
  const placing = { zoom: camera.zoom, ...originOf(camera, frame) }
  context.clearRect(0, 0, view.width, view.height)
  const middle = placing.x + (frame.layout.width * camera.zoom) / 2
  // The middle of the band above the layout's point `y`.
  const bandAt = (y: number) => placing.y + (y - frame.margin / 2) * camera.zoom
  context.textAlign = 'center'
  context.textBaseline = 'middle'
  context.font = `12px ${colours.font}`
  context.fillStyle = colours.stage
  context.fillText(stage, middle, bandAt(0))
  frame.layout.blocks.forEach((box, position) => {
    const block = scene.blocks[position]
    if (!block) return
    context.font = `12px ${colours.font}`
    context.fillStyle = colours.name
    context.fillText(
      `${block.name} · ${formatRupees(block.price)}`,
      middle,
      bandAt(box.y),
      view.width,
    )
    if (scene.states && camera.zoom >= DETAIL_FROM) {
      drawSeats(context, box, scene, placing, view, colours, now)
    } else {
      drawShade(context, box, scene.states, placing, colours, now)
    }
  })
  if (camera.zoom < DETAIL_FROM) drawChosen(context, frame, scene, placing, colours)
  if (scene.focus !== null) drawFocus(context, frame, scene.focus, placing, colours)
}
