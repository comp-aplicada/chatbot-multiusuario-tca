import type { RouteObject } from 'react-router'
import { GuestOnly, ProtectedLayout } from '@/app/guards.tsx'
import { DashboardPage } from '@/pages/DashboardPage.tsx'
import { DocumentPage } from '@/pages/DocumentPage.tsx'
import { DocumentsPage } from '@/pages/DocumentsPage.tsx'
import { LoginPage } from '@/pages/LoginPage.tsx'
import { NotFoundPage } from '@/pages/NotFoundPage.tsx'
import { ProfilePage } from '@/pages/ProfilePage.tsx'
import { SignupPage } from '@/pages/SignupPage.tsx'
import { SummariesPage } from '@/pages/SummariesPage.tsx'
import { SummaryPage } from '@/pages/SummaryPage.tsx'

export const routes: RouteObject[] = [
  {
    path: '/login',
    element: (
      <GuestOnly>
        <LoginPage />
      </GuestOnly>
    ),
  },
  {
    path: '/signup',
    element: (
      <GuestOnly>
        <SignupPage />
      </GuestOnly>
    ),
  },
  {
    element: <ProtectedLayout />,
    children: [
      { index: true, element: <DashboardPage /> },
      { path: 'documents', element: <DocumentsPage /> },
      { path: 'documents/:id', element: <DocumentPage /> },
      { path: 'summaries', element: <SummariesPage /> },
      { path: 'summaries/:id', element: <SummaryPage /> },
      { path: 'profile', element: <ProfilePage /> },
    ],
  },
  { path: '*', element: <NotFoundPage /> },
]
