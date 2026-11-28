import { Image01Icon } from '@hugeicons/core-free-icons'
import { HugeiconsIcon } from '@hugeicons/react'
import { useRef } from 'react'
import { Avatar, AvatarFallback, AvatarImage } from '@/components/ui/avatar.tsx'
import { Button } from '@/components/ui/button.tsx'
import { Input } from '@/components/ui/input.tsx'
import { AVATAR_ACCEPT } from '@/lib/validation.ts'

interface AvatarPickerProps {
  previewUrl: string | null
  fallback: string
  onPick: (file: File) => void
  onClear?: () => void
  disabled?: boolean
  label?: string
}

export function AvatarPicker({ previewUrl, fallback, onPick, onClear, disabled = false, label = 'Escolher foto' }: AvatarPickerProps) {
  const inputRef = useRef<HTMLInputElement>(null)

  return (
    <div className="flex items-center gap-4">
      <Avatar className="size-16">
        {previewUrl && <AvatarImage src={previewUrl} alt="Prévia da foto de perfil" />}
        <AvatarFallback className="text-lg">
          {fallback || <HugeiconsIcon icon={Image01Icon} strokeWidth={2} className="size-6" />}
        </AvatarFallback>
      </Avatar>
      <div className="flex flex-wrap items-center gap-2">
        <Button type="button" variant="outline" size="sm" disabled={disabled} onClick={() => inputRef.current?.click()}>
          {label}
        </Button>
        {onClear && previewUrl && (
          <Button type="button" variant="ghost" size="sm" disabled={disabled} onClick={onClear}>
            Remover
          </Button>
        )}
        <div className="sr-only">
          <Input
            ref={inputRef}
            tabIndex={-1}
            aria-hidden
            type="file"
            accept={AVATAR_ACCEPT}
            disabled={disabled}
            aria-label={label}
            onChange={(event) => {
              const file = event.target.files?.[0]
              event.target.value = ''
              if (file) {
                onPick(file)
              }
            }}
          />
        </div>
      </div>
    </div>
  )
}
