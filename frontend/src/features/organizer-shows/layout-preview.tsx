import { formatRupees } from '@/lib/format'
import { layoutBlocks, type LayoutBlock } from '@/lib/seat-layout'
import { strings } from '@/strings'

type PreviewBlock = LayoutBlock & { name: string; price: string }

const whole = (value: number, most: number) =>
  Number.isInteger(value) && value > 0 ? Math.min(value, most) : 0

// The Blocks as the seat map will place them (frontend design 4 and 5): one rectangle each, under the stage. A field that
// is empty or out of range while it is typed draws nothing, or at most a Block's largest size.
export function LayoutPreview({ blocks }: { blocks: PreviewBlock[] }) {
  const drawn = blocks.map((block) => ({
    ...block,
    rowCount: whole(block.rowCount, 26),
    seatsPerRow: whole(block.seatsPerRow, 200),
  }))
  const widest = Math.max(20, ...drawn.map((block) => block.seatsPerRow))
  // The text's size follows the drawing's width, so a name reads the same for a wide Show and a narrow one.
  const letter = widest / 24
  const layout = layoutBlocks(drawn, letter * 2)
  const middle = widest / 2
  const shift = (widest - layout.width) / 2
  return (
    <svg
      // oxlint-disable-next-line jsx-a11y/prefer-tag-over-role -- an inline drawing has no `img` tag; the role names it as one picture
      role="img"
      aria-label={strings.showForm.preview}
      viewBox={`0 0 ${widest} ${layout.height + letter * 2}`}
      className="w-full max-w-96 rounded-md border border-border"
    >
      <text
        x={middle}
        y={letter * 1.4}
        textAnchor="middle"
        fontSize={letter}
        className="fill-muted-foreground"
      >
        {strings.showForm.stage}
      </text>
      <g transform={`translate(${shift} ${letter * 2})`}>
        {layout.blocks.map((box, position) => {
          const block = drawn[position]
          const price = /^\d+(\.\d{1,2})?$/.test(block?.price ?? '')
            ? formatRupees(block?.price ?? '')
            : ''
          return (
            // The position is the Block's identity here: nothing in a drawing keeps state.
            <g key={position}>
              <text
                x={middle - shift}
                y={box.y - letter / 2}
                textAnchor="middle"
                fontSize={letter}
                className="fill-foreground"
              >
                {[block?.name, price].filter(Boolean).join(' · ')}
              </text>
              <rect
                x={box.x}
                y={box.y}
                width={box.width}
                height={box.height}
                rx={letter / 3}
                strokeWidth="1.5"
                vectorEffect="non-scaling-stroke"
                className="fill-surface-raised stroke-primary"
              />
            </g>
          )
        })}
      </g>
    </svg>
  )
}
