// Checks DESIGN.md and that the code still says what it says (frontend design 9).
// 1. The DESIGN.md lint, failing on warnings as well as errors. The tool's own exit code reflects errors only, and its
//    warnings include the WCAG contrast check on component colours.
// 2. src/styles/tokens.css is the tool's export of DESIGN.md, byte for byte.
// 3. Every type style has a `type-*` utility in src/styles/app.css with DESIGN.md's line height: the export leaves the
//    line height out, so app.css carries it by hand.
import { spawnSync } from 'node:child_process'
import { readFileSync } from 'node:fs'

const problems = []

const lint = spawnSync('design.md', ['lint', 'DESIGN.md', '--format', 'json'], { encoding: 'utf8' })
const { findings, summary } = JSON.parse(lint.stdout)
for (const finding of findings) {
  if (finding.severity !== 'info') {
    problems.push(`${finding.severity} ${finding.rule} ${finding.path ?? ''}: ${finding.message}`)
  }
}
if (lint.status !== 0 || summary.errors > 0 || summary.warnings > 0) {
  problems.push('DESIGN.md does not pass its lint')
}

const exported = spawnSync('design.md', ['export', '--format', 'css-tailwind', 'DESIGN.md'], {
  encoding: 'utf8',
})
if (exported.stdout !== readFileSync('src/styles/tokens.css', 'utf8')) {
  problems.push('src/styles/tokens.css is not the export of DESIGN.md: run `npm run design:tokens`')
}

const design = readFileSync('DESIGN.md', 'utf8')
const appCss = readFileSync('src/styles/app.css', 'utf8')
const typography = design.match(/^typography:\n((?: {2,}.*\n)+)/m)?.[1] ?? ''
const styles = [...typography.matchAll(/^ {2}([\w-]+):\n((?: {4}.*\n)+)/gm)]
if (styles.length === 0) {
  problems.push('no type styles found in DESIGN.md (the check could not read its front matter)')
}
for (const [, name, body] of styles) {
  const lineHeight = body?.match(/lineHeight: ([\d.]+)/)?.[1]
  const utility = appCss.match(new RegExp(`@utility type-${name} \\{([^}]*)\\}`))?.[1]
  if (!utility) {
    problems.push(`src/styles/app.css has no @utility type-${name} for the type style ${name}`)
  } else if (!utility.includes(`line-height: ${lineHeight};`)) {
    problems.push(
      `type-${name} in src/styles/app.css does not have the line height ${lineHeight} of DESIGN.md`,
    )
  }
}

// 4. The light theme: app.css carries the values of DESIGN.md's colour table, whose dark column is the front matter.
// 5. Contrast in both themes (WCAG 2.2: 4.5:1 for text, 3:1 for edges, the focus ring and Seat shapes).
const front = Object.fromEntries(
  [...design.matchAll(/^ {2}([\w-]+): '(#[0-9A-Fa-f]{6})'$/gm)].map(([, name, value]) => [
    name,
    value,
  ]),
)
const rows = [
  ...design.matchAll(/^\| `([\w-]+)` +\| `(#[0-9A-Fa-f]{6})` +\| `(#[0-9A-Fa-f]{6})` +\|/gm),
]
const lightBlock = appCss.match(/:root\[data-theme='light'\] \{([^}]*)\}/)?.[1] ?? ''
const dark = {}
const light = {}
for (const [, name, darkValue, lightValue] of rows) {
  dark[name] = darkValue
  light[name] = lightValue
  if (front[name] && front[name].toLowerCase() !== darkValue.toLowerCase()) {
    problems.push(`the dark ${name} of the colour table is not the front matter's`)
  }
  if (!lightBlock.includes(`--color-${name}: ${lightValue.toLowerCase()};`)) {
    problems.push(`src/styles/app.css does not set the light ${name} to ${lightValue}`)
  }
}

const pairs = [
  [
    4.5,
    ['foreground', 'muted-foreground', 'primary', 'destructive'],
    ['background', 'surface', 'surface-raised'],
  ],
  [4.5, ['primary-foreground'], ['primary']],
  [4.5, ['destructive-foreground'], ['destructive']],
  [4.5, ['foreground', 'muted-foreground', 'seat-available'], ['seat-map']],
  [4.5, ['seat-selected-number'], ['seat-selected']],
  [4.5, ['seat-taken-number'], ['seat-taken']],
  [3, ['border-input', 'ring'], ['background', 'surface']],
  [3, ['seat-selected'], ['seat-map']],
]
const luminance = (hex) => {
  const [r, g, b] = [1, 3, 5].map((at) => {
    const part = Number.parseInt(hex.slice(at, at + 2), 16) / 255
    return part <= 0.04045 ? part / 12.92 : ((part + 0.055) / 1.055) ** 2.4
  })
  return 0.2126 * r + 0.7152 * g + 0.0722 * b
}
for (const [theme, colours] of Object.entries({ dark, light })) {
  for (const [needed, fronts, backs] of pairs) {
    for (const fore of fronts) {
      for (const back of backs) {
        if (!colours[fore] || !colours[back]) {
          problems.push(`the colour table has no ${fore} or ${back}`)
          continue
        }
        const [high, low] = [luminance(colours[fore]), luminance(colours[back])].toSorted(
          (a, b) => b - a,
        )
        const ratio = (high + 0.05) / (low + 0.05)
        if (ratio < needed) {
          problems.push(
            `${theme}: ${fore} on ${back} is ${ratio.toFixed(2)}:1, needs ${String(needed)}:1`,
          )
        }
      }
    }
  }
}

if (problems.length > 0) {
  for (const problem of problems) console.error(problem)
  process.exit(1)
}
console.log(
  'DESIGN.md: no errors, no warnings; tokens.css, the type utilities and the light theme match it; contrast passes',
)
