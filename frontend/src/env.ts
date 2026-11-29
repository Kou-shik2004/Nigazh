import { z } from 'zod'

// The app's public settings (frontend design 7, E9). Everything here ships to the browser, so a secret never
// belongs in it. This file is the only reader of `import.meta.env` (lint), and it is also run by
// `vite.config.ts` before `dev` and `build`, so a missing or wrong setting stops them with this message.
const keyMessage = 'must be a Clerk publishable key (it starts with pk_test_ or pk_live_)'

const turnstileMessage = 'must be a Turnstile site key'

const siteMessage =
  'must be the address of the site, such as https://example.com (no path, no slash at the end)'
const dsnMessage = 'must be a Sentry DSN (an https address)'
const releaseMessage = 'must be the commit SHA (7 to 40 hex characters)'
const faroMessage = 'must be the address Faro sends to (an http or https address)'

const schema = z
  .object({
    VITE_ENVIRONMENT: z.enum(['development', 'staging', 'production'], {
      error: 'must be one of development, staging, production',
    }),
    // Clerk's publishable key is public by design (dashboard, API keys). Its secret key looks alike and starts `sk_`: a
    // secret in a VITE_ setting would ship to every browser, so only the `pk_` shape passes, and the message never prints
    // the value (frontend design 7, E9).
    VITE_CLERK_PUBLISHABLE_KEY: z.string({ error: keyMessage }).regex(/^pk_(test|live)_.+$/, {
      error: keyMessage,
    }),
    // The Turnstile widget's site key (3.8). Public by design; development and CI use Cloudflare's always-pass test key.
    VITE_TURNSTILE_SITE_KEY: z
      .string({ error: turnstileMessage })
      .min(1, { error: turnstileMessage }),
    // The address the site is reached at. Link previews (Open Graph) need full addresses and crawlers run no
    // JavaScript, so `index.html` gets it from here at build time (E11). The origin only: the tags add their own paths.
    VITE_SITE_URL: z
      .url({ protocol: /^https?$/, error: siteMessage })
      .refine((value) => URL.canParse(value) && value === new URL(value).origin, {
        error: siteMessage,
      }),
    // Where crashes go and which build they came from (E8). Only a production build sends anything (E15), so only
    // production needs them (below). The DSN is public by design: it ships in the page.
    VITE_SENTRY_DSN: z.url({ protocol: /^https$/, error: dsnMessage }).optional(),
    // The commit the build is made from, so a crash names the code that ran (E8).
    VITE_RELEASE: z
      .string({ error: releaseMessage })
      .regex(/^[0-9a-f]{7,40}$/, { error: releaseMessage })
      .optional(),
    // Where Faro sends Web Vitals, browser errors and traces (low-level 7, Browser): our collector in development and CI,
    // Grafana Cloud's endpoint in production (its app key is public). Without it Faro does not start; ticket D sets
    // production's.
    VITE_FARO_URL: z.url({ protocol: /^https?$/, error: faroMessage }).optional(),
    // The demo logins the sign-in page shows (3.27): a demo Buyer and a demo Organizer in this Clerk instance. Public by
    // design. A login is shown only when both its values are set; an empty value (Compose's default) is unset.
    VITE_DEMO_BUYER_EMAIL: z.string().optional(),
    VITE_DEMO_BUYER_PASSWORD: z.string().optional(),
    VITE_DEMO_ORGANIZER_EMAIL: z.string().optional(),
    VITE_DEMO_ORGANIZER_PASSWORD: z.string().optional(),
  })
  .superRefine((env, context) => {
    // Staging and production are reached over https, so an http address there is a mistake; `http` is for a developer's
    // own machine.
    if (env.VITE_ENVIRONMENT !== 'development' && !env.VITE_SITE_URL.startsWith('https://')) {
      context.addIssue({
        code: 'custom',
        path: ['VITE_SITE_URL'],
        message: 'must start with https:// in staging and production',
      })
    }
    for (const role of ['BUYER', 'ORGANIZER'] as const) {
      const email = `VITE_DEMO_${role}_EMAIL` as const
      const password = `VITE_DEMO_${role}_PASSWORD` as const
      if (Boolean(env[email]) !== Boolean(env[password])) {
        context.addIssue({
          code: 'custom',
          path: [env[email] ? password : email],
          message: 'set the email and the password, or neither',
        })
      }
    }
    if (env.VITE_ENVIRONMENT !== 'production') return
    for (const name of ['VITE_SENTRY_DSN', 'VITE_RELEASE'] as const) {
      if (env[name] === undefined) {
        context.addIssue({
          code: 'custom',
          path: [name],
          message: 'is required in a production build',
        })
      }
    }
  })

export type Env = z.infer<typeof schema>

export function parseEnv(source: Record<string, unknown>): Env {
  const result = schema.safeParse(source)
  if (!result.success) {
    const lines = result.error.issues.map((issue) => `  ${issue.path.join('.')}: ${issue.message}`)
    throw new Error(
      `Invalid frontend settings (the VITE_ settings are public and are checked before dev and build):\n${lines.join('\n')}`,
    )
  }
  return result.data
}

export type DemoLogin = { role: 'buyer' | 'organizer'; email: string; password: string }

export function demoLogins(env: Env): DemoLogin[] {
  const pairs = [
    ['buyer', env.VITE_DEMO_BUYER_EMAIL, env.VITE_DEMO_BUYER_PASSWORD],
    ['organizer', env.VITE_DEMO_ORGANIZER_EMAIL, env.VITE_DEMO_ORGANIZER_PASSWORD],
  ] as const
  return pairs.flatMap(([role, email, password]) =>
    email && password ? [{ role, email, password }] : [],
  )
}

// Called first when the app starts (main.tsx). Not run at import, because vite.config.ts imports this file in Node,
// where `import.meta.env` does not exist.
export function readEnv(): Env {
  return parseEnv(import.meta.env)
}
