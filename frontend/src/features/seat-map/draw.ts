import type { Block } from '@/client/types.gen'
import { formatRupees } from '@/lib/format'
import { layoutBlocks } from '@/lib/seat-layout'

import { freeCount, isFree, type SeatStates } from './seat-state'

// The seat map's drawing (frontend design 5, "How it is drawn"): plain canvas calls, no React.

// CSS pixels: under the first a Block is one shaded rectangle; from the second a Seat shows its number.
const DETAIL_FROM = 4
const NUMBERS_FROM = 18
// The largest a Seat is drawn when the whole map fits, so a small Show is not a few huge squares.
const LARGEST_SEAT = 32
// The band above the Stage mark and above each Block, which holds its text.
const BAND = 24

export type Colours = {
  stage: string
  name: string
  available: string
  taken: string
  takenMark: string
  font: string
}

export type Camera = { zoom: number; x: number; y: number; gap: number; height: number }

export type Scene = { blocks: Block[]; states: SeatStates | undefined }

// The whole map in `width` by at most `maxHeight`: how large one Seat pitch is, where the map starts, and how tall the
// canvas has to be. Zoom and pan (15-02) replace the numbers, not the drawing.
export function fitCamera(blocks: Block[], width: number, maxHeight: number): Camera {
  const across = Math.max(1, ...blocks.map((block) => block.seatsPerRow))
  const down = Math.max(
    1,
    blocks.reduce((total, block) => total + block.rowCount, 0),
  )
  const bands = BAND * (blocks.length + 2)
  const zoom = Math.min(width / across, Math.max(1, (maxHeight - bands) / down), LARGEST_SEAT)
  return {
    zoom,
    x: (width - across * zoom) / 2,
    y: BAND,
    gap: BAND / zoom,
    height: down * zoom + bands,
  }
}

type Box = ReturnType<typeof layoutBlocks>['blocks'][number]
type Size = { width: number; height: number }

// One Block's Seats: three paths (available outlines, taken fills, taken crosses), so 15,000 Seats are a few draw
// calls. A state is told by shape and fill, never by colour alone (WCAG 1.4.1). Rows outside the canvas are skipped.
function drawSeats(
  context: CanvasRenderingContext2D,
  box: Box,
  states: SeatStates | undefined,
  camera: Camera,
  view: Size,
  colours: Colours,
  now: number,
) {
  const { zoom } = camera
  const size = zoom * 0.8
  const available = new Path2D()
  const taken = new Path2D()
  const crosses = new Path2D()
  const numbers: [string, number, number][] = []
  for (let row = 0; row < box.height; row++) {
    const top = camera.y + (box.y + row) * zoom + zoom * 0.1
    if (top + size < 0 || top > view.height) continue
    for (let place = 0; place < box.width; place++) {
      const left = camera.x + (box.x + place) * zoom + zoom * 0.1
      if (left + size < 0 || left > view.width) continue
      if (!states || isFree(states, box.firstIndex + row * box.width + place, now)) {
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
  context.fillStyle = colours.name
  context.font = `${Math.round(zoom * 0.4)}px ${colours.font}`
  for (const [text, x, y] of numbers) context.fillText(text, x, y)
}

// Zoomed far out, a Block is one rectangle, shaded by its share of free Seats.
function drawShade(
  context: CanvasRenderingContext2D,
  box: Box,
  states: SeatStates | undefined,
  camera: Camera,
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

// The whole map. Before the seat map read answers, the Blocks are drawn as outlines only (frontend design 4). Block
// names are drawn with the canvas's text call, so a name that looks like markup stays text (coverage 06, item 12).
export function drawSeatMap(
  context: CanvasRenderingContext2D,
  scene: Scene,
  camera: Camera,
  view: Size & { stage: string },
  colours: Colours,
  now: number,
) {
  context.clearRect(0, 0, view.width, view.height)
  const layout = layoutBlocks(scene.blocks, camera.gap)
  const middle = camera.x + (layout.width * camera.zoom) / 2
  context.textAlign = 'center'
  context.textBaseline = 'middle'
  context.font = `12px ${colours.font}`
  context.fillStyle = colours.stage
  context.fillText(view.stage, middle, camera.y - BAND / 2)
  layout.blocks.forEach((box, position) => {
    const block = scene.blocks[position]
    if (!block) return
    context.font = `12px ${colours.font}`
    context.fillStyle = colours.name
    context.fillText(
      `${block.name} · ${formatRupees(block.price)}`,
      middle,
      camera.y + box.y * camera.zoom - BAND / 2,
      view.width,
    )
    if (scene.states && camera.zoom >= DETAIL_FROM) {
      drawSeats(context, box, scene.states, camera, view, colours, now)
    } else {
      drawShade(context, box, scene.states, camera, colours, now)
    }
  })
}
