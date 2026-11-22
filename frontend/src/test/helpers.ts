// A test that needs an element fails with a clear message when the page has none, instead of a non-null assertion.
export function must<T>(value: T | null | undefined): T {
  if (value == null) throw new Error('the page has no such element')
  return value
}

// The computed values of some CSS properties of an element, as the browser reports them.
export function style(element: Element, ...properties: string[]) {
  const computed = getComputedStyle(element)
  return Object.fromEntries(properties.map((name) => [name, computed.getPropertyValue(name)]))
}
