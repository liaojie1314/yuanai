import { act, renderHook } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { InternalAxiosRequestConfig } from 'axios'
import type { PropsWithChildren } from 'react'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'

import { exchangeDesktopOAuthCode, login, loginWithGoogleIdToken } from '../../api/auth.js'
import { apiClient } from '../../api/client.js'
import { useAuthStore } from '../../stores/auth.store.js'
import { useLogin } from '../useAuthQueries'

const pending = { mfaRequired: true, mfaToken: 'short-lived-token', enrollmentRequired: false }
let payload: unknown
let previousAdapter: typeof apiClient.defaults.adapter

function wrapper({ children }: PropsWithChildren) {
  const client = new QueryClient({ defaultOptions: { mutations: { retry: false } } })
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>
}

beforeEach(() => {
  payload = pending
  useAuthStore.getState().clearAuth()
  previousAdapter = apiClient.defaults.adapter
  apiClient.defaults.adapter = (config: InternalAxiosRequestConfig) =>
    Promise.resolve({
      data: payload,
      status: 200,
      statusText: 'OK',
      headers: {},
      config,
    })
})

afterEach(() => {
  if (previousAdapter === undefined) delete apiClient.defaults.adapter
  else apiClient.defaults.adapter = previousAdapter
  useAuthStore.getState().clearAuth()
})

describe('旧认证消费者的 MFA 安全合同', () => {
  it.each([
    ['密码', () => login('test@example.com', 'Test1234!')],
    ['原生 Google', () => loginWithGoogleIdToken('google-token')],
    ['桌面授权码', () => exchangeDesktopOAuthCode('code')],
  ])('%s 挑战响应不能伪装成 AuthResponse', async (_name, call) => {
    await expect(call()).rejects.toMatchObject({ code: 'MFA_REQUIRED', pending })
  })

  it('挑战与绑定响应不能污染旧 useLogin 的认证状态', async () => {
    const { result } = renderHook(() => useLogin(), { wrapper })
    await act(async () => {
      await expect(
        result.current.mutateAsync({ email: 'test@example.com', password: 'Test1234!' })
      ).rejects.toMatchObject({ code: 'MFA_REQUIRED' })
    })
    expect(useAuthStore.getState().user).toBeNull()
    expect(useAuthStore.getState().accessToken).toBeNull()
    expect(useAuthStore.getState().refreshToken).toBeNull()
  })
})

it('受限令牌显式请求头不能被旧登录态覆盖', async () => {
  const { setTokenGetter } = await import('../../api/client.js')
  let observedHeader: unknown
  setTokenGetter(() => 'old-access-token')
  apiClient.defaults.adapter = (config: InternalAxiosRequestConfig) => {
    observedHeader = config.headers['Authorization']
    return Promise.resolve({ data: {}, status: 200, statusText: 'OK', headers: {}, config })
  }
  try {
    await apiClient.post('/auth/mfa/setup', undefined, {
      headers: { Authorization: 'Bearer enrollment-token' },
    })
    expect(observedHeader).toBe('Bearer enrollment-token')
  } finally {
    setTokenGetter(() => useAuthStore.getState().accessToken)
  }
})

it('MFA 验证失败保留可读错误，且不尝试刷新或清除登录状态', async () => {
  const { AxiosError } = await import('axios')
  const { setOnAuthFailure, setRefreshTokenGetter } = await import('../../api/client.js')
  let failures = 0
  let refreshRequests = 0
  setOnAuthFailure(() => {
    failures++
  })
  setRefreshTokenGetter(() => 'existing-refresh')
  apiClient.defaults.adapter = (config: InternalAxiosRequestConfig) => {
    if (config.url === '/auth/refresh') refreshRequests++
    const response = {
      config,
      data: { detail: { code: 'MFA_REPLAY' } },
      status: 401,
      statusText: 'Unauthorized',
      headers: {},
    }
    return Promise.reject(
      new AxiosError('MFA rejected', 'ERR_BAD_REQUEST', config, undefined, response)
    )
  }
  try {
    await expect(
      apiClient.post('/auth/mfa/challenge', { mfaToken: 'pending', code: '123456' })
    ).rejects.toMatchObject({ response: { data: { detail: { code: 'MFA_REPLAY' } } } })
    expect(failures).toBe(0)
    expect(refreshRequests).toBe(0)
  } finally {
    setOnAuthFailure(() => useAuthStore.getState().clearAuth())
    setRefreshTokenGetter(() => useAuthStore.getState().refreshToken)
  }
})
