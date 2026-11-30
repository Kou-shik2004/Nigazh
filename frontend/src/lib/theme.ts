import { create } from 'zustand'

// Light, dark or the system's choice (DESIGN.md, Colors). `public/theme.js` sets `data-theme` before the first paint;
// this keeps it right afterwards. Only a choice other than the system's is stored: no personal data.
export type Theme = 'light' | 'dark'
export type ThemeChoice = Theme | 'system'

const KEY = 'theme'
const systemLight = window.matchMedia('(prefers-color-scheme: light)')

function readChoice(): ThemeChoice {
  try {
    const saved = localStorage.getItem(KEY)
    return saved === 'light' || saved === 'dark' ? saved : 'system'
  } catch {
    // Storage is blocked (a private window of some browsers): the system's choice.
    return 'system'
  }
}

function saveChoice(choice: ThemeChoice) {
  try {
    if (choice === 'system') localStorage.removeItem(KEY)
    else localStorage.setItem(KEY, choice)
  } catch {
    // Storage is blocked: the choice lasts until the page is closed.
  }
}

function apply(choice: ThemeChoice): Theme {
  const theme = choice === 'system' ? (systemLight.matches ? 'light' : 'dark') : choice
  document.documentElement.dataset.theme = theme
  return theme
}

export const useThemeStore = create<{
  choice: ThemeChoice
  theme: Theme
  choose: (choice: ThemeChoice) => void
}>((set) => ({
  choice: readChoice(),
  theme: apply(readChoice()),
  choose: (choice) => {
    saveChoice(choice)
    set({ choice, theme: apply(choice) })
  },
}))

systemLight.addEventListener('change', () => {
  const { choice } = useThemeStore.getState()
  useThemeStore.setState({ theme: apply(choice) })
})

export const currentTheme = () => useThemeStore.getState().theme
