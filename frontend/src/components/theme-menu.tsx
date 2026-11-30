import { Menu } from '@base-ui/react/menu'
import { CheckIcon } from '@phosphor-icons/react/dist/csr/Check'
import { DesktopIcon } from '@phosphor-icons/react/dist/csr/Desktop'
import { MoonIcon } from '@phosphor-icons/react/dist/csr/Moon'
import { SunIcon } from '@phosphor-icons/react/dist/csr/Sun'

import { Button } from '@/components/ui/button'
import { type ThemeChoice, useThemeStore } from '@/lib/theme'
import { strings } from '@/strings'

const choices = [
  { value: 'light', Icon: SunIcon },
  { value: 'dark', Icon: MoonIcon },
  { value: 'system', Icon: DesktopIcon },
] as const

// The header's theme switch. Base UI's menu owns the keys and the focus.
export function ThemeMenu() {
  const choice = useThemeStore((state) => state.choice)
  const theme = useThemeStore((state) => state.theme)
  const choose = useThemeStore((state) => state.choose)
  const Current = theme === 'dark' ? MoonIcon : SunIcon
  return (
    <Menu.Root>
      <Menu.Trigger
        render={<Button variant="ghost" size="icon" aria-label={strings.theme.label} />}
      >
        <Current className="size-5" aria-hidden="true" />
      </Menu.Trigger>
      <Menu.Portal>
        <Menu.Positioner side="bottom" align="end" sideOffset={8} className="z-50">
          <Menu.Popup className="w-44 rounded-md border border-border bg-surface p-xs shadow-lift">
            <Menu.RadioGroup value={choice} onValueChange={(value: ThemeChoice) => choose(value)}>
              {choices.map(({ value, Icon }) => (
                <Menu.RadioItem
                  key={value}
                  value={value}
                  closeOnClick
                  className="flex h-11 items-center gap-sm rounded-sm px-md type-label-lg data-highlighted:bg-surface-raised"
                >
                  <Icon className="size-4" aria-hidden="true" />
                  {strings.theme.choices[value]}
                  <Menu.RadioItemIndicator className="ml-auto">
                    <CheckIcon className="size-4 text-primary" aria-hidden="true" />
                  </Menu.RadioItemIndicator>
                </Menu.RadioItem>
              ))}
            </Menu.RadioGroup>
          </Menu.Popup>
        </Menu.Positioner>
      </Menu.Portal>
    </Menu.Root>
  )
}
