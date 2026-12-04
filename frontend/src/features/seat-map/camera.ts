import type { Block } from '@/client/types.gen'
import { layoutBlocks } from '@/lib/seat-layout'

import type { Layout, SeatPlace } from './hit-test'

// The seat map's camera (frontend design 5, "Touch, mouse and zoom"): pure maths, no canvas.

// The band above the Stage mark and above each Block, which holds its text. CSS pixels when the whole map fits.
const BAND = 24
// The largest a Seat is drawn when the whole map fits, so a small Show is not a few huge squares.
const LARGEST_FIT = 32
// The closest zoom: past the 30 px pitch where a drawn Seat reaches 24 px, with room for two more zoom steps.
const CLOSEST = 48
// The gutter for the row letters, on each side of the map so the Blocks stay centred under the Stage: one pitch, as a
// letter is the size of a Seat's number (frontend design 5, row letters).
export const GUTTER = 1
// A drawn Seat is this share of its pitch.
export const SEAT_SHARE = 0.8
// A drawn Seat under 24 px is too small to tap (WCAG 2.5.8), so the pitch a tap selects at.
export const TAP_PITCH = 24 / SEAT_SHARE

// What is kept (in the URL too): the zoom as a multiple of the fitting zoom and the centre as a share of the map's
// width and height, so one view means the same on every screen size.
export type SavedView = { z: number; x: number; y: number }
export const FITTED: SavedView = { z: 1, x: 0.5, y: 0.5 }

// `zoom` is CSS pixels per Seat pitch; `cx` and `cy` the point of the layout at the middle of the canvas.
export type Camera = { zoom: number; cx: number; cy: number }

export type Frame = {
  width: number
  height: number
  fitZoom: number
  // The band above and below the map, in layout units.
  margin: number
  layout: Layout
}

export type Point = { x: number; y: number }

// The whole map in `width` by at most `maxHeight`: the fitting zoom, how tall the canvas has to be, and the layout.
export function frameFor(blocks: Block[], width: number, maxHeight: number): Frame {
  const across = Math.max(1, ...blocks.map((block) => block.seatsPerRow)) + GUTTER * 2
  const down = Math.max(
    1,
    blocks.reduce((total, block) => total + block.rowCount, 0),
  )
  const bands = BAND * (blocks.length + 2)
  const fitZoom = Math.min(width / across, Math.max(1, (maxHeight - bands) / down), LARGEST_FIT)
  const margin = BAND / fitZoom
  const stacked = layoutBlocks(blocks, margin)
  return {
    width,
    height: Math.ceil(down * fitZoom + bands),
    fitZoom,
    margin,
    layout: {
      ...stacked,
      width: stacked.width + GUTTER * 2,
      blocks: stacked.blocks.map((box) => ({ ...box, x: box.x + GUTTER })),
    },
  }
}

// One axis of the centre: never past the map's edge, and in the middle when all of it is in view.
function within(centre: number, low: number, high: number, half: number): number {
  if (high - low <= half * 2) return (low + high) / 2
  return Math.min(Math.max(centre, low + half), high - half)
}

function clamp(camera: Camera, frame: Frame): Camera {
  const zoom = Math.min(Math.max(camera.zoom, frame.fitZoom), Math.max(CLOSEST, frame.fitZoom))
  const { width, height } = frame.layout
  return {
    zoom,
    cx: within(camera.cx, 0, width, frame.width / zoom / 2),
    cy: within(camera.cy, -frame.margin, height + frame.margin, frame.height / zoom / 2),
  }
}

export function toCamera(view: SavedView, frame: Frame): Camera {
  return clamp(
    {
      zoom: view.z * frame.fitZoom,
      cx: view.x * frame.layout.width,
      cy: view.y * frame.layout.height,
    },
    frame,
  )
}

export function toView(camera: Camera, frame: Frame): SavedView {
  return {
    z: camera.zoom / frame.fitZoom,
    x: camera.cx / (frame.layout.width || 1),
    y: camera.cy / (frame.layout.height || 1),
  }
}

// Where the layout's point 0,0 is on the canvas.
export function originOf(camera: Camera, frame: Frame): Point {
  return {
    x: frame.width / 2 - camera.cx * camera.zoom,
    y: frame.height / 2 - camera.cy * camera.zoom,
  }
}

export function toLayout(camera: Camera, frame: Frame, point: Point): Point {
  const origin = originOf(camera, frame)
  return { x: (point.x - origin.x) / camera.zoom, y: (point.y - origin.y) / camera.zoom }
}

// Moves the picture by `dx`, `dy` CSS pixels, as a drag does.
export function panBy(camera: Camera, frame: Frame, dx: number, dy: number): Camera {
  return clamp(
    { ...camera, cx: camera.cx - dx / camera.zoom, cy: camera.cy - dy / camera.zoom },
    frame,
  )
}

// Zooms so that what is under the canvas point `at` stays under it.
export function zoomAt(camera: Camera, frame: Frame, factor: number, at: Point): Camera {
  const fixed = toLayout(camera, frame, at)
  const zoom = clamp({ ...camera, zoom: camera.zoom * factor }, frame).zoom
  return clamp(
    {
      zoom,
      cx: fixed.x - (at.x - frame.width / 2) / zoom,
      cy: fixed.y - (at.y - frame.height / 2) / zoom,
    },
    frame,
  )
}

// The zoom a tap on tiny Seats goes to: the Seat's Block as wide as the canvas allows, at a pitch a tap can select at.
// A Block too large for the canvas is centred on the tapped Seat instead of on its own middle.
export function blockCamera(frame: Frame, place: SeatPlace): Camera {
  const box = frame.layout.blocks[place.block]
  if (!box) return toCamera(FITTED, frame)
  const zoom = Math.max(TAP_PITCH, Math.min(frame.width / box.width, CLOSEST))
  return clamp(
    {
      zoom,
      cx: box.width * zoom <= frame.width ? box.x + box.width / 2 : place.x,
      cy: box.height * zoom <= frame.height ? box.y + box.height / 2 : place.y,
    },
    frame,
  )
}

// Pans just enough for the focused Seat and one pitch around it to be in view, and on the left clear of the row letters
// pinned there (as a data grid keeps a cell clear of its frozen column).
export function reveal(camera: Camera, frame: Frame, place: SeatPlace): Camera {
  const keep = (centre: number, at: number, half: number, before = 1) =>
    half <= before ? at : Math.min(Math.max(centre, at + before - half), at - 1 + half)
  return clamp(
    {
      zoom: camera.zoom,
      cx: keep(camera.cx, place.x, frame.width / camera.zoom / 2, 1 + GUTTER),
      cy: keep(camera.cy, place.y, frame.height / camera.zoom / 2),
    },
    frame,
  )
}
