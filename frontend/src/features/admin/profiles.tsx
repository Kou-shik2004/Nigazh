import { useMutation, useQueryClient, useSuspenseQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { useState } from 'react'

import {
  adminOrganizersApproveMutation,
  adminOrganizersListProfilesQueryKey,
  adminOrganizersRejectMutation,
} from '@/client/@tanstack/react-query.gen'
import type { AdminProfile, ProfileStatus } from '@/client/types.gen'
import { ConfirmDialog } from '@/components/confirm-dialog'
import { FormError } from '@/components/form-error'
import { Pagination } from '@/components/pagination'
import { Button, buttonVariants } from '@/components/ui/button'
import { Spinner } from '@/components/ui/spinner'
import { ApiError, type ErrorCode, errorText } from '@/lib/errors'
import { formatShowTime } from '@/lib/format'
import { strings } from '@/strings'

import { afterAction, profilesOptions, writeRow } from './queries'
import { Nothing, Table } from './table'

const text = strings.admin.profiles
const statuses: ProfileStatus[] = ['pending', 'approved', 'rejected']

// The refusals said in the row; any other failure is the global toast's (frontend design 3).
const refusals: ErrorCode[] = [
  'ORGANIZER_PROFILE_ALREADY_DECIDED',
  'ORGANIZER_PROFILE_NOT_FOUND',
  'RATE_LIMITED',
]

function isRefusal(error: unknown): error is ApiError {
  return error instanceof ApiError && refusals.some((code) => code === error.code)
}

function Decide({ profile }: { profile: AdminProfile }) {
  const queryClient = useQueryClient()
  const [asking, setAsking] = useState(false)
  const listKey = adminOrganizersListProfilesQueryKey()
  const options = {
    meta: { handledCodes: refusals },
    onSuccess: (decided: AdminProfile) => {
      setAsking(false)
      writeRow(queryClient, listKey, decided)
    },
    // The refusal stays in the row; the list is read again the next time it is opened.
    onError: (error: unknown) => {
      if (!isRefusal(error)) return
      setAsking(false)
      afterAction(queryClient, listKey)
    },
  }
  const approve = useMutation({ ...adminOrganizersApproveMutation(), ...options })
  const reject = useMutation({ ...adminOrganizersRejectMutation(), ...options })
  const refused = [approve.error, reject.error].find(isRefusal)
  const decided = refused !== undefined && refused.code !== 'RATE_LIMITED'
  const path = { profileId: profile.id }

  return (
    <div className="flex flex-col items-start gap-sm">
      {profile.status === 'pending' ? (
        <>
          <Button
            disabled={approve.isPending || reject.isPending || decided}
            focusableWhenDisabled
            aria-busy={approve.isPending}
            onClick={() => {
              reject.reset()
              approve.mutate({ path })
            }}
          >
            {approve.isPending && <Spinner />}
            {text.approve}
          </Button>
          {!decided && !approve.isPending && (
            <ConfirmDialog
              trigger={text.reject}
              title={text.rejectTitle}
              consequence={text.rejectConsequence}
              confirm={text.rejectConfirm}
              keep={text.keep}
              open={asking}
              pending={reject.isPending}
              error={null}
              onOpenChange={setAsking}
              onConfirm={() => {
                approve.reset()
                reject.mutate({ path })
              }}
            />
          )}
        </>
      ) : (
        <p className="type-label-md">{text.statuses[profile.status]}</p>
      )}
      <FormError message={refused && errorText(refused)} />
    </div>
  )
}

function Tabs() {
  return (
    <nav aria-label={text.tabs} className="flex flex-wrap gap-sm">
      {statuses.map((status) => (
        <Link
          key={status}
          to="/admin/organizer-profiles"
          search={status === 'pending' ? {} : { status }}
          activeOptions={{ exact: true }}
          className={buttonVariants({ variant: 'secondary' })}
          activeProps={{ className: buttonVariants() }}
        >
          {text.statuses[status]}
        </Link>
      ))}
    </nav>
  )
}

export function Profiles({ status, page }: { status: ProfileStatus; page: number | undefined }) {
  const { data } = useSuspenseQuery(profilesOptions(status, page))
  return (
    <div className="flex flex-col items-start gap-lg">
      <Tabs />
      {data.total === 0 ? (
        <Nothing title={text.empty[status]} />
      ) : (
        <Table headings={[text.organization, text.contact, text.applied, text.decision]}>
          {data.data.map((profile) => (
            <tr key={profile.id} className="border-t border-border align-top">
              <th scope="row" className="py-sm pr-sm">
                {profile.organizationName}
                <p className="font-normal text-muted-foreground">{profile.about}</p>
                {/* Text, not a link: the address is whatever the applicant typed. */}
                <p className="font-normal text-muted-foreground">{profile.website}</p>
              </th>
              <td className="py-sm pr-sm">
                <p>{profile.accountName}</p>
                <p>{profile.accountEmail}</p>
                <p>{profile.phone}</p>
              </td>
              <td className="py-sm pr-sm type-label-md">{formatShowTime(profile.appliedAt)}</td>
              <td className="py-sm">
                <Decide profile={profile} />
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
