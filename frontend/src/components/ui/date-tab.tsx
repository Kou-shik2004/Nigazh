import { cn } from 'cn'

// DESIGN.md, date-tab: the date on the corner of a Poster, a chip in the one accent. It is a <time>:
// the caller passes the `dateTime` attribute and the text, already formatted in the viewer's time zone.
function DateTab({ className, ...props }: React.ComponentProps<'time'>) {
  return (
    <time
      data-slot="date-tab"
      className={cn(
        'inline-block rounded-sm bg-primary px-md py-xs type-headline-sm text-primary-foreground',
        className,
      )}
      {...props}
    />
  )
}

export { DateTab }
