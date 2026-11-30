import { useQuery } from '@tanstack/react-query'
import { useEffect, useRef } from 'react'

import { venuesListVenuesOptions } from '@/client/@tanstack/react-query.gen'
import { Button } from '@/components/ui/button'
import { TextField } from '@/components/ui/text-field'
import { useUrlDraft } from '@/lib/use-url-draft'
import { strings } from '@/strings'

import { endsBeforeStart, letterCount, type ShowSearch, tooShort } from './search'

type Change = (changes: Partial<ShowSearch>) => void

// 3.15: the list is asked for once the typing has stopped this long.
const PAUSE_MS = 300
const MAX_LETTERS = 100
// No Show is this old, so an earlier date is a year not yet typed in full.
const FIRST_DATE = '2000-01-01'

function SearchBox({
  text,
  disabled,
  error,
  onChange,
}: {
  text: string
  disabled: boolean
  error: string | undefined
  onChange: Change
}) {
  const { draft, setDraft, sent, outside } = useUrlDraft(text)
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined)
  useEffect(() => () => clearTimeout(timer.current), [outside])
  const tooLong = letterCount(draft) > MAX_LETTERS

  function type(next: string) {
    setDraft(next)
    clearTimeout(timer.current)
    // Past the limit nothing is sent (frontend design 4): the API would refuse it.
    if (letterCount(next) > MAX_LETTERS) return
    timer.current = setTimeout(() => {
      sent(next)
      onChange({ text: next || undefined })
    }, PAUSE_MS)
  }

  return (
    <div className="flex flex-col gap-xs">
      <TextField
        type="search"
        label={strings.showList.search}
        value={draft}
        disabled={disabled}
        error={tooLong ? strings.showList.tooLong : error}
        onChange={(event) => type(event.target.value)}
      />
      {tooShort(draft) && (
        <output className="type-body-sm text-muted-foreground">{strings.showList.tooShort}</output>
      )}
    </div>
  )
}

// The cities that have a Venue (3.15's city filter): read from `GET /venues`, so the list is written nowhere else.
// One chip each, in a row that scrolls on a narrow screen; the chosen one is pressed.
function CityFilter({ city, onChange }: { city: string; onChange: Change }) {
  const { data } = useQuery({
    ...venuesListVenuesOptions({ query: { pageSize: 100, withShows: true } }),
    staleTime: 60_000,
  })
  const cities = new Set(data?.data.map((venue) => venue.city))
  // A city from a shared link that the list does not hold (yet) stays visible and can be changed.
  if (city) cities.add(city)
  return (
    <fieldset
      aria-label={strings.showList.city}
      className="-m-xs flex min-w-0 gap-sm overflow-x-auto p-xs lg:flex-wrap"
    >
      {['', ...[...cities].sort()].map((name) => (
        <Button
          key={name}
          variant={name === city ? 'primary' : 'secondary'}
          aria-pressed={name === city}
          onClick={() => onChange({ city: name || undefined })}
        >
          {name || strings.showList.allCities}
        </Button>
      ))}
    </fieldset>
  )
}

function DateFilter({
  label,
  value,
  error,
  onPick,
}: {
  label: string
  value: string
  error?: string
  onPick: (value: string) => void
}) {
  const { draft, setDraft, sent } = useUrlDraft(value)
  return (
    <TextField
      type="date"
      label={label}
      value={draft}
      error={error}
      onChange={(event) => {
        const next = event.target.value
        setDraft(next)
        // A date field reports a whole date after each digit of the year: 0002, 0020, 0202.
        if (next && next < FIRST_DATE) return
        sent(next)
        onPick(next)
      }}
    />
  )
}

export function ShowFilters({
  search,
  searchDisabled,
  searchError,
  onChange,
}: {
  search: ShowSearch
  searchDisabled: boolean
  searchError: string | undefined
  onChange: Change
}) {
  return (
    <search className="flex flex-col gap-lg">
      <div className="grid grid-cols-2 gap-md rounded-lg border border-border bg-surface p-lg lg:grid-cols-4">
        <div className="col-span-2">
          <SearchBox
            text={search.text ?? ''}
            disabled={searchDisabled}
            error={searchError}
            onChange={onChange}
          />
        </div>
        <DateFilter
          label={strings.showList.from}
          value={search.dateFrom ?? ''}
          onPick={(value) => onChange({ dateFrom: value || undefined })}
        />
        <DateFilter
          label={strings.showList.to}
          value={search.dateTo ?? ''}
          error={endsBeforeStart(search) ? strings.showList.endsBeforeStart : undefined}
          onPick={(value) => onChange({ dateTo: value || undefined })}
        />
      </div>
      <CityFilter city={search.city ?? ''} onChange={onChange} />
    </search>
  )
}
