import { useQueryClient, useSuspenseQuery } from '@tanstack/react-query'
import { useState } from 'react'

import {
  adminShowsListAnyShowsQueryKey,
  showsBrowseShowsQueryKey,
  showsReadShowQueryKey,
} from '@/client/@tanstack/react-query.gen'
import { adminShowsUpdateAnyShow } from '@/client/sdk.gen'
import { adminShowOptions } from '@/lib/admin-show'
import { showOptions } from '@/lib/show-query'
import { strings } from '@/strings'

import { EditForm } from './edit-form'
import { PosterSection } from './poster-section'

const text = strings.admin.shows

// The Admin's edit of a Show whose Organizer deleted their account: the Organizer's own form and Poster upload, sent to
// the Admin's routes. Only the text, date and time may change, so every other field is fixed.
export function OrphanEdit({ showId }: { showId: string }) {
  const queryClient = useQueryClient()
  const { data } = useSuspenseQuery(adminShowOptions(showId))
  // The Admin's read holds no Blocks, so they come from the public Show.
  const { data: detail } = useSuspenseQuery(showOptions(showId))
  // The version the form was opened on (as the Organizer's edit page).
  const [opened, setOpened] = useState(data)
  const [saved, setSaved] = useState(false)
  const path = { showId }
  const reopen = async () =>
    setOpened(await queryClient.fetchQuery({ ...adminShowOptions(showId), staleTime: 0 }))
  return (
    <div className="flex flex-col items-start gap-xl">
      <PosterSection showId={showId} name={opened.show.name} cancelled={false} area="admin" />
      <h2 className="type-headline-sm">{text.edit}</h2>
      <EditForm
        key={opened.etag}
        show={{ ...opened.show, blocks: detail.blocks }}
        fixed
        fixedReason={text.fixed}
        save={async (body) => {
          setSaved(false)
          const { name, performer, description, startsAt } = body
          await adminShowsUpdateAnyShow({
            path,
            body: { name, performer, description, startsAt },
            headers: { 'if-match': opened.etag },
            throwOnError: true,
          })
        }}
        onSaved={async () => {
          void queryClient.invalidateQueries({ queryKey: adminShowsListAnyShowsQueryKey() })
          void queryClient.invalidateQueries({ queryKey: showsBrowseShowsQueryKey() })
          void queryClient.invalidateQueries({ queryKey: showsReadShowQueryKey({ path }) })
          await reopen()
          setSaved(true)
        }}
        onUnchanged={() => undefined}
        onReload={reopen}
      />
      <output className="type-body-sm">{saved ? text.saved : null}</output>
    </div>
  )
}
