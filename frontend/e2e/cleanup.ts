import { test as teardown } from '@playwright/test'

import { removeTestShow, resetRateLimits } from './fixture'

teardown('remove the Show', () => {
  removeTestShow()
  resetRateLimits()
})
