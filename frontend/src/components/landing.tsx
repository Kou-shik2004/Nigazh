import beams from '@/assets/landing/beams.webp'
import hands from '@/assets/landing/hands.webp'
import mics from '@/assets/landing/mics.webp'
import violin from '@/assets/landing/strings.webp'
import { SeatRows } from '@/components/seat-rows'

// Signed out there is no API, so these few pictures ship with the app (credits: the backend's seed_posters).
const posters = [hands, violin, beams, mics]

// The frame of the three signed-out pages: what the site is, the stage and its seats, some posters, and Clerk's form.
// On a phone the form comes right after the words.
export function Landing({
  title,
  intro,
  children,
}: {
  title: string
  intro: string
  // The form and what goes under it.
  children: React.ReactNode
}) {
  return (
    <div className="stage-glow -mt-xl grid gap-2xl pt-2xl lg:grid-cols-2 lg:gap-x-3xl lg:pt-3xl">
      <div className="flex flex-col gap-lg">
        <h1 className="type-display-sm lg:type-display">{title}</h1>
        <p className="max-w-prose type-body-md text-muted-foreground">{intro}</p>
      </div>
      <div className="flex min-w-0 flex-col items-center gap-lg lg:col-start-2 lg:row-span-2 lg:row-start-1">
        {children}
      </div>
      <div className="flex min-w-0 flex-col gap-xl">
        <SeatRows />
        <ul aria-hidden="true" className="grid grid-cols-4 gap-sm">
          {posters.map((url) => (
            <li key={url} className="group">
              <img
                src={url}
                alt=""
                width={360}
                height={480}
                className="aspect-3/4 w-full rounded-sm object-cover transition-transform group-hover:-translate-y-1"
              />
            </li>
          ))}
        </ul>
      </div>
    </div>
  )
}
