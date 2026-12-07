# Three self-hosted fonts, each with a measured fallback face, and no rupee sign in any of them

Status: accepted on 22 Nov 2026.

## Context

The design uses three font families: Sofia Sans Extra Condensed (headlines, weight 800), Hanken Grotesk (text) and
JetBrains Mono (dates, venues, prices). A font server would have to be allowed in the security policy, and a page whose
text changes width when the real font arrives moves under the reader.

## Decision

The fonts are Fontsource's variable files, Latin subset, served from the app itself. Our own `@font-face` rules in
[`frontend/src/styles/fonts.css`](../../frontend/src/styles/fonts.css) name the families as the design does
(Fontsource's own CSS lists every script under another family name).

Each family has a fallback face: a local font (Arial, or Courier New for the mono) scaled with `size-adjust` and lined
up with `ascent-override` and `descent-override`, so the page does not move when the real font arrives. The numbers
are measured: real text widths in Chromium at the weights used (Sofia at 800 is 0.678 of Arial, Hanken is 1.008,
JetBrains Mono is 1.000 of Courier New), and each font's own ascent and descent.

## Options considered

- fontaine, the build plugin made for this: tried and dropped. It wrote five duplicate fallback faces for Sofia with a
  `size-adjust` of 98.7% (for a font 0.68 times as wide as Arial), and it never used them, because our families are
  set through CSS variables and it rewrites literal `font-family` values only.
- The Capsize formula from regular-weight metrics alone: wrong for a headline at weight 800.
- A fourth font that has the rupee sign: not done (see below).

## Consequences

None of the three fonts has the rupee sign `₹` (U+20B9): it is in none of the 15 subset files, and Fontsource's
`latin-ext` range names it with no glyph behind it. The browser draws `₹` from the system font. The fallback faces
leave U+20B9 out of their `unicode-range`, so the sign is the plain system font at normal size, not a scaled copy. A
price therefore shows one glyph from another font; a fourth font would fix that at the cost of a file and a design
choice.

The numbers must be measured again when a font or a weight changes. A browser test
([`frontend/src/dev/fonts.browser.test.tsx`](../../frontend/src/dev/fonts.browser.test.tsx)) holds the font files back
at the network and fails if the page shifts by 0.01 or more. Measured once: 0.0029 with the fallback faces, 0.0439
without.
