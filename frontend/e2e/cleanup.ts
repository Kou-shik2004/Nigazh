import { test as teardown } from '@playwright/test'

import { removeTestShow } from './fixture'

teardown('remove the Show', () => {
  removeTestShow()
})
