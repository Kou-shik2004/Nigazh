import { Pagination } from '@/components/pagination'
import { Button } from '@/components/ui/button'
import { Empty, EmptyContent, EmptyHeader, EmptyTitle } from '@/components/ui/empty'
import { serverClockOffset } from '@/lib/api'
import { useSecondsLeft } from '@/lib/use-countdown'
import { useDelayedPending } from '@/lib/use-delayed-pending'
import { strings } from '@/strings'

import { FeaturedShow } from './featured-show'
import { ShowFilters } from './filters'
import type { ShowSearch } from './search'
import { ShowCards, ShowCardsSkeleton } from './show-cards'
import { refusal, useShows } from './use-shows'

export function ShowList({
  search,
  onChange,
  onClear,
}: {
  search: ShowSearch
  onChange: (changes: Partial<ShowSearch>) => void
  onClear: () => void
}) {
  const query = useShows(search)
  const refused = refusal(query.error)
  const limited = refused?.code === 'RATE_LIMITED' ? refused : null
  const secondsLeft = useSecondsLeft(
    limited ? query.errorUpdatedAt + serverClockOffset() + (limited.retryAfter ?? 0) * 1000 : null,
  )
  const waiting = query.isFetching && (query.isPending || query.isPlaceholderData)
  const skeleton = useDelayedPending(waiting)
  // The first answer has nothing to keep on screen: the cards' boxes hold the place, so the footer is not pushed away.
  const firstLoad = query.isFetching && query.isPending

  return (
    <>
      <FeaturedShow search={search} />
      <ShowFilters
        search={search}
        searchDisabled={secondsLeft > 0}
        searchError={refused?.errors.find((item) => item.field === 'text')?.error}
        onChange={onChange}
      />
      {limited && (
        <div role="alert" className="flex flex-wrap items-center gap-md">
          <p>{secondsLeft > 0 ? strings.showList.tooMany(secondsLeft) : strings.showList.mayTry}</p>
          <Button variant="secondary" disabled={secondsLeft > 0} onClick={() => query.refetch()}>
            {strings.failures.other.tryAgain}
          </Button>
        </div>
      )}
      <div aria-busy={waiting || skeleton} className="flex flex-col gap-xl">
        {skeleton || firstLoad ? (
          <ShowCardsSkeleton pulse={skeleton} />
        ) : (
          query.data && <Results answer={query.data} onClear={onClear} />
        )}
      </div>
    </>
  )
}

function Results({
  answer,
  onClear,
}: {
  answer: NonNullable<ReturnType<typeof useShows>['data']>
  onClear: () => void
}) {
  if (answer.total === 0) {
    return (
      <Empty>
        <EmptyHeader>
          <EmptyTitle>{strings.showList.emptyTitle}</EmptyTitle>
        </EmptyHeader>
        <EmptyContent>
          <Button variant="secondary" onClick={onClear}>
            {strings.showList.clear}
          </Button>
        </EmptyContent>
      </Empty>
    )
  }
  return (
    <>
      <ShowCards shows={answer.data} />
      <Pagination
        page={answer.page}
        last={answer.totalPages}
        summary={strings.showList.pageOf(answer.page, answer.totalPages, answer.total)}
      />
    </>
  )
}
