import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { CatchBoundary } from '@tanstack/react-router'
import { useRef, useState } from 'react'

import {
  adminShowsReplaceAnyShowPosterMutation,
  organizerShowsReplaceShowPosterMutation,
  showsBrowseShowsQueryKey,
  showsReadShowOptions,
} from '@/client/@tanstack/react-query.gen'
import { FormError } from '@/components/form-error'
import { Poster } from '@/components/poster'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { Spinner } from '@/components/ui/spinner'
import { ApiError, type ErrorCode, errorText } from '@/lib/errors'
import { uploadFetch } from '@/lib/upload-fetch'
import { strings } from '@/strings'

const text = strings.poster

// 3.18: JPEG, PNG or WebP, at most 5 MB. A check for the Organizer's sake only: the server opens the file itself.
const TYPES = ['image/jpeg', 'image/png', 'image/webp']
const MAX_BYTES = 5 * 1024 * 1024

const handledCodes: ErrorCode[] = [
  'PAYLOAD_TOO_LARGE',
  'POSTERS_UNAVAILABLE',
  'VALIDATION_FAILED',
  'SHOW_CANCELLED',
  'SHOW_NOT_FOUND',
  'ORGANIZER_NOT_DELETED',
]

function refusal(error: unknown): string | undefined {
  if (!(error instanceof ApiError) || !handledCodes.some((code) => code === error.code)) return
  if (error.code === 'PAYLOAD_TOO_LARGE') return text.tooLarge
  if (error.code === 'POSTERS_UNAVAILABLE') return text.unavailable
  return error.errors[0]?.error ?? errorText(error)
}

function problemWith(file: File): string | null {
  if (!TYPES.includes(file.type)) return text.wrongType
  return file.size > MAX_BYTES ? text.tooLarge : null
}

// A `data:` address for the preview: the page's policy allows it, and there is nothing to free afterwards.
function readPreview(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.addEventListener('load', () => resolve(reader.result as string))
    reader.addEventListener('error', () => reject(new Error('the chosen file could not be read')))
    reader.readAsDataURL(file)
  })
}

type Chosen = { file: File; preview: string }

// Whose upload route: the Organizer's own, or the Admin's for a Show whose Organizer left.
type Area = 'organizer' | 'admin'

function useUpload(showId: string, area: Area, onDone: () => void) {
  const queryClient = useQueryClient()
  const [percent, setPercent] = useState(0)
  const mutation = useMutation({
    ...(area === 'admin'
      ? adminShowsReplaceAnyShowPosterMutation()
      : organizerShowsReplaceShowPosterMutation()),
    meta: { handledCodes },
    onSuccess: (links) => {
      // The new links go into the page's copy: a read now could still answer with the server's 60 s copy (3.16).
      const { queryKey } = showsReadShowOptions({ path: { showId } })
      queryClient.setQueryData(queryKey, (show) => show && { ...show, poster: links })
      void queryClient.invalidateQueries({ queryKey: showsBrowseShowsQueryKey() })
      onDone()
    },
  })
  const send = (file: File) => {
    setPercent(0)
    mutation.mutate({
      path: { showId },
      body: file,
      headers: { 'Content-Type': file.type },
      fetch: uploadFetch(setPercent),
    })
  }
  return { mutation, percent, send }
}

function Choose({ showId, area }: { showId: string; area: Area }) {
  const input = useRef<HTMLInputElement>(null)
  const [chosen, setChosen] = useState<Chosen | null>(null)
  const [problem, setProblem] = useState<string | null>(null)
  const { mutation, percent, send } = useUpload(showId, area, () => {
    setChosen(null)
    if (input.current) input.current.value = ''
  })
  const choose = async (file: File | undefined) => {
    mutation.reset()
    setChosen(null)
    setProblem(file ? problemWith(file) : null)
    if (!file || problemWith(file)) return
    // A slow read of an earlier file must not replace a later choice.
    const stillChosen = () => input.current?.files?.[0] === file
    try {
      const preview = await readPreview(file)
      if (stillChosen()) setChosen({ file, preview })
    } catch {
      if (stillChosen()) setProblem(text.unreadable)
    }
  }
  const failure = problem ?? (mutation.error ? refusal(mutation.error) : undefined)
  return (
    <div className="flex flex-col items-start gap-md">
      <label className="flex flex-col gap-xs type-label-lg">
        {text.choose}
        <input
          ref={input}
          type="file"
          accept={TYPES.join(',')}
          disabled={mutation.isPending}
          onChange={(event) => void choose(event.target.files?.[0])}
          className="type-body-sm file:mr-md file:h-11 file:rounded-full file:border file:border-border-input file:bg-surface file:px-4.5 file:text-foreground"
        />
      </label>
      <FormError message={failure} />
      {chosen && (
        <>
          <img src={chosen.preview} alt={text.chosen} className="w-24 rounded-sm" />
          <Button
            disabled={mutation.isPending}
            focusableWhenDisabled
            aria-busy={mutation.isPending}
            onClick={() => send(chosen.file)}
          >
            {mutation.isPending && <Spinner />}
            {text.upload}
          </Button>
        </>
      )}
      {mutation.isPending && (
        <progress aria-label={text.progress} value={percent} max={100} className="accent-primary" />
      )}
      <output className="type-body-sm">{mutation.isSuccess ? text.done : null}</output>
    </div>
  )
}

type Props = { showId: string; name: string; cancelled: boolean; area?: Area }

function Body({ showId, name, cancelled, area = 'organizer' }: Props) {
  // The Organizer's own read holds no Poster, so the current one is read from the public Show.
  const show = useQuery({ ...showsReadShowOptions({ path: { showId } }), staleTime: 60_000 })
  const url = show.data?.poster?.large ?? null
  return (
    <>
      <div className="w-48">
        {show.isPending ? (
          <Skeleton className="aspect-3/4" />
        ) : (
          <Poster key={url} url={url} alt={strings.showPage.posterOf(name)} />
        )}
      </div>
      {cancelled ? (
        <p className="type-body-sm text-muted-foreground">{text.cancelled}</p>
      ) : (
        <Choose showId={showId} area={area} />
      )}
    </>
  )
}

// The Poster has its own error boundary: if this part crashes, the rest of the page stays (frontend design 7).
export function PosterSection(props: Props) {
  return (
    <section aria-labelledby="poster-heading" className="flex flex-col items-start gap-md">
      <h2 id="poster-heading" className="type-headline-sm">
        {text.heading}
      </h2>
      <CatchBoundary
        getResetKey={() => props.showId}
        errorComponent={({ reset }) => (
          <div role="alert" className="flex flex-col items-start gap-md">
            <p>{text.crashed}</p>
            <Button variant="secondary" onClick={reset}>
              {strings.failures.other.tryAgain}
            </Button>
          </div>
        )}
      >
        <Body {...props} />
      </CatchBoundary>
    </section>
  )
}
