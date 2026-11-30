import { ImageIcon } from '@phosphor-icons/react/dist/csr/Image'
import { useState } from 'react'

// A Poster in its fixed 3:4 box (frontend design 9; DESIGN.md, Layout): the box has its size before the picture arrives,
// so nothing moves. No picture, or one that cannot be read (the store is down, 3.18), shows the placeholder. The caller
// passes `key={url}`, so a new address is tried afresh.
export function Poster({
  url,
  alt,
  eager = false,
}: {
  url: string | null
  alt: string
  // Above the fold: loaded at once. The rest wait until they come near the screen.
  eager?: boolean
}) {
  const [failed, setFailed] = useState(false)
  return (
    <div className="aspect-3/4 overflow-hidden rounded-lg bg-surface-raised">
      {url && !failed ? (
        <img
          src={url}
          alt={alt}
          width={400}
          height={533}
          loading={eager ? 'eager' : 'lazy'}
          onError={() => setFailed(true)}
          className="size-full object-cover"
        />
      ) : (
        <div
          data-slot="poster-placeholder"
          aria-hidden="true"
          className="flex size-full items-center justify-center text-muted-foreground"
        >
          <ImageIcon className="size-11" />
        </div>
      )}
    </div>
  )
}
