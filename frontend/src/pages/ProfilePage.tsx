import { PageHeader } from '@/components/PageHeader.tsx'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card.tsx'
import { AvatarSection } from '@/features/profile/AvatarSection.tsx'
import { PasswordForm } from '@/features/profile/PasswordForm.tsx'
import { ProfileForm } from '@/features/profile/ProfileForm.tsx'
import { useCurrentUser } from '@/session/currentUser.ts'

export function ProfilePage() {
  const user = useCurrentUser()

  if (!user) {
    return null
  }

  return (
    <>
      <PageHeader title="Perfil" description="Seus dados, sua foto e sua senha." />
      <div className="grid gap-6 lg:grid-cols-3">
        <div className="flex flex-col gap-6 lg:col-span-2">
          <Card>
            <CardHeader>
              <CardTitle>Dados pessoais</CardTitle>
              <CardDescription>Trocar o email pede a senha atual.</CardDescription>
            </CardHeader>
            <CardContent>
              <ProfileForm key={user.id} user={user} />
            </CardContent>
          </Card>
          <Card>
            <CardHeader>
              <CardTitle>Senha</CardTitle>
              <CardDescription>Ao trocar a senha, as sessões em outros navegadores são encerradas.</CardDescription>
            </CardHeader>
            <CardContent>
              <PasswordForm />
            </CardContent>
          </Card>
        </div>
        <Card className="h-fit">
          <CardHeader>
            <CardTitle>Foto de perfil</CardTitle>
          </CardHeader>
          <CardContent>
            <AvatarSection user={user} />
          </CardContent>
        </Card>
      </div>
    </>
  )
}
