import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { http, HttpResponse } from 'msw'
import { NextIntlClientProvider } from 'next-intl'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import LoginPage from '@/app/(auth)/login/page'
import en from '@/i18n/locales/en.json'
import { server } from '../../../tests/mocks/server'
import { useAuthStore } from '@yuanai/core/stores'

const navigation = vi.hoisted(() => ({ replace: vi.fn() }))
vi.mock('next/navigation', () => ({
  useRouter: () => navigation,
  useSearchParams: () => new URLSearchParams(),
}))

const pending = { mfaRequired: true, mfaToken: 'pending-token', enrollmentRequired: false }
const auth = {
  access_token: 'verified-access',
  refresh_token: 'verified-refresh',
  token_type: 'bearer',
  user: {
    id: 'mfa-user',
    email: 'test@example.com',
    username: 'testuser',
    avatarUrl: null,
    createdAt: '',
    mfaEnabled: true,
  },
}

function renderLogin(): void {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  render(
    <QueryClientProvider client={client}>
      <NextIntlClientProvider locale="en" messages={en}>
        <LoginPage />
      </NextIntlClientProvider>
    </QueryClientProvider>
  )
}

async function signIn(user: ReturnType<typeof userEvent.setup>): Promise<void> {
  await user.click(screen.getByRole('tab', { name: en.auth.emailPassword }))
  await user.type(screen.getByLabelText('Email'), 'test@example.com')
  await user.type(screen.getByLabelText('Password'), 'Test1234!')
  await user.click(screen.getByRole('button', { name: 'Sign In' }))
}

beforeEach(() => {
  useAuthStore.getState().clearAuth()
  navigation.replace.mockClear()
  server.use(http.post('http://localhost:8000/api/v1/auth/login', () => HttpResponse.json(pending)))
})

describe('Web 登录 MFA 消费者', () => {
  it('英文登录挑战不落登录态，通过验证码后才登录', async () => {
    server.use(
      http.post('http://localhost:8000/api/v1/auth/mfa/challenge', () => HttpResponse.json(auth))
    )
    const user = userEvent.setup()
    renderLogin()
    await signIn(user)
    expect(
      await screen.findByRole('heading', { name: 'Two-step verification' })
    ).toBeInTheDocument()
    expect(useAuthStore.getState().accessToken).toBeNull()
    expect(navigation.replace).not.toHaveBeenCalled()
    await user.type(screen.getByLabelText('Authenticator code'), '123456')
    await user.click(screen.getByRole('button', { name: 'Verify' }))
    await waitFor(() => expect(navigation.replace).toHaveBeenCalledWith('/chat'))
    expect(useAuthStore.getState().accessToken).toBe('verified-access')
  })

  it('质询过期可返回登录，恢复码模式保留字符串原值', async () => {
    const submitted: string[] = []
    server.use(
      http.post('http://localhost:8000/api/v1/auth/mfa/challenge', async ({ request }) => {
        const body: unknown = await request.json()
        if (
          typeof body === 'object' &&
          body !== null &&
          'code' in body &&
          typeof body.code === 'string'
        )
          submitted.push(body.code)
        return HttpResponse.json(
          { detail: { code: 'MFA_TOKEN_INVALID', message: 'expired' } },
          { status: 401 }
        )
      })
    )
    const user = userEvent.setup()
    renderLogin()
    await signIn(user)
    await screen.findByRole('heading', { name: 'Two-step verification' })
    await user.click(screen.getByRole('button', { name: 'Use a recovery code' }))
    await user.type(screen.getByLabelText('Recovery code'), '00ab12cd')
    await user.click(screen.getByRole('button', { name: 'Verify' }))
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Verification expired. Sign in again.'
    )
    expect(submitted).toEqual(['00ab12cd'])
    await user.click(screen.getByRole('button', { name: 'Back to sign in' }))
    expect(screen.getByLabelText('Email')).toBeInTheDocument()
    expect(useAuthStore.getState().accessToken).toBeNull()
    expect(navigation.replace).not.toHaveBeenCalled()
  })
})

it('管理员首次绑定先显示恢复码，确认保存后进入主界面', async () => {
  server.use(
    http.post('http://localhost:8000/api/v1/auth/login', () =>
      HttpResponse.json({ ...pending, enrollmentRequired: true })
    ),
    http.post('http://localhost:8000/api/v1/auth/mfa/setup', ({ request }) => {
      expect(request.headers.get('Authorization')).toBe('Bearer pending-token')
      return HttpResponse.json({
        secret: 'TESTMANUALKEY',
        otpauthUri: 'otpauth://totp/test?secret=TESTMANUALKEY',
      })
    }),
    http.post('http://localhost:8000/api/v1/auth/mfa/verify', () =>
      HttpResponse.json({ auth, recoveryCodes: ['00ab12cd', '00de45fa'] })
    )
  )
  const user = userEvent.setup()
  renderLogin()
  await signIn(user)
  await screen.findByRole('heading', { name: 'Set up two-step verification' })
  expect(useAuthStore.getState().accessToken).toBeNull()
  await user.click(screen.getByRole('button', { name: 'Set up authenticator' }))
  expect(await screen.findByLabelText('Manual setup key')).toHaveValue('TESTMANUALKEY')
  await user.type(screen.getByLabelText('Authenticator code'), '012345')
  await user.click(screen.getByRole('button', { name: 'Verify' }))
  expect(
    await screen.findByRole('heading', { name: 'Save your recovery codes' })
  ).toBeInTheDocument()
  expect(screen.getByText('00ab12cd')).toBeInTheDocument()
  expect(navigation.replace).not.toHaveBeenCalled()
  expect(JSON.stringify(useAuthStore.getState())).not.toContain('00ab12cd')
  await user.click(screen.getByRole('button', { name: 'I saved my recovery codes' }))
  expect(navigation.replace).toHaveBeenCalledWith('/chat')
})
