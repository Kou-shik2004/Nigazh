// Runs the DESIGN.md lint and fails on warnings as well as errors. The tool's own exit code reflects errors only, and
// its warnings include the WCAG contrast check on component colours (frontend design 9).
import { spawnSync } from 'node:child_process'

const run = spawnSync('design.md', ['lint', 'DESIGN.md', '--format', 'json'], { encoding: 'utf8' })
const { findings, summary } = JSON.parse(run.stdout)

for (const finding of findings) {
  if (finding.severity !== 'info') {
    console.error(`${finding.severity} ${finding.rule} ${finding.path ?? ''}: ${finding.message}`)
  }
}
if (run.status !== 0 || summary.errors > 0 || summary.warnings > 0) {
  process.exit(1)
}
console.log('DESIGN.md: no errors, no warnings')
