---
version: alpha
name: Rowlight
description: A dark ticket-booking app where the posters do the talking. Ink-black page, one hot-pink accent, heavy condensed headlines and small typewriter-style facts.
colors:
  background: '#0C0D10'
  surface: '#15161B'
  surface-raised: '#1F2128'
  foreground: '#F4F4F5'
  muted-foreground: '#A4A6B1'
  border: '#2A2C35'
  border-input: '#7A7D8C'
  primary: '#FF4F9A'
  primary-foreground: '#14040B'
  destructive: '#FF6A5C'
  destructive-foreground: '#1A0503'
  ring: '#FFFFFF'
  seat-map: '#101116'
  seat-available: '#8E91A0'
  seat-selected: '{colors.primary}'
  seat-selected-mark: '{colors.primary-foreground}'
  seat-taken: '#1A1C22'
  seat-taken-mark: '#8A8D9B'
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
  sm: 2px
  md: 4px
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
    typography: '{typography.label-md}'
    rounded: '{rounded.full}'
    height: 44px
    padding: 18px
  button-secondary:
    backgroundColor: '{colors.surface}'
    textColor: '{colors.foreground}'
    typography: '{typography.label-md}'
    rounded: '{rounded.full}'
    height: 44px
    padding: 18px
  button-destructive:
    backgroundColor: '{colors.destructive}'
    textColor: '{colors.destructive-foreground}'
    typography: '{typography.label-md}'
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
    rounded: '{rounded.sm}'
    padding: 16px
  card-raised:
    backgroundColor: '{colors.surface-raised}'
    textColor: '{colors.foreground}'
    typography: '{typography.body-md}'
    rounded: '{rounded.sm}'
    padding: 16px
  poster-title:
    backgroundColor: '{colors.background}'
    textColor: '{colors.foreground}'
    typography: '{typography.headline-md}'
  date-tab:
    backgroundColor: '{colors.primary}'
    textColor: '{colors.primary-foreground}'
    typography: '{typography.headline-sm}'
    rounded: '{rounded.none}'
  seat-available:
    backgroundColor: '{colors.seat-map}'
    textColor: '{colors.seat-available}'
    rounded: '{rounded.md}'
    size: 18px
  seat-selected:
    backgroundColor: '{colors.seat-selected}'
    textColor: '{colors.seat-selected-mark}'
    rounded: '{rounded.md}'
    size: 18px
  seat-taken:
    backgroundColor: '{colors.seat-taken}'
    textColor: '{colors.seat-taken-mark}'
    rounded: '{rounded.md}'
    size: 18px
---

## Overview

Rowlight is a place to pick a Show and choose Seats. The look is called **Poster wall** (picked by Koushik on 22 Nov
2026 from three dark directions rendered for the Show list and the seat map page). The posters carry the colour and
the personality; the chrome around them stays quiet: an ink-black page, one hot-pink accent, heavy condensed
headlines, and small typewriter-style facts for dates, venues and prices.

- **Dark only.** There is no light theme. Koushik prefers dark, and a second theme doubles every check. A light theme
  is a separate decision with its own tokens.
- **One accent, hot pink.** It marks the one thing to do on a screen, a date, and a chosen Seat. Nothing else is pink.
- **Posters are the colour.** A Poster is the Organizer's own picture and may use any colour; nothing else on the page
  competes with it.
- **Facts are small and exact.** A date, a venue, a price and a Seat's place are set in the mono face, so they read as
  data and not as headlines.

## Colors

Colours are named by what they do, never by how they look. Pink is the only accent; red (`destructive`) is a status
colour for errors and dangerous actions and does not count as a second accent.

| Token                    | Value                            | Job                                                                                |
| ------------------------ | -------------------------------- | ---------------------------------------------------------------------------------- |
| `background`             | `#0C0D10`                        | The page                                                                           |
| `surface`                | `#15161B`                        | Panels, cards, form fields, the selection panel                                    |
| `surface-raised`         | `#1F2128`                        | A surface that is hovered or sits above another surface                            |
| `foreground`             | `#F4F4F5`                        | Text and icons                                                                     |
| `muted-foreground`       | `#A4A6B1`                        | Supporting text: venues, hints, labels                                             |
| `border`                 | `#2A2C35`                        | Dividers and card edges. Decoration only: it never carries meaning alone           |
| `border-input`           | `#7A7D8C`                        | The edge of a form field or a control that is otherwise invisible                  |
| `primary`                | `#FF4F9A`                        | The one main action on a screen, a date tab, links, the Stage bar, a selected Seat |
| `primary-foreground`     | `#14040B`                        | Text and icons on `primary`                                                        |
| `destructive`            | `#FF6A5C`                        | Errors and dangerous actions                                                       |
| `destructive-foreground` | `#1A0503`                        | Text on `destructive`                                                              |
| `ring`                   | `#FFFFFF`                        | The focus ring, drawn 2 px wide with a 2 px gap                                    |
| `seat-map`               | `#101116`                        | The ground the Seat map is drawn on                                                |
| `seat-available`         | `#8E91A0`                        | The outline of an available Seat                                                   |
| `seat-selected`          | `#FF4F9A` (`primary`)            | The fill of a Seat the Buyer has chosen                                            |
| `seat-selected-mark`     | `#14040B` (`primary-foreground`) | The tick on a chosen Seat                                                          |
| `seat-taken`             | `#1A1C22`                        | The fill of a Seat that is reserved or booked                                      |
| `seat-taken-mark`        | `#8A8D9B`                        | The cross on a taken Seat                                                          |

### Contrast, worked out outside the app (WCAG 2.2 formula)

Text needs 4.5:1 (1.4.3). Shapes that carry meaning and the edges of controls need 3:1 (1.4.11). The ratios are
calculated from the hex values above with a scratch script; the app does not compute them.

| Pair                                      | Ratio   | Needs                                              |
| ----------------------------------------- | ------- | -------------------------------------------------- |
| `foreground` on `background`              | 17.68:1 | 4.5:1                                              |
| `foreground` on `surface`                 | 16.44:1 | 4.5:1                                              |
| `foreground` on `surface-raised`          | 14.62:1 | 4.5:1                                              |
| `muted-foreground` on `background`        | 8.02:1  | 4.5:1                                              |
| `muted-foreground` on `surface`           | 7.46:1  | 4.5:1                                              |
| `muted-foreground` on `surface-raised`    | 6.63:1  | 4.5:1                                              |
| `primary` text on `background`            | 6.33:1  | 4.5:1                                              |
| `primary` text on `surface`               | 5.88:1  | 4.5:1                                              |
| `primary-foreground` on `primary`         | 6.50:1  | 4.5:1                                              |
| `destructive` text on `background`        | 6.91:1  | 4.5:1                                              |
| `destructive` text on `surface`           | 6.42:1  | 4.5:1                                              |
| `destructive-foreground` on `destructive` | 7.00:1  | 4.5:1                                              |
| `border-input` on `background`            | 4.76:1  | 3:1                                                |
| `border-input` on `surface`               | 4.42:1  | 3:1                                                |
| `ring` on `background`                    | 19.43:1 | 3:1                                                |
| `ring` on `surface`                       | 18.06:1 | 3:1                                                |
| `ring` on `primary`                       | 3.07:1  | 3:1                                                |
| `seat-available` outline on `seat-map`    | 6.02:1  | 3:1                                                |
| `seat-selected` fill on `seat-map`        | 6.14:1  | 3:1                                                |
| `seat-selected-mark` on `seat-selected`   | 6.50:1  | 3:1                                                |
| `seat-taken-mark` on `seat-taken`         | 5.16:1  | 3:1 (held to 4.5:1 so the lint's own check passes) |

The focus ring is drawn with a 2 px gap, so on a `primary` button it sits against the page (19.43:1), not against the
pink (3.07:1).

## Typography

Three families, all self-hosted variable fonts from Fontsource (Latin subset, `font-display: swap`, a metric-matched
fallback for each so nothing jumps when they arrive).

| Role      | Family                     | Weights  | Used for                                                      |
| --------- | -------------------------- | -------- | ------------------------------------------------------------- |
| Headlines | Sofia Sans Extra Condensed | 800      | Page titles, Show names, Block names, the date tab, the total |
| Text      | Hanken Grotesk             | 400, 600 | Body text, form fields, Seat descriptions                     |
| Facts     | JetBrains Mono             | 500      | Dates, venues, prices, Seat prices, button labels, the legend |

The scale (tokens above): `display` 120 px for the Show list title on desktop, `display-sm` 76 px for the same title on
a phone and the Show page title on desktop, `headline-lg` 54 px (Show page title on a phone), `headline-md` 36 px (Show
name on a card), `headline-sm` 26 px (panel titles, the date tab), `body-md` 16 px, `body-sm` 14 px, `label-lg` 14 px
(links), `label-md` 13 px (buttons, price), `label-sm` 11 px (small facts and field labels). Body text lines stay under
75 characters. Labels are written in sentence case; there are no all-capital labels.

## Layout

- A 4 px base. Steps: 4, 8, 12, 16, 24, 36, 56 px (`xs` to `3xl`). Page padding is 16 px on a phone and 24 px from 900
  px up; the content is at most 1240 px wide.
- The Show list is a grid of Posters: 2 across on a phone, 4 across from 900 px. A Poster is always a 3:4 box. The
  date sits on the Poster's top-left corner as a tab; the Show name, a mono line for venue and city, and the price
  sit under it.
- The seat map page puts the map in the main column and the selection panel in a 340 px column on the right from 900
  px. On a phone the panel is a bottom sheet that rests as a summary (Seat count, total, Continue) and opens to the
  list of chosen Seats.
- Touch targets are at least 44 px tall on a phone (WCAG 2.5.8 asks for 24 px; 44 px is the comfortable size).

## Elevation & Depth

The page is flat. Depth comes from the three surface colours, not from shadows. The one exception is the bottom sheet
on a phone, which casts a soft shadow upward (`0 -10px 30px` at 50% black) so it reads as sitting above the map.
There is no glass, blur or gradient.

## Shapes

Posters and cards have sharp corners (`sm`, 2 px) because a poster is a printed rectangle. Buttons and form fields are
pills (`full`). Seats are rounded squares (`md`, 4 px). A Poster is never rounded more than `sm`.

## Components

Components are built from shadcn/ui on Base UI and styled only through the tokens above; a treatment no variant covers
becomes a new variant (frontend design 9).

### Seat states

The three states differ by shape and fill, never by colour alone (WCAG 1.4.1):

| State     | Shape                | Fill                            | Mark                                  |
| --------- | -------------------- | ------------------------------- | ------------------------------------- |
| Available | Empty rounded square | None (`seat-map` shows through) | A 1.75 px outline in `seat-available` |
| Selected  | Rounded square       | Solid `seat-selected`           | A tick in `seat-selected-mark`        |
| Taken     | Rounded square       | Dark `seat-taken`               | A cross in `seat-taken-mark`          |

The legend under the map shows all three. The Stage is a solid `primary` bar labelled "Stage".

### Interaction states

Written down in 04-03, after the first build showed the design was silent on them. No new colour: each state is a
treatment of the colours above.

| State    | Look                                                                                                                                                                                                                         |
| -------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Hover    | Only on devices that can hover. A `primary` or `destructive` button is drawn at 85% of its fill (label contrast 4.95:1 and 5.31:1, measured on the page). A `secondary` button takes `surface-raised`. A link is underlined. |
| Focus    | The ring: 2 px `ring`, 2 px gap, on every control.                                                                                                                                                                           |
| Pressed  | The control moves down 1 px.                                                                                                                                                                                                 |
| Disabled | 50% opacity, out of the tab order. A control disabled for a reason stays in the tab order and says the reason in text beside it.                                                                                             |
| Loading  | Full opacity, so the label can be read; stays in the tab order, marked busy; a spinner before the label.                                                                                                                     |

Three values the rules above do not cover, kept on purpose: button and field padding is 18 px, the one value off the
spacing scale (the `components` list says so); the date tab is set in the condensed face, not the mono face, because it
is a headline on the Poster; a tooltip fades in over 120 ms, the same as a hover.

### Motion

- Motion answers an action: a hover, a press, a sheet opening. Nothing animates by itself, and sections do not fade
  in.
- Durations: 120 ms for hover and press, 200 ms for a Poster's image zooming 4% on hover, 160 ms for the bottom sheet.
  Easing is `cubic-bezier(0.2, 0, 0, 1)`.
- Hover styles apply only on devices that can hover (`@media (hover: hover)`).
- Under `prefers-reduced-motion: reduce` every transition and animation is off (duration 0).

## Do's and Don'ts

- Do use `primary` once per screen for the main action, and for dates, links, the Stage bar and chosen Seats only.
- Do set every date, venue, price and Seat place in the mono face; set Show names and titles in the condensed face.
- Do tell Seat states apart by shape and fill as well as colour.
- Do keep a Poster in a 3:4 box with `object-fit: cover`.
- Do take every text from `strings.ts` and every icon from Phosphor.
- Do keep a visible focus ring on every control (2 px `ring`, 2 px gap).
- Don't add a second accent colour, or use `destructive` for decoration.
- Don't use gradients, glass, blur, emoji as icons, three identical icon cards, all-capital labels or fade-in on every
  section.
- Don't round a Poster more than 2 px, or put a shadow on a card.
- Don't use a colour value, a font size or a spacing value that is not in this file.
