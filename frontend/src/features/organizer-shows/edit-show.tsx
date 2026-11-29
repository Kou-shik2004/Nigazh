import { useQueryClient, useSuspenseQuery } from '@tanstack/react-query'
import { Link, useNavigate } from '@tanstack/react-router'
import { useState } from 'react'

import {
  organizerShowsListOwnShowsQueryKey,
  organizerShowsReadOwnShowQueryKey,
  showsBrowseShowsQueryKey,
  showsReadShowQueryKey,
} from '@/client/@tanstack/react-query.gen'
import { organizerShowsUpdateOwnShow } from '@/client/sdk.gen'
import { buttonVariants } from '@/components/ui/button'
import { strings } from '@/strings'

import { EditForm } from './edit-form'
import { PosterSection } from './poster-section'
import { editShowOptions } from './queries'

const text = strings.showForm

export function EditShow({ showId }: { showId: string }) {
  const queryClient = useQueryClient()
  const { data } = useSuspenseQuery(editShowOptions(showId))
  // The version the form was opened on. A re-read in the background does not move it, or a save would overwrite a
  // change the Organizer never saw.
  const [opened, setOpened] = useState(data)
  const navigate = useNavigate()
  const path = { showId }
  const overview = () =>
    void navigate({ to: '/organizer/shows/$showId', params: path, ignoreBlocker: true })
  if (opened.show.status === 'cancelled') {
    return (
      <>
        <p className="type-body-md text-destructive">{text.cancelled}</p>
        <Link
          to="/organizer/shows/$showId"
          params={{ showId }}
          className={buttonVariants({ variant: 'secondary' })}
        >
          {text.back}
        </Link>
      </>
    )
  }
  return (
    <>
      <PosterSection showId={showId} name={opened.show.name} cancelled={false} />
      <EditForm
        key={opened.etag}
        show={opened.show}
        save={async (body) => {
          const { data: saved } = await organizerShowsUpdateOwnShow({
            path,
            body,
            headers: { 'if-match': opened.etag },
            throwOnError: true,
          })
          return saved
        }}
        onSaved={(saved) => {
          queryClient.setQueryData(organizerShowsReadOwnShowQueryKey({ path }), saved)
          // Every other copy of this Show (frontend design 3): the edit form's, the tables and the public pages.
          queryClient.removeQueries({ queryKey: editShowOptions(showId).queryKey })
          void queryClient.invalidateQueries({ queryKey: organizerShowsListOwnShowsQueryKey() })
          void queryClient.invalidateQueries({ queryKey: showsBrowseShowsQueryKey() })
          void queryClient.invalidateQueries({ queryKey: showsReadShowQueryKey({ path }) })
          overview()
        }}
        onUnchanged={overview}
        onReload={async () => setOpened(await queryClient.fetchQuery(editShowOptions(showId)))}
      />
    </>
  )
}
