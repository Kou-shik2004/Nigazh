---
version: alpha
name: Nigazh
description: Rows of seats under stage lights. A ticket-booking app in dark and light where the posters carry the colour, with one pink accent, heavy condensed headlines and small typewriter-style data.
colors:
  background: '#121212'
  surface: '#181818'
  surface-raised: '#202020'
  foreground: '#F5F5F5'
  muted-foreground: '#A1A1AA'
  border: '#252525'
  border-input: '#71717A'
  primary: '#FF4F9A'
  primary-foreground: '#14040B'
  destructive: '#FF6A5C'
  destructive-foreground: '#1A0503'
  ring: '#FFFFFF'
  seat-map: '#161616'
  seat-available: '#34C25E'
  seat-selected: '#1A7F37'
  seat-selected-number: '#FFFFFF'
  seat-taken: '#26262A'
  seat-taken-number: '#8F8F98'
typography:
  display:
    fontFamily: Sofia Sans Extra Condensed
    fontSize: 120px
    fontWeight: 800
    lineHeight: 0.88
  display-sm:
    fontFamily: Sofia Sans Extra Condensed
    fontSize: 76px
    fontWeight: 800
    lineHeight: 0.88
  headline-lg:
    fontFamily: Sofia Sans Extra Condensed
    fontSize: 54px
    fontWeight: 800
    lineHeight: 0.9
  headline-md:
    fontFamily: Sofia Sans Extra Condensed
    fontSize: 36px
    fontWeight: 800
    lineHeight: 0.95
  headline-sm:
    fontFamily: Sofia Sans Extra Condensed
    fontSize: 26px
    fontWeight: 800
    lineHeight: 1
  body-md:
    fontFamily: Hanken Grotesk
    fontSize: 16px
    fontWeight: 400
    lineHeight: 1.45
  body-sm:
    fontFamily: Hanken Grotesk
    fontSize: 14px
    fontWeight: 400
    lineHeight: 1.45
  label-lg:
    fontFamily: Hanken Grotesk
    fontSize: 14px
    fontWeight: 600
    lineHeight: 1.4
  label-md:
    fontFamily: JetBrains Mono
    fontSize: 13px
    fontWeight: 500
    lineHeight: 1.4
  label-sm:
    fontFamily: JetBrains Mono
    fontSize: 11px
    fontWeight: 500
    lineHeight: 1.5
rounded:
  none: 0px
  xs: 4px
  sm: 8px
  md: 12px
  lg: 18px
  full: 9999px
spacing:
  xs: 4px
  sm: 8px
  md: 12px
  lg: 16px
  xl: 24px
  2xl: 36px
  3xl: 56px
components:
  page:
    backgroundColor: '{colors.background}'
    textColor: '{colors.foreground}'
    typography: '{typography.body-md}'
  text-muted:
    backgroundColor: '{colors.background}'
    textColor: '{colors.muted-foreground}'
    typography: '{typography.body-sm}'
  text-fact:
    backgroundColor: '{colors.background}'
    textColor: '{colors.muted-foreground}'
    typography: '{typography.label-sm}'
  link:
    backgroundColor: '{colors.background}'
    textColor: '{colors.primary}'
    typography: '{typography.label-lg}'
  button-primary:
    backgroundColor: '{colors.primary}'
    textColor: '{colors.primary-foreground}'
    typography: '{typography.label-lg}'
    rounded: '{rounded.full}'
    height: 44px
    padding: 18px
  button-secondary:
    backgroundColor: '{colors.surface}'
    textColor: '{colors.foreground}'
    typography: '{typography.label-lg}'
    rounded: '{rounded.full}'
    height: 44px
    padding: 18px
  button-destructive:
    backgroundColor: '{colors.destructive}'
    textColor: '{colors.destructive-foreground}'
    typography: '{typography.label-lg}'
    rounded: '{rounded.full}'
    height: 44px
    padding: 18px
  error-text:
    backgroundColor: '{colors.surface}'
    textColor: '{colors.destructive}'
    typography: '{typography.body-sm}'
  field:
    backgroundColor: '{colors.surface}'
    textColor: '{colors.foreground}'
    typography: '{typography.body-md}'
    rounded: '{rounded.full}'
    height: 44px
    padding: 18px
  field-border:
    backgroundColor: '{colors.border-input}'
    height: 1px
  divider:
    backgroundColor: '{colors.border}'
    height: 1px
  focus-ring:
    backgroundColor: '{colors.ring}'
    size: 2px
  card:
    backgroundColor: '{colors.surface}'
    textColor: '{colors.foreground}'
    typography: '{typography.body-md}'
    rounded: '{rounded.lg}'
    padding: 16px
  card-raised:
    backgroundColor: '{colors.surface-raised}'
    textColor: '{colors.foreground}'
    typography: '{typography.body-md}'
    rounded: '{rounded.lg}'
    padding: 16px
  poster-title:
    backgroundColor: '{colors.background}'
    textColor: '{colors.foreground}'
    typography: '{typography.headline-md}'
  date-tab:
    backgroundColor: '{colors.primary}'
    textColor: '{colors.primary-foreground}'
    typography: '{typography.headline-sm}'
    rounded: '{rounded.sm}'
  data:
    backgroundColor: '{colors.background}'
    textColor: '{colors.foreground}'
    typography: '{typography.label-md}'
  seat-available:
    backgroundColor: '{colors.seat-map}'
    textColor: '{colors.seat-available}'
    rounded: '{rounded.xs}'
    size: 18px
  seat-selected:
    backgroundColor: '{colors.seat-selected}'
    textColor: '{colors.seat-selected-number}'
    rounded: '{rounded.xs}'
    size: 18px
  seat-taken:
    backgroundColor: '{colors.seat-taken}'
    textColor: '{colors.seat-taken-number}'
    rounded: '{rounded.xs}'
    size: 18px
---

## Overview

Nigazh (from the Tamil நிகழ்வு, an event) is a place to pick a Show and choose Seats. A recruiter's first look has to
be good, so the site is lively and clean (Koushik, 30 Nov 2026; this replaces the flat, dark-only "Poster wall").

- **Posters are the colour.** The chrome stays quiet: a plain page, hairline edges, one pink accent.
- **One memorable thing.** On the sign-in landing, rows of seat squares light up once: the same squares as the seat map.
- **Things react.** Every control changes on hover, press and keyboard focus.
- **Two themes.** Dark and light, with the system's choice as the default; a switch sits in the header.
- **Data is small and exact.** Dates, prices and Seat places are set in the mono face. Labels and buttons are not.

## Colors

Colours are named by what they do. Pink is the only accent outside the seat map, whose Seats use one green family
(available and selected, as on BookMyShow; Koushik, 4 Dec 2026); red (`destructive`) is for errors and dangerous
actions.
The front matter above is the dark theme; the table gives both, and `npm run design:lint` checks that
`src/styles/app.css` carries the light values and that every pair below passes in both.

| Token                    | Dark      | Light     |
| ------------------------ | --------- | --------- |
| `background`             | `#121212` | `#FAFAFA` |
| `surface`                | `#181818` | `#FFFFFF` |
| `surface-raised`         | `#202020` | `#F1F1F3` |
| `foreground`             | `#F5F5F5` | `#121212` |
| `muted-foreground`       | `#A1A1AA` | `#55555E` |
| `border`                 | `#252525` | `#E4E4E7` |
| `border-input`           | `#71717A` | `#84848E` |
| `primary`                | `#FF4F9A` | `#C01361` |
| `primary-foreground`     | `#14040B` | `#FFFFFF` |
| `destructive`            | `#FF6A5C` | `#C0261B` |
| `destructive-foreground` | `#1A0503` | `#FFFFFF` |
| `ring`                   | `#FFFFFF` | `#121212` |
| `seat-map`               | `#161616` | `#F4F4F5` |
| `seat-available`         | `#34C25E` | `#15803D` |
| `seat-taken`             | `#26262A` | `#E4E4E7` |
| `seat-taken-number`      | `#8F8F98` | `#62626A` |
| `seat-selected`          | `#1A7F37` | `#15803D` |
| `seat-selected-number`   | `#FFFFFF` | `#FFFFFF` |

Text pairs need 4.5:1 (WCAG 2.2, 1.4.3); control edges, the focus ring and Seat shapes need 3:1 (1.4.11). The pairs are
listed in `scripts/design-lint.mjs`, which computes them from the table.

`border` is decoration only and never carries meaning. The edge of a control that is otherwise invisible is
`border-input`.

## Typography

Three families, self-hosted variable fonts from Fontsource (Latin subset, `font-display: swap`, a metric-matched
fallback each).

| Role      | Family                     | Weights  | Used for                                      |
| --------- | -------------------------- | -------- | --------------------------------------------- |
| Headlines | Sofia Sans Extra Condensed | 800      | Page titles, Show names, Block names, totals  |
| Text      | Hanken Grotesk             | 400, 600 | Body text, fields, buttons, links, navigation |
| Data      | JetBrains Mono             | 500      | Dates, prices, Seat numbers, booking codes    |

Body lines stay under 75 characters. Labels are in sentence case; no all-capital labels.

## Layout

- A 4 px base; steps 4, 8, 12, 16, 24, 36, 56 px (`xs` to `3xl`). Page padding 16 px on a phone, 24 px from 900 px; the
  content is at most 1240 px wide.
- The Show list opens with the soonest Show across the top, then a grid of Posters: 2 across on a phone, 4 from 900 px.
- A Poster is always a 3:4 box.
- The seat map page puts the map in the main column and the selection panel in a 320 px column from 900 px; on a phone
  the panel is a bottom sheet.
- Touch targets are at least 44 px tall on a phone.

## Elevation & Depth

Surfaces are told apart by their fill and a hairline edge. Three named effects add depth, and nothing else does:

| Name        | Class         | Used for                                                                   |
| ----------- | ------------- | -------------------------------------------------------------------------- |
| Lift        | `shadow-lift` | A hovered card, a dialog, a menu, a toast, a bottom sheet                  |
| Glow        | `shadow-glow` | The hovered primary button                                                 |
| Stage light | `stage-glow`  | A soft pink light from the top of the landing, the Show page and the queue |

A Show's own Poster, blurred, may sit behind its heading as a backdrop. No other blur or gradient.

## Shapes

Posters and cards are `lg` (18 px), panels inside them `md` (12 px), small chips `sm` (8 px), buttons and fields pills
(`full`), Seats `xs` (4 px).

## Components

Components are built from shadcn/ui on Base UI and styled only through these tokens; a treatment no variant covers
becomes a new variant in `components/ui` (frontend design 9).

### Seat states

| State     | Box         | Fill                  | Number (two digits)              |
| --------- | ----------- | --------------------- | -------------------------------- |
| Available | An outline  | None                  | In `seat-available`              |
| Selected  | A solid box | Solid `seat-selected` | Light, in `seat-selected-number` |
| Taken     | A pale box  | `seat-taken`          | Faded, in `seat-taken-number`    |

No tick and no cross. The three differ by outline against fill and by light against dark, never by hue alone (WCAG
1.4.1). Every number keeps 4.5:1 on its box, the faded one too: faded means grey beside green and white, not
unreadable. Numbers are data, in the mono face. The legend shows the same three boxes: Available, Sold, Selected.
Row letters run down the left of each Block in `muted-foreground`, in the mono face; pinned at the map's left edge,
they sit on a strip of `seat-map` with a `border-input` edge.

### Interaction states

| State     | Look                                                                                                                                                                                        |
| --------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Hover     | Only where the device can hover. A primary button brightens, lifts 2 px and glows; a secondary button takes `surface-raised` and a `foreground` edge; a card lifts and its Poster zooms 4%. |
| Focus     | The ring: 2 px `ring`, 2 px gap, on every control.                                                                                                                                          |
| Pressed   | The control shrinks to 97%.                                                                                                                                                                 |
| Disabled  | Out of the tab order; a primary button turns neutral (`surface-raised`, muted text), others drop to 50%. A control disabled for a reason says why beside it.                                |
| Dangerous | The button that asks is outlined in `destructive`; solid red is only the confirming button in the dialog.                                                                                   |
| Loading   | Full opacity, marked busy, a spinner before the label.                                                                                                                                      |

Every control shows the pointer cursor.

### Motion

- Motion answers an action, with one exception: the landing's seat rows light up once.
- 150 ms for hover and press, 250 ms for a Poster's zoom; easing `cubic-bezier(0.2, 0, 0, 1)`.
- No fade-in on page sections.
- Under `prefers-reduced-motion: reduce` every transition and animation is off.

## Do's and Don'ts

- Do keep one primary action on a screen.
- Do set dates, prices and Seat numbers in the mono face; set Show names and titles in the condensed face.
- Do check both themes for every screen.
- Do take every text from `strings.ts` and every icon from Phosphor.
- Don't add a second accent (the seat map's green family is the one exception), or use `destructive` for decoration.
- Don't use glass, emoji as icons, three identical icon cards, all-capital labels or fade-in on every section.
- Don't use a colour, font size or spacing value that is not in this file.
