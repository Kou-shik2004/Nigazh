import { strings } from '@/strings'

// The same three boxes as on the canvas (frontend design 5, DESIGN.md Seat states): available outlined, sold a pale
// fill, selected a solid fill. Outline against fill and light against dark, never hue alone (WCAG 1.4.1).
const swatches = [
  {
    name: strings.seatMap.available,
    shape: (
      <rect x="1" y="1" width="14" height="14" className="fill-seat-map stroke-seat-available" />
    ),
  },
  {
    name: strings.seatMap.sold,
    shape: <rect width="16" height="16" className="fill-seat-taken" />,
  },
  {
    name: strings.seatMap.selected,
    shape: <rect width="16" height="16" className="fill-seat-selected" />,
  },
]

export function Legend() {
  return (
    <ul aria-label={strings.seatMap.legend} className="flex flex-wrap gap-lg type-label-sm">
      {swatches.map(({ name, shape }) => (
        <li key={name} className="flex items-center gap-xs">
          <svg aria-hidden="true" viewBox="0 0 16 16" className="size-4">
            {shape}
          </svg>
          {name}
        </li>
      ))}
    </ul>
  )
}
