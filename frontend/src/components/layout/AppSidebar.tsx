import { Files01Icon, Home01Icon, NoteIcon, UserCircleIcon } from '@hugeicons/core-free-icons'
import { HugeiconsIcon } from '@hugeicons/react'
import { Link, useLocation } from 'react-router'
import {
  Sidebar,
  SidebarContent,
  SidebarGroup,
  SidebarGroupContent,
  SidebarHeader,
  SidebarMenu,
  SidebarMenuButton,
  SidebarMenuItem,
  SidebarRail,
  useSidebar,
} from '@/components/ui/sidebar.tsx'
import { PATHS } from '@/lib/paths.ts'

const NAV_ITEMS = [
  { label: 'Início', to: PATHS.home, icon: Home01Icon },
  { label: 'Documentos', to: PATHS.documents, icon: Files01Icon },
  { label: 'Resumos', to: PATHS.summaries, icon: NoteIcon },
  { label: 'Perfil', to: PATHS.profile, icon: UserCircleIcon },
] as const

function isActivePath(pathname: string, to: string): boolean {
  return to === PATHS.home ? pathname === PATHS.home : pathname === to || pathname.startsWith(`${to}/`)
}

export function AppSidebar() {
  const { pathname } = useLocation()
  const { setOpenMobile } = useSidebar()

  return (
    <Sidebar collapsible="icon">
      <SidebarHeader>
        <SidebarMenu>
          <SidebarMenuItem>
            <SidebarMenuButton size="lg" asChild>
              <Link to={PATHS.home} onClick={() => setOpenMobile(false)}>
                <span className="flex size-8 shrink-0 items-center justify-center rounded-lg bg-primary text-primary-foreground">
                  <HugeiconsIcon icon={NoteIcon} strokeWidth={2} className="size-4" />
                </span>
                <span className="flex flex-col leading-tight">
                  <span className="font-semibold">Resumo de Documentos</span>
                  <span className="text-xs text-muted-foreground">TCA · Equipe B</span>
                </span>
              </Link>
            </SidebarMenuButton>
          </SidebarMenuItem>
        </SidebarMenu>
      </SidebarHeader>
      <SidebarContent>
        <SidebarGroup>
          <SidebarGroupContent>
            <SidebarMenu>
              {NAV_ITEMS.map((item) => (
                <SidebarMenuItem key={item.to}>
                  <SidebarMenuButton asChild isActive={isActivePath(pathname, item.to)} tooltip={item.label}>
                    <Link to={item.to} onClick={() => setOpenMobile(false)}>
                      <HugeiconsIcon icon={item.icon} strokeWidth={2} />
                      <span>{item.label}</span>
                    </Link>
                  </SidebarMenuButton>
                </SidebarMenuItem>
              ))}
            </SidebarMenu>
          </SidebarGroupContent>
        </SidebarGroup>
      </SidebarContent>
      <SidebarRail />
    </Sidebar>
  )
}
