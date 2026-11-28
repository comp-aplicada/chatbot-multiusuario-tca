import { Avatar, AvatarFallback, AvatarImage } from '@/components/ui/avatar.tsx'
import { initials } from '@/lib/format.ts'
import { cn } from '@/lib/utils.ts'

interface UserAvatarProps {
  fullName: string
  avatarUrl: string | null
  className?: string
}

export function UserAvatar({ fullName, avatarUrl, className }: UserAvatarProps) {
  return (
    <Avatar className={cn('size-8', className)}>
      {avatarUrl && <AvatarImage src={avatarUrl} alt={`Foto de ${fullName}`} />}
      <AvatarFallback>{initials(fullName)}</AvatarFallback>
    </Avatar>
  )
}
