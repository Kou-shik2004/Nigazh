// Rows of seat squares in front of a stage, the seat map's own shapes (DESIGN.md, Overview): the lit ones come on
// once, row by row (app.css). A picture only.
const ROWS = 7
const PITCH = 16

const rows = Array.from({ length: ROWS }, (_, row) => {
  const seats = 18 + row * 2
  const left = 240 - (seats * PITCH) / 2
  return Array.from({ length: seats }, (_, seat) => {
    const fromMiddle = (seat - (seats - 1) / 2) / seats
    return {
      x: left + seat * PITCH,
      // The rows curve towards the stage.
      y: 30 + row * 20 - fromMiddle * fromMiddle * 56 + 14,
      // A scatter that looks sold at random and is the same every time.
      lit: (seat * 7 + row * 5 + (seat % 3)) % 5 < 2,
    }
  })
})

export function SeatRows() {
  return (
    <svg viewBox="0 0 480 190" aria-hidden="true" className="w-full max-w-prose">
      <rect x="150" y="4" width="180" height="6" rx="3" className="fill-primary" />
      {rows.map((row, index) => (
        <g key={index} className="seat-row">
          {row.map((seat) => (
            <rect
              key={seat.x}
              x={seat.x}
              y={seat.y}
              width="11"
              height="11"
              rx="3"
              className={seat.lit ? 'seat-lit fill-primary' : 'fill-none stroke-border-input'}
            />
          ))}
        </g>
      ))}
    </svg>
  )
}
