import { DesktopIcon } from '@phosphor-icons/react/dist/csr/Desktop'
import { MoonIcon } from '@phosphor-icons/react/dist/csr/Moon'
import { SunIcon } from '@phosphor-icons/react/dist/csr/Sun'
import { useId } from 'react'

import { useThemeStore } from '@/lib/theme'
import { strings } from '@/strings'

const choices = [
  { value: 'light', Icon: SunIcon },
  { value: 'dark', Icon: MoonIcon },
  { value: 'system', Icon: DesktopIcon },
] as const

// The header's theme switch: three native radio buttons drawn as icons, so the keys and the names are the browser's
// own. A menu component would add 17 kB to the first page's JavaScript (measured 30 Nov).
export function ThemeSwitch() {
  const choice = useThemeStore((state) => state.choice)
  const choose = useThemeStore((state) => state.choose)
  const name = useId()
  return (
    <fieldset
      aria-label={strings.theme.label}
      className="flex rounded-full border border-border bg-surface p-0.5"
    >
      {choices.map(({ value, Icon }) => (
        <label
          key={value}
          title={strings.theme.choices[value]}
          className="flex size-9 cursor-pointer items-center justify-center rounded-full text-muted-foreground transition-colors hover:text-foreground has-checked:bg-surface-raised has-checked:text-foreground has-focus-visible:outline-2 has-focus-visible:outline-ring has-focus-visible:outline-solid"
        >
          <input
            type="radio"
            name={name}
            value={value}
            checked={choice === value}
            onChange={() => choose(value)}
            aria-label={strings.theme.choices[value]}
            className="sr-only"
          />
          <Icon className="size-4" aria-hidden="true" />
        </label>
      ))}
    </fieldset>
  )
}
