// One step of the step run: RATE Buyers arriving a second, each opening the sale Show's page and
// seat map. `steps.sh` climbs the rates.
import { arrive, thresholds, warmedUp } from './lib/journey.js'

const RATE = Number(__ENV.RATE || 17)

export const options = {
  discardResponseBodies: true,
  summaryTrendStats: ['med', 'p(95)', 'p(99)', 'max'],
  scenarios: warmedUp('step', RATE, 'buyer'),
  thresholds: thresholds({ show: [300, 1000], 'seat-map': [300, 1000], unknown: [300, 1000] }),
}

export function buyer() {
  arrive()
}
