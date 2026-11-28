import { PageHeader } from '@/components/PageHeader.tsx'
import { Empty, EmptyDescription, EmptyHeader, EmptyTitle } from '@/components/ui/empty.tsx'

export function PagePlaceholder({ title }: { title: string }) {
  return (
    <>
      <PageHeader title={title} />
      <Empty className="border">
        <EmptyHeader>
          <EmptyTitle>Em construção</EmptyTitle>
          <EmptyDescription>Esta tela chega nas próximas etapas do front.</EmptyDescription>
        </EmptyHeader>
      </Empty>
    </>
  )
}
