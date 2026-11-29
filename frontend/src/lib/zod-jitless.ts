import { z } from 'zod'

// The page's Content-Security-Policy has no `unsafe-eval` (frontend design 7, E9). Zod 4 builds a faster object parser with
// `new Function` and first tries one to see whether it may; a strict policy reports that try as a violation, even though
// Zod catches the error (in production those reports go to Sentry). `jitless` turns the faster parser and the try off. It
// has to be set before the first schema is built, so `main.tsx` imports this file first, and the build puts it into
// Zod's own chunk (`vite.config.ts`).
z.config({ jitless: true })
