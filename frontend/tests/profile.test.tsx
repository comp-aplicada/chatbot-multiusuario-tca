import { screen, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { renderApp } from './support/renderApp.tsx'

const PNG_BYTES = new Uint8Array([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 0, 0, 0, 0])

describe('dashboard and profile', () => {
  it('shows the greeting, the counters and the recent items', async () => {
    await renderApp('/', { loggedIn: true })

    expect(await screen.findByRole('heading', { name: 'Olá, Usuária' })).toBeInTheDocument()
    expect(screen.getByText('Documentos', { selector: 'div' }).parentElement).toHaveTextContent('4')
    expect(screen.getByText('Resumos prontos').parentElement).toHaveTextContent('3')
    expect(screen.getByRole('progressbar', { name: 'Uso da cota de armazenamento' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /Enviar PDF/ })).toHaveAttribute('href', '/documents')
    expect(screen.getAllByRole('link', { name: /relatorio-anual-2025\.pdf/ }).length).toBeGreaterThan(0)
  })

  it('updates the header after editing the profile', async () => {
    const { user } = await renderApp('/profile', { loggedIn: true })
    const nameInput = await screen.findByLabelText('Nome completo')

    await user.clear(nameInput)
    await user.type(nameInput, 'Izaías Morais')
    await user.click(screen.getByRole('button', { name: 'Salvar alterações' }))

    const menu = await screen.findByRole('button', { name: 'Menu do usuário' })
    expect(await within(menu).findByText('Izaías Morais')).toBeInTheDocument()
  })

  it('asks for the current password to change the email', async () => {
    const { user } = await renderApp('/profile', { loggedIn: true })
    const emailInput = await screen.findByLabelText('Email')

    await user.clear(emailInput)
    await user.type(emailInput, 'novo@tca.local')
    await user.click(screen.getByRole('button', { name: 'Salvar alterações' }))
    expect(await screen.findByText('Informe a senha atual para trocar o email.')).toBeInTheDocument()

    await user.type(screen.getAllByLabelText('Senha atual')[0] as HTMLElement, 'senha-errada')
    await user.click(screen.getByRole('button', { name: 'Salvar alterações' }))
    expect(await screen.findByText('Senha atual incorreta.')).toBeInTheDocument()
  })

  it('shows the wrong current password when changing the password', async () => {
    const { user } = await renderApp('/profile', { loggedIn: true })

    await user.type(await screen.findByLabelText('Senha atual'), 'senha-errada')
    await user.type(screen.getByLabelText('Nova senha'), 'nova-senha-123')
    await user.type(screen.getByLabelText('Confirmar nova senha'), 'nova-senha-123')
    await user.click(screen.getByRole('button', { name: 'Trocar senha' }))

    expect(await screen.findByText('Senha atual incorreta.')).toBeInTheDocument()
  })

  it('uploads a new profile photo', async () => {
    const { user, mock } = await renderApp('/profile', { loggedIn: true })

    await user.upload(await screen.findByLabelText('Trocar foto'), new File([PNG_BYTES], 'foto.png', { type: 'image/png' }))

    expect(await screen.findByText('Foto atualizada.')).toBeInTheDocument()
    expect(mock.calls).toContain('PUT /api/users/me/avatar')
  })
})
