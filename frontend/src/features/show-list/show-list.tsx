import { keepPreviousData, skipToken, useQuery } from '@tanstack/react-query'

import { Pagination } from '@/components/pagination'
import { Button } from '@/components/ui/button'
import { Empty, EmptyContent, EmptyHeader, EmptyTitle } from '@/components/ui/empty'
import { serverClockOffset } from '@/lib/api'
import { ApiError } from '@/lib/errors'
import { useSecondsLeft } from '@/lib/use-countdown'
import { useDelayedPending } from '@/lib/use-delayed-pending'
import { strings } from '@/strings'

import { FeaturedShow } from './featured-show'
import { ShowFilters } from './filters'
import { endsBeforeStart, type ShowSearch, showListOptions } from './search'
import { ShowCards, ShowCardsSkeleton } from './show-cards'

// The two refusals the page says in place; every other failure is the error page's.
function refusal(error: unknown): ApiError | null {
  if (!(error instanceof ApiError)) return null
  return error.code === 'RATE_LIMITED' || error.code === 'VALIDATION_FAILED' ? error : null
}

function limitedBy(error: unknown): boolean {
  return refusal(error)?.code === 'RATE_LIMITED'
}

function useShows(search: ShowSearch) {
  const options = showListOptions(search)
  return useQuery({
    ...options,
    // A range the API would refuse is not sent.
    queryFn: endsBeforeStart(search) ? skipToken : options.queryFn,
    // The last answer stays on screen while the next one is on its way.
    placeholderData: keepPreviousData,
    // A refused search is not sent again by itself: coming back to the tab or the network would lift the wait.
    refetchOnWindowFocus: (query) => !limitedBy(query.state.error),
    refetchOnReconnect: (query) => !limitedBy(query.state.error),
    throwOnError: (error, query) => query.state.data === undefined && !refusal(error),
  })
}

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
        {skeleton ? (
          <ShowCardsSkeleton />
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
