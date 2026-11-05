import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { http, HttpResponse } from 'msw'
import { NextIntlClientProvider } from 'next-intl'
import { beforeEach, expect, it, vi } from 'vitest'
import { useAuthStore } from '@yuanai/core/stores'

import OAuthCallbackPage from '@/app/(auth)/oauth/callback/page'
import en from '@/i18n/locales/en.json'
import { server } from '../../../tests/mocks/server'

const navigation = vi.hoisted(() => ({ replace: vi.fn() }))
vi.mock('next/navigation', () => ({
  useRouter: () => navigation,
  useSearchParams: () => new URLSearchParams('mfa_token=oauth-pending&enrollment_required=0'),
}))

function renderCallback(): void {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <NextIntlClientProvider locale="en" messages={en}>
        <OAuthCallbackPage />
      </NextIntlClientProvider>
    </QueryClientProvider>
  )
}

beforeEach(() => {
  useAuthStore.getState().clearAuth()
  navigation.replace.mockClear()
  window.history.replaceState(null, '', '/oauth/callback?mfa_token=oauth-pending')
})

it('OAuth 质询不拉用户或落会话，完成恢复码后才登录，并立即清 URL', async () => {
  let meRequests = 0
  server.use(
    http.get('http://localhost:8000/api/v1/auth/me', () => {
      meRequests++
      return HttpResponse.json({})
    }),
    http.post('http://localhost:8000/api/v1/auth/mfa/challenge', () =>
      HttpResponse.json({
        access_token: 'oauth-access',
        refresh_token: 'oauth-refresh',
        token_type: 'bearer',
        user: {
          id: 'oauth-user',
          email: 'oauth@example.com',
          username: 'oauthuser',
          avatarUrl: null,
          createdAt: '',
        },
      })
    )
  )
  const user = userEvent.setup()
  renderCallback()
  await screen.findByRole('heading', { name: 'Two-step verification' })
  expect(meRequests).toBe(0)
  expect(window.location.search).toBe('')
  expect(useAuthStore.getState().accessToken).toBeNull()
  await user.click(screen.getByRole('button', { name: 'Use a recovery code' }))
  await user.type(screen.getByLabelText('Recovery code'), '00ab12cd')
  await user.click(screen.getByRole('button', { name: 'Verify' }))
  await waitFor(() => expect(navigation.replace).toHaveBeenCalledWith('/chat'))
  expect(useAuthStore.getState().accessToken).toBe('oauth-access')
})

it('OAuth 取消可回到登录而不落认证态', async () => {
  const user = userEvent.setup()
  renderCallback()
  await screen.findByRole('heading', { name: 'Two-step verification' })
  await user.click(screen.getByRole('button', { name: 'Back to sign in' }))
  expect(navigation.replace).toHaveBeenCalledWith('/login')
  expect(useAuthStore.getState().accessToken).toBeNull()
})
