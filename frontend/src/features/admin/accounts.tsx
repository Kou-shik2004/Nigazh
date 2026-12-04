import { useMutation, useQueryClient, useSuspenseQuery } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'

import {
  adminAccountsLiftSuspensionMutation,
  adminAccountsListAccountsQueryKey,
  adminAccountsSuspendAccountMutation,
} from '@/client/@tanstack/react-query.gen'
import type { AdminAccount } from '@/client/types.gen'
import { ConfirmDialog } from '@/components/confirm-dialog'
import { FormError } from '@/components/form-error'
import { Pagination } from '@/components/pagination'
import { Button } from '@/components/ui/button'
import { Spinner } from '@/components/ui/spinner'
import { TextField } from '@/components/ui/text-field'
import { ApiError, type ErrorCode, errorText } from '@/lib/errors'
import { formatShowTime } from '@/lib/format'
import { useUrlDraft } from '@/lib/use-url-draft'
import { strings } from '@/strings'

import { HistoryLink } from './history-link'
import { accountsOptions, afterAction, writeRow } from './queries'
import { Nothing, Table } from './table'

const text = strings.admin.accounts

// As the Show list's search box (3.15).
const PAUSE_MS = 300
// The longest address SMTP carries, the API's own limit.
const MAX_EMAIL = 254

// The refusals said in the row; any other failure is the global toast's (frontend design 3).
const refusals: ErrorCode[] = [
  'ACCOUNT_NOT_FOUND',
  'ACCOUNT_ALREADY_SUSPENDED',
  'ACCOUNT_NOT_SUSPENDED',
  'ADMIN_NOT_SUSPENDABLE',
  'RATE_LIMITED',
]

function isRefusal(error: unknown): error is ApiError {
  return error instanceof ApiError && refusals.some((code) => code === error.code)
}

function Suspension({ account }: { account: AdminAccount }) {
  const queryClient = useQueryClient()
  const [asking, setAsking] = useState(false)
  const listKey = adminAccountsListAccountsQueryKey()
  const onError = (error: unknown) => {
    if (!isRefusal(error)) return
    setAsking(false)
    afterAction(queryClient, listKey)
  }
  const suspend = useMutation({
    ...adminAccountsSuspendAccountMutation(),
    meta: { handledCodes: refusals },
    onSuccess: (suspended) => {
      setAsking(false)
      writeRow(queryClient, listKey, suspended)
    },
    onError,
  })
  const lift = useMutation({
    ...adminAccountsLiftSuspensionMutation(),
    meta: { handledCodes: refusals },
    // A lift answers 204, so the row is written from what was asked for.
    onSuccess: () => writeRow(queryClient, listKey, { ...account, status: 'active' }),
    onError,
  })
  const refused = [suspend.error, lift.error].find(isRefusal)
  const path = { accountId: account.id }

  return (
    <div className="flex flex-col items-start gap-sm">
      {/* An account being deleted is already refused everything: nothing to suspend. */}
      {account.status === 'active' && account.role !== 'admin' && !account.deletionRequestedAt && (
        <ConfirmDialog
          trigger={text.suspend}
          title={text.suspendTitle}
          consequence={text.suspendConsequence}
          confirm={text.suspendConfirm}
          keep={text.keep}
          open={asking}
          pending={suspend.isPending}
          error={null}
          onOpenChange={setAsking}
          onConfirm={() => {
            lift.reset()
            suspend.mutate({ path })
          }}
        />
      )}
      {account.status === 'suspended' && (
        <Button
          variant="secondary"
          disabled={lift.isPending}
          focusableWhenDisabled
          aria-busy={lift.isPending}
          onClick={() => {
            suspend.reset()
            lift.mutate({ path })
          }}
        >
          {lift.isPending && <Spinner />}
          {text.lift}
        </Button>
      )}
      <FormError message={refused && errorText(refused)} />
    </div>
  )
}

export function EmailSearch({
  email,
  onChange,
}: {
  email: string
  onChange: (email: string | undefined) => void
}) {
  const { draft, setDraft, sent, outside } = useUrlDraft(email)
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined)
  useEffect(() => () => clearTimeout(timer.current), [outside])
  return (
    <search className="w-full max-w-prose">
      <TextField
        type="search"
        label={text.search}
        value={draft}
        maxLength={MAX_EMAIL}
        onChange={(event) => {
          const next = event.target.value
          setDraft(next)
          clearTimeout(timer.current)
          timer.current = setTimeout(() => {
            sent(next)
            onChange(next || undefined)
          }, PAUSE_MS)
        }}
      />
    </search>
  )
}

export function Accounts({ email, page }: { email: string | undefined; page: number | undefined }) {
  const { data } = useSuspenseQuery(accountsOptions(email, page))
  return (
    <div className="flex flex-col items-start gap-lg">
      {data.total === 0 ? (
        <Nothing title={text.empty} />
      ) : (
        <Table headings={[text.account, text.role, text.status, text.joined, text.action]}>
          {data.data.map((account) => (
            <tr key={account.id} className="border-t border-border align-top">
              <th scope="row" className="py-sm pr-sm">
                {account.name ?? text.erased}
                <p className="font-normal text-muted-foreground">{account.email}</p>
              </th>
              <td className="py-sm pr-sm">{text.roles[account.role]}</td>
              <td className="py-sm pr-sm type-label-md">
                {text.statuses[account.status]}
                {/* The erase runs until the status is `deleted` (V1.1 06). */}
                {account.deletionRequestedAt && account.status !== 'deleted' && (
                  <p className="font-normal text-muted-foreground">
                    {text.beingDeletedSince(formatShowTime(account.deletionRequestedAt))}
                  </p>
                )}
              </td>
              <td className="py-sm pr-sm">{formatShowTime(account.createdAt)}</td>
              <td className="py-sm">
                <Suspension account={account} />
                <HistoryLink targetType="account" targetId={account.id} />
              </td>
            </tr>
          ))}
        </Table>
      )}
      <Pagination
        page={data.page}
        last={data.totalPages}
        summary={strings.admin.pageOf(data.page, data.totalPages, data.total)}
      />
    </div>
  )
}
