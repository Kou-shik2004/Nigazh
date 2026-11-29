import { strings } from '@/strings'

// The same shapes as on the canvas (frontend design 5): available outlined, taken dimmed with a cross, selected filled
// with a check mark. Never colour alone (WCAG 1.4.1).
const swatches = [
  {
    name: strings.seatMap.available,
    shape: (
      <rect x="1" y="1" width="14" height="14" className="fill-seat-map stroke-seat-available" />
    ),
  },
  {
    name: strings.seatMap.taken,
    shape: (
      <>
        <rect width="16" height="16" className="fill-seat-taken" />
        <path d="M4 4l8 8M12 4l-8 8" className="stroke-seat-taken-mark" />
      </>
    ),
  },
  {
    name: strings.seatMap.selected,
    shape: (
      <>
        <rect width="16" height="16" className="fill-seat-selected" />
        <path d="M4 8l3 3 5-6" className="fill-none stroke-seat-selected-mark" />
      </>
    ),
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
