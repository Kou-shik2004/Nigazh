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

if (problems.length > 0) {
  for (const problem of problems) console.error(problem)
  process.exit(1)
}
console.log('DESIGN.md: no errors, no warnings; tokens.css and the type utilities match it')
