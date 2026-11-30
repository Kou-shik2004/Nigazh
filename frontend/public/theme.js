// Runs before the first paint (index.html): the saved choice, else the system's. `src/lib/theme.ts` keeps it up to date.
;(function () {
  var saved = null
  try {
    saved = localStorage.getItem('theme')
  } catch {
    // Storage is blocked: the system's choice.
  }
  var light = window.matchMedia('(prefers-color-scheme: light)').matches
  document.documentElement.dataset.theme =
    saved === 'light' || saved === 'dark' ? saved : light ? 'light' : 'dark'
})()
