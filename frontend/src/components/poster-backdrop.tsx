// A Show's own Poster, blurred, behind its heading (DESIGN.md, Elevation & Depth). A picture only; the surface colour
// over it keeps the text's contrast in both themes. The parent is `relative isolate overflow-hidden`.
export function PosterBackdrop({ url }: { url: string | null }) {
  if (!url) return null
  return (
    <div aria-hidden="true" className="absolute inset-0 -z-10">
      <img src={url} alt="" className="size-full scale-125 object-cover blur-backdrop" />
      <div className="absolute inset-0 bg-surface/70" />
    </div>
  )
}
