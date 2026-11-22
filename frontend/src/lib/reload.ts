// Reloads the page. A module of its own so a test can replace it: a reload in a test page would end the test run.
export function reloadPage(): void {
  window.location.reload()
}
