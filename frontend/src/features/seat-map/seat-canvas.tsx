import { CornersOutIcon } from '@phosphor-icons/react/dist/csr/CornersOut'
import { MinusIcon } from '@phosphor-icons/react/dist/csr/Minus'
import { PlusIcon } from '@phosphor-icons/react/dist/csr/Plus'
import { type ReactNode, type RefObject, useEffect, useEffectEvent, useRef, useState } from 'react'

import { Button } from '@/components/ui/button'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip'
import { formatRupees } from '@/lib/format'
import { rowLabel } from '@/lib/seat-layout'
import { useServerNow } from '@/lib/use-countdown'
import { strings } from '@/strings'

import type { SavedView } from './camera'
import { createSeatMapController, type Hover, type SeatMapController } from './controller'
import type { Scene } from './draw'
import { FocusSeat } from './focus-seat'
import type { SeatPlace } from './hit-test'
import { isFree } from './seat-state'
import type { SelectionStore } from './selection'

type CanvasProps = Scene & {
  label: string
  initialView: SavedView
  onViewChange: (view: SavedView) => void
  selection?: SelectionStore | undefined
  // A tap on a Seat drawn large enough to select.
  onSeatTap?: (place: SeatPlace) => void
}

// Connects the one canvas to its controller. React passes state in; the drawing and the gestures are outside it.
function useController(props: CanvasProps) {
  const { blocks, states, initialView, onViewChange, selection, onSeatTap } = props
  const canvasRef = useRef<HTMLCanvasElement>(null)
  const labelRef = useRef<HTMLDivElement>(null)
  const buttonRef = useRef<HTMLButtonElement>(null)
  const [focus, setFocus] = useState({ index: 0, ring: false })
  const controllerRef = useRef<SeatMapController | null>(null)
  const [hover, setHover] = useState<Hover | null>(null)
  // A draw runs outside React, where an error boundary cannot see it: it is kept here and thrown while rendering.
  const [crash, setCrash] = useState<{ error: unknown } | null>(null)

  const tapped = useEffectEvent((place: SeatPlace) => onSeatTap?.(place))
  const settled = useEffectEvent((view: SavedView) => onViewChange(view))

  const start = useEffectEvent((canvas: HTMLCanvasElement, label: HTMLDivElement) =>
    createSeatMapController(
      { canvas, label, button: () => buttonRef.current },
      selection,
      { blocks, states },
      initialView,
      {
        onTap: (place) => tapped(place),
        onHover: setHover,
        onViewSettled: (view) => settled(view),
        onCrash: (error) => setCrash({ error }),
      },
    ),
  )

  useEffect(() => {
    if (!canvasRef.current || !labelRef.current) return undefined
    const controller = start(canvasRef.current, labelRef.current)
    controllerRef.current = controller
    return () => {
      controller.destroy()
      controllerRef.current = null
    }
  }, [])

  useEffect(() => {
    controllerRef.current?.setScene({ blocks, states })
  }, [blocks, states])

  useEffect(() => {
    controllerRef.current?.setFocus(focus.index, focus.ring)
  }, [focus])

  if (crash) throw crash.error
  return { canvasRef, labelRef, buttonRef, controllerRef, hover, focus, setFocus }
}

function ZoomButton(props: { name: string; onClick: () => void; children: ReactNode }) {
  return (
    <Tooltip>
      <TooltipTrigger
        render={
          <Button variant="secondary" size="icon" aria-label={props.name} onClick={props.onClick} />
        }
      >
        {props.children}
      </TooltipTrigger>
      <TooltipContent>{props.name}</TooltipContent>
    </Tooltip>
  )
}

function ZoomButtons({ controller }: { controller: RefObject<SeatMapController | null> }) {
  return (
    <div className="flex gap-sm">
      <ZoomButton name={strings.seatMap.zoomIn} onClick={() => controller.current?.zoomIn()}>
        <PlusIcon aria-hidden />
      </ZoomButton>
      <ZoomButton name={strings.seatMap.zoomOut} onClick={() => controller.current?.zoomOut()}>
        <MinusIcon aria-hidden />
      </ZoomButton>
      <ZoomButton name={strings.seatMap.fit} onClick={() => controller.current?.fit()}>
        <CornersOutIcon aria-hidden />
      </ZoomButton>
    </div>
  )
}

// What the pointer is on: the Seat's place and price, or "Taken" (frontend design 5).
function HoverText({ hover, blocks, states }: Scene & { hover: Hover }) {
  const now = useServerNow()
  const { place } = hover
  const block = blocks[place.block]
  if (!block) return null
  if (states && !isFree(states, place.index, now)) return strings.seatMap.taken
  return strings.seatMap.seat(
    block.name,
    rowLabel(place.row),
    place.seat + 1,
    formatRupees(block.price),
  )
}

// The one canvas (frontend design 5, ADR 0002), with its zoom buttons and hover label.
export function SeatCanvas(props: CanvasProps) {
  const { canvasRef, labelRef, buttonRef, controllerRef, hover, focus, setFocus } =
    useController(props)
  return (
    <div className="flex flex-col gap-sm">
      <ZoomButtons controller={controllerRef} />
      {/* Clipped, not hidden: scrolling to the focus button must move the page, never the map inside its box. */}
      <div className="relative overflow-clip">
        <canvas
          ref={canvasRef}
          // oxlint-disable-next-line jsx-a11y/prefer-tag-over-role -- a drawing: the role names it as one picture; its keyboard path is the focus button
          role="img"
          aria-label={props.label}
          className="block w-full touch-none rounded-md bg-seat-map"
        />
        <FocusSeat
          ref={buttonRef}
          blocks={props.blocks}
          states={props.states}
          selection={props.selection}
          index={focus.index}
          onMove={(index) => setFocus({ index, ring: true })}
          onPick={(place) => props.onSeatTap?.(place)}
          onZoom={(direction) =>
            direction === 'in' ? controllerRef.current?.zoomIn() : controllerRef.current?.zoomOut()
          }
          onFocusChange={(ring) => setFocus((now) => ({ ...now, ring }))}
        />
        <div
          ref={labelRef}
          aria-hidden="true"
          hidden={!hover}
          className="pointer-events-none absolute top-0 left-0 rounded-sm border border-border bg-surface-raised px-md py-xs type-body-sm whitespace-nowrap"
        >
          {hover && <HoverText hover={hover} blocks={props.blocks} states={props.states} />}
        </div>
      </div>
    </div>
  )
}
