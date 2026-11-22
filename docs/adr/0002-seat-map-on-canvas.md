# The seat map is drawn on one canvas, with a focus button as its keyboard and screen-reader path

A Show has up to 15,000 Seats on one page, updated every half second from the live stream. The seat map is drawn with
Canvas 2D on one `<canvas>`, outside React's render, at most once per animation frame; Seats are hit by maths on the
Blocks' rectangles. Because a canvas is invisible to keyboards and screen readers, one real `<button>` sits over the
focused Seat, moved by arrow keys, with the Seat's name, price and state as its accessible name; the best-available
form and the selection panel are ordinary form controls. Details: `docs/design/frontend/05-seat-map.md`.

## Considered Options

- SVG or one DOM element per Seat (Hi.Events' way): accessibility and events for free, but 15,000 nodes cost memory and
  layout time on phones; vendor guidance puts SVG's comfortable range near 1,000 items.
- WebGL (PixiJS): fastest for very large venues, but shaders, GPU buffers and context loss for a size Canvas 2D already
  handles.
- A seat-map library or commercial SDK (seats.io, seatmap.pro): bundles rendering with its own booking backend, which
  this app already has; a vendor and a cost.
- A list view per Block as the accessible path (Hi.Events): thousands of buttons per Show; kept as the fallback if the
  manual screen-reader test finds the focus button hard to use.
