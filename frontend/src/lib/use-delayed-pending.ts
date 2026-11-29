import { useEffect, useRef, useState } from 'react'

// Whether to draw the loading state (frontend design 4, Page states; standard 11, States): only after the wait has lasted
// 200 ms, so a fast answer shows no flash, and then for at least 500 ms, so a slow one shows no flicker. For a page that
// keeps its own controls on screen while it loads; a route that waits in its loader gets the same two times from the
// router (`router.tsx`).
export function useDelayedPending(pending: boolean, delay = 200, minimum = 500): boolean {
  const [shown, setShown] = useState(false)
  const shownAt = useRef(0)
  useEffect(() => {
    if (pending === shown) return
    const wait = pending ? delay : shownAt.current + minimum - Date.now()
    const timer = setTimeout(
      () => {
        if (pending) shownAt.current = Date.now()
        setShown(pending)
      },
      Math.max(0, wait),
    )
    return () => clearTimeout(timer)
  }, [pending, shown, delay, minimum])
  return shown
}
