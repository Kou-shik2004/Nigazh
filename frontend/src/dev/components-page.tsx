import { CopyIcon } from '@phosphor-icons/react/dist/csr/Copy'
import { TicketIcon } from '@phosphor-icons/react/dist/csr/Ticket'
import { WarningCircleIcon } from '@phosphor-icons/react/dist/csr/WarningCircle'
import { useId, useState } from 'react'
import { toast } from 'sonner'

import { ConfirmDialog } from '@/components/confirm-dialog'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { DateTab } from '@/components/ui/date-tab'
import {
  Empty,
  EmptyContent,
  EmptyDescription,
  EmptyHeader,
  EmptyMedia,
  EmptyTitle,
} from '@/components/ui/empty'
import { Skeleton } from '@/components/ui/skeleton'
import { Spinner } from '@/components/ui/spinner'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip'
import { FITTED } from '@/features/seat-map/camera'
import { Legend } from '@/features/seat-map/legend'
import { SeatCanvas } from '@/features/seat-map/seat-canvas'
import { toSeatStates } from '@/features/seat-map/seat-state'
import { createSelectionStore } from '@/features/seat-map/selection'

// The component index page (frontend design 9, Component index page): every component in every state, built from
// the same files the screens use. It is for the developer, in English, and exists in development builds only
// (router.tsx), so its text lives here and not in strings.ts: strings.ts would carry it into the production build.
// Hover, focus and pressed are pinned with `data-preview` (app.css), so a screenshot of the page shows them; the
// pinned buttons are pictures and are not tab stops.
const variants = ['primary', 'secondary', 'destructive', 'danger', 'ghost', 'link'] as const

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="flex flex-col gap-lg">
      <h2 className="type-headline-md">{title}</h2>
      {children}
    </section>
  )
}

// A picture of one state with its name under it. The figure is named by its caption explicitly (`aria-labelledby`):
// browsers take a figure's name from its figcaption, but not every tool does.
function State({ name, children }: { name: string; children: React.ReactNode }) {
  const captionId = useId()
  return (
    <figure aria-labelledby={captionId} className="flex flex-col items-start gap-xs">
      {children}
      <figcaption id={captionId} className="type-label-sm text-muted-foreground">
        {name}
      </figcaption>
    </figure>
  )
}

function ButtonsSection() {
  return (
    <Section title="Buttons">
      {variants.map((variant) => (
        <fieldset
          key={variant}
          aria-label={`variant="${variant}"`}
          className="flex flex-col gap-sm"
        >
          <legend className="type-label-sm text-muted-foreground">{`variant="${variant}"`}</legend>
          <div className="flex flex-wrap gap-lg">
            <State name="Idle">
              <Button variant={variant}>Continue</Button>
            </State>
            <State name="Hover">
              <Button variant={variant} data-preview="hover" tabIndex={-1}>
                Continue
              </Button>
            </State>
            <State name="Focus">
              <Button variant={variant} data-preview="focus" tabIndex={-1}>
                Continue
              </Button>
            </State>
            <State name="Pressed">
              <Button variant={variant} data-preview="active" tabIndex={-1}>
                Continue
              </Button>
            </State>
            <State name="Disabled">
              <Button variant={variant} disabled>
                Unavailable
              </Button>
            </State>
            <State name="Loading">
              <Button variant={variant} disabled focusableWhenDisabled aria-busy="true">
                <Spinner />
                Saving
              </Button>
            </State>
          </div>
        </fieldset>
      ))}
    </Section>
  )
}

function DisabledReasonSection() {
  return (
    <Section title="Disabled with a reason">
      <div className="flex flex-col items-start gap-sm">
        <Button disabled focusableWhenDisabled aria-describedby="reason">
          Continue
        </Button>
        <p id="reason" className="type-body-sm text-muted-foreground">
          Choose a Seat first.
        </p>
      </div>
    </Section>
  )
}

function IconButtonSection() {
  return (
    <Section title="Icon button">
      <Tooltip>
        <TooltipTrigger
          render={
            <Button variant="secondary" size="icon" aria-label="Copy request ID">
              <CopyIcon />
            </Button>
          }
        />
        <TooltipContent>Copy request ID</TooltipContent>
      </Tooltip>
    </Section>
  )
}

function CardsSection() {
  return (
    <Section title="Cards">
      <Card>
        <CardHeader>
          <CardTitle>Card</CardTitle>
          <CardDescription>On the page surface</CardDescription>
        </CardHeader>
        <CardContent>
          <Card variant="raised">
            <CardHeader>
              <CardTitle level={4}>Raised card</CardTitle>
              <CardDescription>On a card, so one step above it</CardDescription>
            </CardHeader>
            <CardContent>
              A heading level is set with `level`, here an h4 inside the h3.
            </CardContent>
          </Card>
        </CardContent>
      </Card>
    </Section>
  )
}

function DateTabSection() {
  return (
    <Section title="Date tab">
      <div className="relative aspect-3/4 w-40 rounded-lg bg-surface-raised">
        <DateTab dateTime="2026-12-12" className="absolute top-0 left-0">
          12 Dec
        </DateTab>
      </div>
    </Section>
  )
}

function EmptySection() {
  return (
    <Section title="Empty">
      <div className="grid gap-lg lg:grid-cols-2">
        <Empty>
          <EmptyHeader>
            <EmptyMedia>
              <TicketIcon />
            </EmptyMedia>
            <EmptyTitle level={3}>Nothing here yet</EmptyTitle>
            <EmptyDescription>Shows you book will appear in this list.</EmptyDescription>
          </EmptyHeader>
          <EmptyContent>
            <Button>Browse Shows</Button>
          </EmptyContent>
        </Empty>
        <Empty>
          <EmptyHeader>
            <EmptyMedia variant="error">
              <WarningCircleIcon />
            </EmptyMedia>
            <EmptyTitle level={3}>Something went wrong</EmptyTitle>
            <EmptyDescription>Try again in a moment.</EmptyDescription>
          </EmptyHeader>
          <EmptyContent>
            <Button variant="secondary">Try again</Button>
          </EmptyContent>
        </Empty>
      </div>
    </Section>
  )
}

function LoadingSection() {
  return (
    <Section title="Loading">
      <fieldset aria-label="Loading states" className="flex flex-col gap-lg">
        <output aria-label="Loading" className="block">
          <Spinner className="size-6" />
        </output>
        <section aria-label="Loading content" aria-busy="true" className="flex flex-col gap-sm">
          <Skeleton className="h-6 w-1/2" />
          <Skeleton className="h-4 w-full" />
          <Skeleton className="h-4 w-3/4" />
        </section>
      </fieldset>
    </Section>
  )
}

function ToastSection() {
  return (
    <Section title="Toast">
      <div className="flex flex-wrap gap-md">
        <Button variant="secondary" onClick={() => toast.success('Saved')}>
          Show success toast
        </Button>
        <Button variant="secondary" onClick={() => toast.error('Could not save')}>
          Show error toast
        </Button>
      </div>
    </Section>
  )
}

// One line per type style of DESIGN.md: the class, the size, and a sample. The large styles show a short word, so a
// row does not run past a phone's width.
const typeStyles = [
  ['type-display', '120 px', 'Aa', 'type-display'],
  ['type-display-sm', '76 px', 'Aa', 'type-display-sm'],
  ['type-headline-lg', '54 px', 'Poster', 'type-headline-lg'],
  ['type-headline-md', '36 px', 'Coldplay Live', 'type-headline-md'],
  ['type-headline-sm', '26 px', 'Your Seats', 'type-headline-sm'],
  ['type-body-md', '16 px', 'Doors open at 6 pm.', 'type-body-md'],
  ['type-body-sm', '14 px', 'Choose your Seats and pay securely.', 'type-body-sm'],
  ['type-label-lg', '14 px', 'A link in a line of text', 'type-label-lg'],
  ['type-label-md', '13 px', '₹2,200.00', 'type-label-md'],
  ['type-label-sm', '11 px', '12 Dec 2026 · Mumbai · 2,499', 'type-label-sm'],
] as const

function TypeSection() {
  return (
    <Section title="Type">
      <dl className="flex flex-col gap-md">
        {typeStyles.map(([name, size, sample, className]) => (
          <div key={name} className="flex flex-col gap-xs">
            <dt className="type-label-sm text-muted-foreground">{`${name} · ${size}`}</dt>
            <dd className={className}>{sample}</dd>
          </div>
        ))}
      </dl>
    </Section>
  )
}

// The colour tokens of DESIGN.md, each as a swatch with its name. Class names are written out in full so Tailwind
// finds them.
const colours = [
  ['background', 'bg-background'],
  ['surface', 'bg-surface'],
  ['surface-raised', 'bg-surface-raised'],
  ['foreground', 'bg-foreground'],
  ['muted-foreground', 'bg-muted-foreground'],
  ['border', 'bg-border'],
  ['border-input', 'bg-border-input'],
  ['primary', 'bg-primary'],
  ['primary-foreground', 'bg-primary-foreground'],
  ['destructive', 'bg-destructive'],
  ['destructive-foreground', 'bg-destructive-foreground'],
  ['ring', 'bg-ring'],
  ['seat-map', 'bg-seat-map'],
  ['seat-available', 'bg-seat-available'],
  ['seat-selected', 'bg-seat-selected'],
  ['seat-selected-number', 'bg-seat-selected-number'],
  ['seat-taken', 'bg-seat-taken'],
  ['seat-taken-number', 'bg-seat-taken-number'],
] as const

function ColourSection() {
  return (
    <Section title="Colour">
      <ul className="grid grid-cols-2 gap-md lg:grid-cols-3">
        {colours.map(([name, swatch]) => (
          <li key={name} className="flex items-center gap-md">
            <span className={`size-11 shrink-0 rounded-sm border border-border ${swatch}`} />
            <span className="type-label-sm">{name}</span>
          </li>
        ))}
      </ul>
    </Section>
  )
}

// The dialog idle and refused. Pressing the confirm button shows the pending state for two seconds.
function ConfirmDialogExample({ name, error }: { name: string; error?: string }) {
  const [open, setOpen] = useState(false)
  const [pending, setPending] = useState(false)
  return (
    <ConfirmDialog
      trigger={name}
      title="Cancel this Show?"
      consequence="Booking stops, every ticket holder gets a full refund, and this cannot be undone."
      confirm="Yes, cancel the Show"
      keep="Keep the Show"
      open={open}
      pending={pending}
      error={error ?? null}
      onOpenChange={setOpen}
      onConfirm={() => {
        setPending(true)
        setTimeout(() => {
          setPending(false)
          setOpen(false)
        }, 2000)
      }}
    />
  )
}

function ConfirmDialogSection() {
  return (
    <Section title="Confirm dialog">
      <div className="flex flex-wrap gap-md">
        <ConfirmDialogExample name="Open dialog" />
        <ConfirmDialogExample name="Open refused dialog" error="This Show is already cancelled." />
      </div>
    </Section>
  )
}

function NotBuiltSection() {
  return (
    <Section title="Not built yet">
      <p className="type-body-sm text-muted-foreground">
        Input, field and the field error text come with the first form. The copy button with its
        copied and could-not-copy states is built in 04-08.
      </p>
    </Section>
  )
}

// A 15,000-Seat Show with about a third of its Seats taken, the same on every load (a fixed seed).
const seededBlocks = [1, 2, 3, 4, 5].map((position) => ({
  id: String(position),
  name: `Block ${position}`,
  rowCount: 25,
  seatsPerRow: 120,
  price: `${3000 - position * 500}.00`,
}))

function seededStates() {
  let seed = 42
  const roll = () => (seed = (seed * 48_271) % 2_147_483_647) % 100
  const inAnHour = new Date(Date.now() + 3_600_000).toISOString()
  const bookedSeats: number[] = []
  const reservedSeats: { index: number; endsAt: string }[] = []
  for (let index = 0; index < 15_000; index++) {
    const value = roll()
    if (value < 25) bookedSeats.push(index)
    else if (value < 33) reservedSeats.push({ index, endsAt: inAnHour })
  }
  return toSeatStates({ version: 1, bookedSeats, reservedSeats }, 15_000)
}

// A tap selects a free Seat, so the map shows all three states (available, sold, selected).
function SeatMapSection() {
  const [states] = useState(seededStates)
  const [selection] = useState(() => createSelectionStore('components-page', 10, 15_000))
  return (
    <Section title="Seat map">
      <SeatCanvas
        label="Seat map of a seeded Show"
        blocks={seededBlocks}
        states={states}
        initialView={FITTED}
        onViewChange={() => undefined}
        selection={selection}
        onSeatTap={({ index }) => selection.getState().toggle(index)}
      />
      <Legend />
    </Section>
  )
}

export function ComponentsPage() {
  return (
    <div className="flex flex-col gap-2xl">
      <h1 className="type-headline-lg">Components</h1>
      <ButtonsSection />
      <DisabledReasonSection />
      <IconButtonSection />
      <CardsSection />
      <DateTabSection />
      <EmptySection />
      <LoadingSection />
      <ToastSection />
      <SeatMapSection />
      <ConfirmDialogSection />
      <TypeSection />
      <ColourSection />
      <NotBuiltSection />
    </div>
  )
}
