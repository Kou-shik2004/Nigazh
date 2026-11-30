import { useEffect, useEffectEvent, useRef } from 'react'

import { readEnv } from '@/env'
import { currentTheme } from '@/lib/theme'

// Cloudflare Turnstile, rendered explicitly (3.8; frontend design 6 and 7). Its script is added the first time a
// widget is shown, so only the pages that ask for a check run it. To reset a widget, the caller changes its `key`.

const SCRIPT = 'https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit'
// How long the page waits for the script before it goes on without the widget.
const LOAD_LIMIT_MS = 10_000

// Sent in the token's place when the browser has no widget. The server asks Turnstile about it: unreachable there too
// and the step goes on (3.13), reachable and it is refused like any bad token.
const NO_TOKEN = 'unavailable'

type WidgetOptions = {
  sitekey: string
  action: string
  theme: 'dark' | 'light'
  callback: (token: string) => void
  'error-callback': () => boolean
  'timeout-callback': () => void
}

type Api = {
  render: (element: HTMLElement, options: WidgetOptions) => string | undefined
  remove: (widgetId: string) => void
}

declare global {
  interface Window {
    turnstile?: Api
  }
}

let loading: Promise<Api> | null = null

function loadApi(): Promise<Api> {
  if (window.turnstile) return Promise.resolve(window.turnstile)
  loading ??= new Promise<Api>((resolve, reject) => {
    const script = document.createElement('script')
    const failed = () => {
      script.remove()
      loading = null
      reject(new Error('Turnstile did not load'))
    }
    script.src = SCRIPT
    script.async = true
    script.addEventListener('load', () => (window.turnstile ? resolve(window.turnstile) : failed()))
    script.addEventListener('error', failed)
    document.head.append(script)
  })
  return loading
}

type Props = {
  // The step the token is for: the server refuses a token solved for another.
  action: 'queue_join' | 'reserve'
  // A solved check, or the stand-in when none can be had. May be called again with a newer token.
  onToken: (token: string) => void
}

export function Turnstile({ action, onToken }: Props) {
  const box = useRef<HTMLDivElement>(null)
  const token = useEffectEvent((value: string) => onToken(value))
  useEffect(() => {
    let widget: string | undefined
    let api: Api | undefined
    let gone = false
    const give = (value: string) => {
      if (!gone) token(value)
    }
    const limit = setTimeout(() => give(NO_TOKEN), LOAD_LIMIT_MS)
    void loadApi().then(
      (loaded) => {
        clearTimeout(limit)
        if (gone || !box.current) return
        api = loaded
        widget = loaded.render(box.current, {
          sitekey: readEnv().VITE_TURNSTILE_SITE_KEY,
          action,
          // The theme the page has when the widget is made; a widget already shown keeps its own.
          theme: currentTheme(),
          callback: give,
          // `true`: the failure is handled here. The widget still retries by itself.
          'error-callback': () => {
            give(NO_TOKEN)
            return true
          },
          'timeout-callback': () => give(NO_TOKEN),
        })
      },
      () => {
        clearTimeout(limit)
        give(NO_TOKEN)
      },
    )
    return () => {
      gone = true
      clearTimeout(limit)
      if (widget !== undefined) api?.remove(widget)
    }
  }, [action])
  return <div ref={box} />
}
