import { useMutation, useQueryClient, useSuspenseQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { useState } from 'react'

import {
  adminPaymentsListFailedRefundsQueryKey,
  adminPaymentsRetryRefundMutation,
} from '@/client/@tanstack/react-query.gen'
import type { FailedRefund } from '@/client/types.gen'
import { ConfirmDialog } from '@/components/confirm-dialog'
import { CursorPager } from '@/components/cursor-pager'
import { FormError } from '@/components/form-error'
import { Button, buttonVariants } from '@/components/ui/button'
import { ApiError, type ErrorCode, errorText } from '@/lib/errors'
import { formatRupees, formatShowTime } from '@/lib/format'
import { strings } from '@/strings'

import { afterAction, failedRefundsOptions } from './queries'
import { Nothing, Table } from './table'

const text = strings.admin.refunds

// The refusals said in the row; any other failure is the global toast's (frontend design 3).
const refusals: ErrorCode[] = ['PAYMENT_NOT_FOUND', 'REFUND_NOT_REFUSED', 'RATE_LIMITED']

function isRefusal(error: unknown): error is ApiError {
  return error instanceof ApiError && refusals.some((code) => code === error.code)
}

function Retry({ refund }: { refund: FailedRefund }) {
  const queryClient = useQueryClient()
  const [asking, setAsking] = useState(false)
  const done = () => {
    setAsking(false)
    afterAction(queryClient, adminPaymentsListFailedRefundsQueryKey())
  }
  const retry = useMutation({
    ...adminPaymentsRetryRefundMutation(),
    meta: { handledCodes: refusals },
    onSuccess: done,
    onError: (error) => {
      if (isRefusal(error)) done()
    },
  })

  if (retry.isSuccess) return <output className="type-label-md">{text.retryStarted}</output>
  // Only a refused refund can be retried; one pending at Razorpay is asked about there (low-level 2).
  if (refund.problem === 'pending_at_gateway') {
    const reason = `reason-${refund.paymentId}`
    return (
      <div className="flex flex-col items-start gap-xs">
        <Button variant="secondary" disabled focusableWhenDisabled aria-describedby={reason}>
          {text.retry}
        </Button>
        <p id={reason} className="text-muted-foreground">
          {text.pendingReason}
        </p>
      </div>
    )
  }
  return (
    <div className="flex flex-col items-start gap-sm">
      <ConfirmDialog
        trigger={text.retry}
        title={text.retryTitle}
        consequence={text.retryConsequence(formatRupees(refund.amount))}
        confirm={text.retryConfirm}
        keep={text.keep}
        open={asking}
        pending={retry.isPending}
        error={null}
        onOpenChange={setAsking}
        onConfirm={() => retry.mutate({ path: { paymentId: refund.paymentId } })}
      />
      <FormError message={isRefusal(retry.error) ? errorText(retry.error) : undefined} />
    </div>
  )
}

export function FailedRefunds({ after }: { after: string | undefined }) {
  const { data } = useSuspenseQuery(failedRefundsOptions(after))
  return (
    <div className="flex flex-col items-start gap-lg">
      {data.data.length === 0 ? (
        <Nothing title={text.empty} />
      ) : (
        <Table
          headings={[text.booking, text.show, text.amount, text.problem, text.since, text.action]}
        >
          {data.data.map((refund) => (
            <tr key={refund.paymentId} className="border-t border-border align-top">
              <th scope="row" className="py-sm pr-sm type-label-md">
                {refund.bookingCode}
              </th>
              <td className="py-sm pr-sm">
                <Link
                  to="/admin/shows/$showId"
                  params={{ showId: refund.showId }}
                  className={buttonVariants({ variant: 'link', size: 'inline' })}
                >
                  {refund.showName}
                </Link>
              </td>
              <td className="py-sm pr-sm type-label-md">{formatRupees(refund.amount)}</td>
              <td className="py-sm pr-sm">
                <p>{text.problems[refund.problem]}</p>
                <p className="text-muted-foreground">{text.reasons[refund.reason]}</p>
              </td>
              <td className="py-sm pr-sm">{formatShowTime(refund.since)}</td>
              <td className="py-sm">
                <Retry refund={refund} />
              </td>
            </tr>
          ))}
        </Table>
      )}
      <CursorPager after={after} nextCursor={data.nextCursor} />
    </div>
  )
}
