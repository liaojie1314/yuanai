import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useAuthStore } from '@yuanai/core/stores'
import { http, HttpResponse } from 'msw'
import { expect, it, vi } from 'vitest'

import { USER } from '../../tests/fixtures'
import { BASE, renderAdmin } from '../../tests/render'
import { server } from '../../tests/setup'
import { Login } from './Login'

const auth = {
  user: USER,
  access_token: 'verified-token',
  refresh_token: 'verified-refresh',
  token_type: 'bearer',
}
const { replace } = vi.hoisted(() => ({ replace: vi.fn() }))
vi.mock('next/navigation', () => ({
  useRouter: () => ({ replace }),
  usePathname: () => '/overview',
}))

async function passwordLogin(): Promise<void> {
  const user = userEvent.setup()
  await user.type(screen.getByRole('textbox', { name: 'Email' }), 'admin@example.test')
  await user.type(screen.getByLabelText('Password'), 'Synthetic-password')
  await user.click(screen.getByRole('button', { name: 'Sign in' }))
}

it('密码通过后仍需 MFA，受限票据不进入正式认证状态', async () => {
  server.use(
    http.post(`${BASE}/auth/login`, () =>
      HttpResponse.json({ mfaRequired: true, mfaToken: 'challenge', enrollmentRequired: false })
    ),
    http.post(`${BASE}/auth/mfa/challenge`, async ({ request }) => {
      expect(await request.json()).toEqual({ mfaToken: 'challenge', code: '123456' })
      return HttpResponse.json(auth)
    })
  )
  renderAdmin(<Login />)
  useAuthStore.getState().clearAuth()
  await passwordLogin()
  await screen.findByRole('heading', { name: 'Two-step verification' })
  expect(useAuthStore.getState().accessToken).toBeNull()
  const user = userEvent.setup()
  await user.type(screen.getByRole('textbox', { name: 'Authenticator or recovery code' }), '123456')
  expect(screen.getByRole('button', { name: 'Verify and sign in' })).toBeEnabled()
  await user.click(screen.getByRole('button', { name: 'Verify and sign in' }))
  await waitFor(() => expect(useAuthStore.getState().accessToken).toBe('verified-token'))
  expect(replace).toHaveBeenCalledWith('/overview')
})

it('首次绑定恢复码必须确认保存才进入应用，密钥不落存储', async () => {
  server.use(
    http.post(`${BASE}/auth/login`, () =>
      HttpResponse.json({ mfaRequired: true, mfaToken: 'enrollment', enrollmentRequired: true })
    ),
    http.post(`${BASE}/auth/mfa/setup`, ({ request }) => {
      expect(request.headers.get('Authorization')).toBe('Bearer enrollment')
      return HttpResponse.json({
        secret: 'SYNTHETIC-SETUP-SECRET',
        otpauthUri: 'otpauth://synthetic',
      })
    }),
    http.post(`${BASE}/auth/mfa/verify`, () =>
      HttpResponse.json({ recoveryCodes: ['one-time-one', 'one-time-two'], auth })
    )
  )
  renderAdmin(<Login />)
  useAuthStore.getState().clearAuth()
  await passwordLogin()
  expect(await screen.findByLabelText('Authenticator key')).toHaveValue('SYNTHETIC-SETUP-SECRET')
  const user = userEvent.setup()
  await user.type(screen.getByRole('textbox', { name: 'Authenticator or recovery code' }), '123456')
  await user.click(screen.getByRole('button', { name: 'Complete setup' }))
  await screen.findByText('one-time-one')
  expect(useAuthStore.getState().accessToken).toBeNull()
  expect(screen.getByRole('button', { name: 'Continue to console' })).toBeDisabled()
  expect(JSON.stringify(localStorage)).not.toContain('SYNTHETIC-SETUP-SECRET')
  await user.click(screen.getByRole('checkbox', { name: 'I have saved my recovery codes' }))
  expect(screen.getByRole('button', { name: 'Continue to console' })).toBeEnabled()
  await user.click(screen.getByRole('button', { name: 'Continue to console' }))
  expect(useAuthStore.getState().accessToken).toBe('verified-token')
  expect(screen.queryByText('one-time-one')).not.toBeInTheDocument()
})

it('无效 MFA 有可读错误并允许重试', async () => {
  server.use(
    http.post(`${BASE}/auth/login`, () =>
      HttpResponse.json({ mfaRequired: true, mfaToken: 'challenge', enrollmentRequired: false })
    ),
    http.post(`${BASE}/auth/mfa/challenge`, () =>
      HttpResponse.json({ detail: { code: 'MFA_CODE_INVALID' } }, { status: 400 })
    )
  )
  renderAdmin(<Login />)
  useAuthStore.getState().clearAuth()
  await passwordLogin()
  await screen.findByRole('heading', { name: 'Two-step verification' })
  const user = userEvent.setup()
  await user.type(
    screen.getByRole('textbox', { name: 'Authenticator or recovery code' }),
    'invalid'
  )
  await user.click(screen.getByRole('button', { name: 'Verify and sign in' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Invalid verification code')
  expect(screen.getByRole('button', { name: 'Verify and sign in' })).toBeEnabled()
  expect(useAuthStore.getState().accessToken).toBeNull()
})

it('首次密钥请求失败后可重试绑定信息', async () => {
  let attempts = 0
  server.use(
    http.post(`${BASE}/auth/login`, () =>
      HttpResponse.json({ mfaRequired: true, mfaToken: 'enrollment', enrollmentRequired: true })
    ),
    http.post(`${BASE}/auth/mfa/setup`, () => {
      attempts++
      return attempts === 1
        ? new HttpResponse(null, { status: 503 })
        : HttpResponse.json({ secret: 'RETRIED-SECRET', otpauthUri: 'otpauth://synthetic' })
    })
  )
  renderAdmin(<Login />)
  useAuthStore.getState().clearAuth()
  await passwordLogin()
  expect(await screen.findByRole('alert')).toBeVisible()
  expect(screen.getByRole('button', { name: 'Complete setup' })).toBeDisabled()
  await userEvent.setup().click(screen.getByRole('button', { name: 'Generate setup information' }))
  expect(await screen.findByLabelText('Authenticator key')).toHaveValue('RETRIED-SECRET')
})
