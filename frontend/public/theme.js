// Runs before the first paint (index.html): the saved choice, else the system's. The app's theme module keeps it up to date.
// (This file ships as written: a source path in it fails the build check.)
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
