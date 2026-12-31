import { readFileSync } from 'node:fs'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { http, HttpResponse } from 'msw'
import { NextIntlClientProvider } from 'next-intl'
import { beforeEach, describe, expect, it } from 'vitest'
import { useAuthStore } from '@yuanai/core/stores'

import { MfaSettings } from '@/components/settings/MfaSettings'
import en from '@/i18n/locales/en.json'
import { server } from '../../../../tests/mocks/server'

let enabled: boolean
let role: string
const userData = {
  id: 'mfa-user',
  email: 'test@example.com',
  username: 'testuser',
  avatarUrl: null,
  createdAt: '',
}

function renderSettings(): void {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <NextIntlClientProvider locale="en" messages={en}>
        <MfaSettings />
      </NextIntlClientProvider>
    </QueryClientProvider>
  )
}

beforeEach(() => {
  enabled = false
  role = 'user'
  useAuthStore.getState().setAuth(userData, 'initial-access', 'initial-refresh')
  server.use(
    http.get('http://localhost:8000/api/v1/auth/me', () =>
      HttpResponse.json({ ...userData, role, mfaEnabled: enabled })
    ),
    http.post('http://localhost:8000/api/v1/auth/mfa/setup', () =>
      HttpResponse.json({ secret: 'MANUALKEY', otpauthUri: 'otpauth://totp/test?secret=MANUALKEY' })
    ),
    http.post('http://localhost:8000/api/v1/auth/mfa/verify', () => {
      enabled = true
      return HttpResponse.json({
        recoveryCodes: ['0012abcd'],
        auth: {
          user: { ...userData, role, mfaEnabled: true },
          access_token: 'mfa-access',
          refresh_token: 'mfa-refresh',
          token_type: 'bearer',
        },
      })
    }),
    http.delete('http://localhost:8000/api/v1/auth/mfa', () => {
      enabled = false
      return new HttpResponse(null, { status: 204 })
    })
  )
})

describe('两步验证设置', () => {
  it('普通用户能启用、保存恢复码并用新验证码禁用', async () => {
    const user = userEvent.setup()
    renderSettings()
    await user.click(await screen.findByRole('button', { name: 'Enable two-step verification' }))
    await user.click(screen.getByRole('button', { name: 'Set up authenticator' }))
    await screen.findByLabelText('Manual setup key')
    await user.type(screen.getByLabelText('Authenticator code'), '012345')
    await user.click(screen.getByRole('button', { name: 'Verify' }))
    await screen.findByText('0012abcd')
    expect(useAuthStore.getState().accessToken).toBe('mfa-access')
    await user.click(screen.getByRole('button', { name: 'I saved my recovery codes' }))
    await user.click(await screen.findByRole('button', { name: 'Disable two-step verification' }))
    await user.type(screen.getByLabelText('Authenticator code'), '123456')
    await user.click(screen.getByRole('button', { name: 'Disable two-step verification' }))
    await waitFor(() =>
      expect(
        screen.getByRole('button', { name: 'Enable two-step verification' })
      ).toBeInTheDocument()
    )
  })

  it('管理员显示强制状态并且没有禁用入口', async () => {
    role = 'operator'
    enabled = true
    renderSettings()
    expect(await screen.findByText('Required for administrators')).toBeInTheDocument()
    expect(
      screen.queryByRole('button', { name: 'Disable two-step verification' })
    ).not.toBeInTheDocument()
  })

  it('验证码失败使用英文错误，并来自语义主题 token', async () => {
    enabled = true
    server.use(
      http.delete('http://localhost:8000/api/v1/auth/mfa', () =>
        HttpResponse.json({ detail: { code: 'MFA_REPLAY' } }, { status: 401 })
      )
    )
    const user = userEvent.setup()
    renderSettings()
    await user.click(await screen.findByRole('button', { name: 'Disable two-step verification' }))
    await user.type(screen.getByLabelText('Authenticator code'), '123456')
    await user.click(screen.getByRole('button', { name: 'Disable two-step verification' }))
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'This code was already used. Wait for a new authenticator code.'
    )
    const css = readFileSync('src/components/auth/MfaPanel.module.css', 'utf8')
    expect(css).toContain('color: var(--error)')
    expect(css).not.toMatch(/#[0-9a-f]{3,8}\b/i)
    expect(enabled).toBe(true)
  })
})
