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

describe('普通会话与受限 MFA 请求的刷新边界', () => {
  it.each(['setup', 'verify', 'disable'] as const)(
    '%s 普通 access 过期后刷新并重试',
    async (operation) => {
      const { AxiosError } = await import('axios')
      const { setupMfa, enableMfa, disableMfa } = await import('../../api/auth.js')
      const { setTokenGetter, setRefreshTokenGetter, setOnTokenRefreshed } =
        await import('../../api/client.js')
      let currentAccess = 'expired-access'
      let refreshRequests = 0
      let targetRequests = 0
      setTokenGetter(() => currentAccess)
      setRefreshTokenGetter(() => 'valid-refresh')
      setOnTokenRefreshed((token) => {
        currentAccess = token
      })
      apiClient.defaults.adapter = (config: InternalAxiosRequestConfig) => {
        if (config.url === '/auth/refresh') {
          refreshRequests++
          return Promise.resolve({
            data: { access_token: 'fresh-access' },
            status: 200,
            statusText: 'OK',
            headers: {},
            config,
          })
        }
        targetRequests++
        if (config.headers['Authorization'] === 'Bearer expired-access') {
          const response = {
            config,
            data: {
              detail: {
                code: operation === 'disable' ? 'AUTH_TOKEN_INVALID' : 'MFA_TOKEN_INVALID',
              },
            },
            status: 401,
            statusText: 'Unauthorized',
            headers: {},
          }
          return Promise.reject(
            new AxiosError('expired access', 'ERR_BAD_REQUEST', config, undefined, response)
          )
        }
        expect(config.headers['Authorization']).toBe('Bearer fresh-access')
        return Promise.resolve({ data: {}, status: 200, statusText: 'OK', headers: {}, config })
      }
      try {
        if (operation === 'setup') await setupMfa()
        else if (operation === 'verify') await enableMfa('123456')
        else await disableMfa('123456')
        expect(refreshRequests).toBe(1)
        expect(targetRequests).toBe(2)
      } finally {
        setTokenGetter(() => useAuthStore.getState().accessToken)
        setRefreshTokenGetter(() => useAuthStore.getState().refreshToken)
        setOnTokenRefreshed((token) => useAuthStore.getState().setAccessToken(token))
      }
    }
  )

  it.each(['setup', 'verify'] as const)(
    '%s 的显式 enrollment 过期不能被普通 refresh 替换',
    async (operation) => {
      const { AxiosError } = await import('axios')
      const { setupMfa, enableMfa } = await import('../../api/auth.js')
      const { setTokenGetter, setRefreshTokenGetter, setOnAuthFailure } =
        await import('../../api/client.js')
      let refreshRequests = 0
      let authFailures = 0
      setTokenGetter(() => 'ordinary-access')
      setRefreshTokenGetter(() => 'ordinary-refresh')
      setOnAuthFailure(() => {
        authFailures++
      })
      apiClient.defaults.adapter = (config: InternalAxiosRequestConfig) => {
        if (config.url === '/auth/refresh') refreshRequests++
        expect(config.headers['Authorization']).toBe('Bearer expired-enrollment')
        const response = {
          config,
          data: { detail: { code: 'MFA_TOKEN_INVALID' } },
          status: 401,
          statusText: 'Unauthorized',
          headers: {},
        }
        return Promise.reject(
          new AxiosError('expired enrollment', 'ERR_BAD_REQUEST', config, undefined, response)
        )
      }
      try {
        const promise =
          operation === 'setup'
            ? setupMfa('expired-enrollment')
            : enableMfa('123456', 'expired-enrollment')
        await expect(promise).rejects.toMatchObject({
          response: { data: { detail: { code: 'MFA_TOKEN_INVALID' } } },
        })
        expect(refreshRequests).toBe(0)
        expect(authFailures).toBe(0)
      } finally {
        setTokenGetter(() => useAuthStore.getState().accessToken)
        setRefreshTokenGetter(() => useAuthStore.getState().refreshToken)
        setOnAuthFailure(() => useAuthStore.getState().clearAuth())
      }
    }
  )

  it.each(['MFA_REPLAY', 'MFA_CODE_INVALID'])(
    '普通 session 的 %s 也不能刷新或清会话',
    async (code) => {
      const { AxiosError } = await import('axios')
      const { disableMfa } = await import('../../api/auth.js')
      const { setTokenGetter, setRefreshTokenGetter, setOnAuthFailure } =
        await import('../../api/client.js')
      let requests = 0
      let failures = 0
      setTokenGetter(() => 'ordinary-access')
      setRefreshTokenGetter(() => 'ordinary-refresh')
      setOnAuthFailure(() => {
        failures++
      })
      apiClient.defaults.adapter = (config: InternalAxiosRequestConfig) => {
        requests++
        const response = {
          config,
          data: { detail: { code } },
          status: 401,
          statusText: 'Unauthorized',
          headers: {},
        }
        return Promise.reject(
          new AxiosError('invalid verification', 'ERR_BAD_REQUEST', config, undefined, response)
        )
      }
      try {
        await expect(disableMfa('123456')).rejects.toMatchObject({
          response: { data: { detail: { code } } },
        })
        expect(requests).toBe(1)
        expect(failures).toBe(0)
      } finally {
        setTokenGetter(() => useAuthStore.getState().accessToken)
        setRefreshTokenGetter(() => useAuthStore.getState().refreshToken)
        setOnAuthFailure(() => useAuthStore.getState().clearAuth())
      }
    }
  )
})
