# The seat map is drawn on one canvas, with a focus button as its keyboard and screen-reader path

Status: accepted on 19 Nov 2026.

## Context

A Show has up to 15,000 Seats on one page, and the live stream updates them every half second. One DOM element per
Seat costs memory and layout time on phones at that size. The map must also work with a keyboard and a screen reader.

## Decision

The seat map is drawn with Canvas 2D on one `<canvas>`, outside React's render, at most once per animation frame. A
click finds its Seat by arithmetic on the Blocks' rectangles.

A canvas is invisible to keyboards and screen readers, so one real `<button>` sits over the focused Seat. It is the
map's only tab stop, the arrow keys move it, and its accessible name is the Seat's name, price and state. The
best-available form and the selection panel are ordinary form controls. The code is in
[`frontend/src/features/seat-map/`](../../frontend/src/features/seat-map/).

## Options considered

- SVG, or one DOM element per Seat, as Hi.Events does: accessibility and events come for free, but 15,000 nodes are
  slow on phones. Vendor guidance puts SVG's comfortable range near 1,000 items.
- WebGL (PixiJS): fastest for very large venues, but it brings shaders, GPU buffers and context loss for a size Canvas
  2D already handles.
- A seat-map library or commercial SDK (seats.io, seatmap.pro): it bundles rendering with its own booking backend,
  which this app already has, and adds a vendor and a cost.
- A list view per Block as the accessible path, as Hi.Events does: thousands of buttons per Show. Not built.

## Consequences

Drawing, hit testing and the camera are our own code to maintain. The browser tests run axe on every page for WCAG
2.2 level AA ([`frontend/e2e/pages.spec.ts`](../../frontend/e2e/pages.spec.ts)), but axe cannot judge how the focus
button feels with a screen reader, and no manual screen-reader pass has been done. If one finds the button hard to
use, the list view per Block is the fallback.
