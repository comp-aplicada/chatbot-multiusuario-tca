import { ComputerIcon, Moon02Icon, Sun03Icon } from '@hugeicons/core-free-icons'
import { HugeiconsIcon } from '@hugeicons/react'
import { Button } from '@/components/ui/button.tsx'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip.tsx'
import { type ThemePreference, nextPreference, setThemePreference, useTheme } from '@/theme/theme.ts'

const THEME_LABELS: Record<ThemePreference, string> = {
  light: 'Tema claro',
  dark: 'Tema escuro',
  system: 'Tema do sistema',
}

const THEME_ICONS = {
  light: Sun03Icon,
  dark: Moon02Icon,
  system: ComputerIcon,
} as const

export function ThemeToggle({ className }: { className?: string }) {
  const { preference } = useTheme()
  const next = nextPreference(preference)
  const label = `${THEME_LABELS[preference]}. Mudar para ${THEME_LABELS[next].toLowerCase()}`

  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <Button
          variant="ghost"
          size="icon"
          className={className}
          aria-label={label}
          onClick={() => setThemePreference(next)}
        >
          <HugeiconsIcon icon={THEME_ICONS[preference]} strokeWidth={2} />
        </Button>
      </TooltipTrigger>
      <TooltipContent>{label}</TooltipContent>
    </Tooltip>
  )
}
