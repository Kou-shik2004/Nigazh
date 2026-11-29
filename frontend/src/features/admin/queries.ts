import type { QueryClient, QueryKey } from '@tanstack/react-query'

import {
  adminAccountsListAccountsOptions,
  adminListActionsOptions,
  adminListActionsQueryKey,
  adminOrganizersListProfilesOptions,
  adminPaymentsListFailedRefundsOptions,
  adminShowsListAnyShowsOptions,
} from '@/client/@tanstack/react-query.gen'
import type { ProfileStatus, TargetType } from '@/client/types.gen'

// The Admin's tables are kept 30 s (frontend design 3, "How fresh each query must be").
const staleTime = 30_000

export function profilesOptions(status: ProfileStatus, page: number | undefined) {
  return { ...adminOrganizersListProfilesOptions({ query: { status, page } }), staleTime }
}

export function accountsOptions(email: string | undefined, page: number | undefined) {
  return { ...adminAccountsListAccountsOptions({ query: { email, page } }), staleTime }
}

export function showsOptions(page: number | undefined) {
  return { ...adminShowsListAnyShowsOptions({ query: { page } }), staleTime }
}

export function failedRefundsOptions(after: string | undefined) {
  return { ...adminPaymentsListFailedRefundsOptions({ query: { cursor: after } }), staleTime }
}

// The record, or one Show's or account's history (`targetType` and `targetId` together).
export type Target = { targetType?: TargetType; targetId?: string }

export function actionsOptions(after: string | undefined, { targetType, targetId }: Target) {
  return {
    ...adminListActionsOptions({ query: { cursor: after, targetType, targetId } }),
    staleTime,
  }
}

// An action's returned row is written into every cached page of its list, so the new state shows at once (F70). The
// lists are only marked old, not read again: a decided row would leave a "pending" list under the Admin's pointer.
export function writeRow<Row extends { id: string }>(
  queryClient: QueryClient,
  queryKey: QueryKey,
  row: Row,
) {
  queryClient.setQueriesData<{ data: Row[] }>(
    { queryKey },
    (list) => list && { ...list, data: list.data.map((old) => (old.id === row.id ? row : old)) },
  )
  afterAction(queryClient, queryKey)
}

// Every Admin action is in the action record, and its table is old now (frontend design 3).
export function afterAction(queryClient: QueryClient, queryKey: QueryKey) {
  void queryClient.invalidateQueries({ queryKey, refetchType: 'none' })
  void queryClient.invalidateQueries({ queryKey: adminListActionsQueryKey() })
}
