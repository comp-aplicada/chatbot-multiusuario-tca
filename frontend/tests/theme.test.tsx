import { screen } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'
import { THEME_STORAGE_KEY, nextPreference } from '@/theme/theme.ts'
import { renderApp } from './support/renderApp.tsx'

describe('theme', () => {
  afterEach(() => {
    localStorage.removeItem(THEME_STORAGE_KEY)
    document.documentElement.classList.remove('dark')
  })

  it('cycles light, dark and system like the weektasks toggle', () => {
    expect(nextPreference('light')).toBe('dark')
    expect(nextPreference('dark')).toBe('system')
    expect(nextPreference('system')).toBe('light')
  })

  it('switches to the dark theme and remembers the choice', async () => {
    localStorage.setItem(THEME_STORAGE_KEY, 'light')
    const { user } = await renderApp('/login')

    await user.click(await screen.findByRole('button', { name: /^Tema claro/ }))

    expect(document.documentElement).toHaveClass('dark')
    expect(localStorage.getItem(THEME_STORAGE_KEY)).toBe('dark')
    expect(screen.getByRole('button', { name: /^Tema escuro/ })).toBeInTheDocument()
  })

  it('follows the system when the preference is system', async () => {
    localStorage.setItem(THEME_STORAGE_KEY, 'dark')
    const { user } = await renderApp('/login')

    await user.click(await screen.findByRole('button', { name: /^Tema escuro/ }))

    expect(localStorage.getItem(THEME_STORAGE_KEY)).toBe('system')
    expect(document.documentElement).not.toHaveClass('dark')
  })
})
