// The page a person is sent back to after signing in (standard 04, Redirect targets; D16). It comes from the address
// bar (`/sign-in?redirect_url=...`), so anyone can write it: it is used only when it is a path of this site.
//
// The rule is "starts with `/` and not `//`". A browser reads a URL more loosely than that: it removes tab, carriage
// return and line feed anywhere in it and treats `\` as `/`, so `/\t/evil.com` and `/\evil.com` both mean `//evil.com`.
// A value with any of them is refused, and so is anything that is not a string (a list, when `redirect` is given twice).
export function safeReturnPath(value: unknown): string {
  const isPathOfThisSite =
    typeof value === 'string' &&
    value.startsWith('/') &&
    !value.startsWith('//') &&
    !/[\\\t\r\n]/.test(value)
  return isPathOfThisSite ? value : '/'
}
