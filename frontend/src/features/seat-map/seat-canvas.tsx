import { useEffect, useRef, useState } from 'react'

import { serverClockOffset } from '@/lib/api'
import { strings } from '@/strings'

import { type Camera, type Colours, drawSeatMap, fitCamera, type Scene } from './draw'
import { nextEnd } from './seat-state'

// A canvas cannot use classes, so the colours are read from the tokens once. The legend uses the same tokens as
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
    font: style.fontFamily,
  }
}

// Draws the scene on the canvas, at the size of its box and the screen's pixel density. Returns the camera it used.
function paint(canvas: HTMLCanvasElement, scene: Scene, colours: Colours, now: number): Camera {
  const width = canvas.clientWidth
  const camera = fitCamera(scene.blocks, width, window.innerHeight * 0.8)
  const height = Math.ceil(camera.height)
  const ratio = window.devicePixelRatio
  canvas.style.height = `${height}px`
  canvas.width = Math.round(width * ratio)
  canvas.height = Math.round(height * ratio)
  const context = canvas.getContext('2d')
  if (!context) throw new Error('The canvas has no 2d context')
  context.setTransform(ratio, 0, 0, ratio, 0, 0)
  drawSeatMap(context, scene, camera, { width, height, stage: strings.seatMap.stage }, colours, now)
  return camera
}

// The one canvas (frontend design 5, ADR 0002), drawn outside React's render: the draw reads the latest scene from a
// ref, at most once per animation frame, and only when something changed. Whatever else changes the picture later
// (camera, selection, focus) writes its ref and asks for the same frame.
function useDrawing(scene: Scene) {
  const canvasRef = useRef<HTMLCanvasElement>(null)
  const sceneRef = useRef(scene)
  const redrawRef = useRef<() => void>(() => undefined)
  // A draw runs outside React, where an error boundary cannot see it: it is kept here and thrown while rendering.
  const [crash, setCrash] = useState<{ error: unknown } | null>(null)

  useEffect(() => {
    const canvas = canvasRef.current
    if (!canvas) return undefined
    const colours = coloursOf(canvas)
    let frame: number | null = null
    let timer: ReturnType<typeof setTimeout> | undefined
    const redraw = () => {
      frame ??= requestAnimationFrame(draw)
    }
    function draw() {
      frame = null
      if (!canvas) return
      const now = Date.now() + serverClockOffset()
      try {
        paint(canvas, sceneRef.current, colours, now)
      } catch (error) {
        setCrash({ error })
        return
      }
      // A reserved Seat turns available at its end time, by the server's clock, with no message (frontend design 6).
      clearTimeout(timer)
      const { states } = sceneRef.current
      const next = states ? nextEnd(states, now) : null
      if (next !== null) timer = setTimeout(redraw, next - now)
    }
    redrawRef.current = redraw
    const observer = new ResizeObserver(redraw)
    observer.observe(canvas)
    // The web font may arrive after the first frame; canvas text does not redraw itself.
    void document.fonts.ready.then(redraw)
    return () => {
      observer.disconnect()
      if (frame !== null) cancelAnimationFrame(frame)
      clearTimeout(timer)
      redrawRef.current = () => undefined
    }
  }, [])

  useEffect(() => {
    sceneRef.current = scene
    redrawRef.current()
  }, [scene])

  if (crash) throw crash.error
  return canvasRef
}

export function SeatCanvas({ label, blocks, states }: Scene & { label: string }) {
  const canvasRef = useDrawing({ blocks, states })
  return (
    <canvas
      ref={canvasRef}
      // oxlint-disable-next-line jsx-a11y/prefer-tag-over-role -- a drawing: the role names it as one picture; its keyboard path is 15-05
      role="img"
      aria-label={label}
      className="block w-full touch-none rounded-md bg-seat-map"
    />
  )
}
