import type { ReactNode } from 'react'
import { NoteIcon } from '@hugeicons/core-free-icons'
import { ThemeToggle } from '@/components/layout/ThemeToggle.tsx'
import { HugeiconsIcon } from '@hugeicons/react'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card.tsx'

interface AuthLayoutProps {
  title: string
  description: string
  children?: ReactNode
}

export function AuthLayout({ title, description, children }: AuthLayoutProps) {
  return (
    <main className="relative flex min-h-dvh flex-col items-center justify-center gap-6 bg-muted/40 px-4 py-10">
      <ThemeToggle className="absolute top-3 right-3" />
      <div className="flex items-center gap-2 font-semibold">
        <span className="flex size-8 items-center justify-center rounded-lg bg-primary text-primary-foreground">
          <HugeiconsIcon icon={NoteIcon} strokeWidth={2} className="size-4" />
        </span>
        Resumo de Documentos
      </div>
      <Card className="w-full max-w-md">
        <CardHeader>
          <CardTitle className="text-xl">{title}</CardTitle>
          <CardDescription>{description}</CardDescription>
        </CardHeader>
        <CardContent>{children}</CardContent>
      </Card>
    </main>
  )
}
