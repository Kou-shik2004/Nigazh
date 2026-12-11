import { describe, expect, it } from 'vitest'

import { safeReturnPath } from '@/lib/return-path'

// Standard 04, Redirect targets; D16: the page to return to after sign-in is used only when it is a path of this site.
// The browser reads a URL more loosely than the rule says: it removes tab, CR and LF anywhere in it and treats `\` like
// `/`, so `/\t/evil.com` and `/\evil.com` both mean `//evil.com`.
describe('safeReturnPath', () => {
  it.each([
    '/',
    '/shows',
    '/shows/42',
    '/shows/42?tab=past&page=2',
    '/shows/42#seats',
    '/bookings/abc?next=%2F%2Fnot-a-host',
    // Two slashes later in the path are only part of the path.
    '/a//b',
    '/dev/components',
  ])('returns %j as it is', (path) => {
    expect(safeReturnPath(path)).toBe(path)
  })

  it.each([
    ['a protocol-relative URL', '//evil.com'],
    ['only two slashes', '//'],
    ['three slashes', '///evil.com'],
    ['an https URL', 'https://evil.com/shows'],
    ['an http URL', 'http://evil.com'],
    ['a host with no scheme', 'evil.com/shows'],
    ['a path with no first slash', 'shows'],
    ['an empty string', ''],
    ['a leading space', ' /shows'],
    ['a backslash after the slash', '/\\evil.com'],
    ['two backslashes', '\\\\evil.com'],
    ['a backslash between slashes', '/\\/evil.com'],
    ['a tab between slashes, which the browser removes', '/\t/evil.com'],
    ['a line feed between slashes, which the browser removes', '/\n/evil.com'],
    ['a carriage return between slashes, which the browser removes', '/\r/evil.com'],
    ['a tab after the first slash', '/\tevil.com'],
    ['a javascript URL', 'javascript:alert(1)'],
    ['a data URL', 'data:text/html,hello'],
    ['slashes written as %2F', '%2F%2Fevil.com'],
  ])('returns the home page for %s', (_name, value) => {
    expect(safeReturnPath(value)).toBe('/')
  })

  // Search params arrive as whatever the address holds: a list when `redirect_url` is given twice, a number, nothing.
  it.each([
    ['nothing', undefined],
    ['null', null],
    ['a number', 42],
    ['a list', ['/shows']],
    ['an object', { path: '/shows' }],
  ])('returns the home page for %s', (_name, value) => {
    expect(safeReturnPath(value)).toBe('/')
  })
})
