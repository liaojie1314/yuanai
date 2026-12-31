import { act, cleanup, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import * as sharedAuthApi from '@yuanai/core/api'
import type { AuthResponse, MfaRequiredResponse } from '@yuanai/types'

import { changeDesktopLanguage, DesktopI18nProvider, desktopI18n } from '../shared/i18n'
import { QrLoginPanel } from './QrLoginPanel'

const auth = vi.hoisted(() => ({ setAuth: vi.fn() }))
vi.mock('@yuanai/core/stores', () => ({
  useAuthStore: (selector: (state: typeof auth) => unknown) => selector(auth),
}))

const exchange = vi.spyOn(sharedAuthApi, 'exchangeQrLoginChallenge')
const session: AuthResponse = {
  access_token: 'access',
  refresh_token: 'refresh',
  token_type: 'bearer',
  user: {
    id: 'normal-user',
    email: 'normal@example.com',
    username: 'normal',
    avatarUrl: null,
    createdAt: '',
  },
}
const pending: MfaRequiredResponse = {
  mfaRequired: true,
  mfaToken: 'restricted',
  enrollmentRequired: false,
}
let result: 'session' | 'mfa' | 'unavailable'
let exchangeRequests: number
let originalAdapter: typeof sharedAuthApi.apiClient.defaults.adapter

beforeEach(async () => {
  await changeDesktopLanguage('en')
  vi.useFakeTimers()
  exchange.mockClear()
  auth.setAuth.mockClear()
  exchangeRequests = 0
  result = 'session'
  originalAdapter = sharedAuthApi.apiClient.defaults.adapter
  sharedAuthApi.apiClient.defaults.adapter = (config) => {
    const challenge = {
      challenge: 'x'.repeat(43),
      pollSecret: 'y'.repeat(43),
      qrDataUri: 'data:image/png;base64,test',
      expiresAt: new Date(Date.now() + 60_000).toISOString(),
      pollAfterMs: 1000,
    }
    let data: unknown
    if (config.url?.endsWith('/challenges')) data = challenge
    else if (config.url?.endsWith('/status')) {
      data = { status: 'approved', authorizationCode: 'z'.repeat(43) }
    } else {
      exchangeRequests++
      if (result === 'unavailable') return Promise.reject(new Error('Service unavailable'))
      data = result === 'mfa' ? pending : session
    }
    return Promise.resolve({ config, data, status: 200, statusText: 'OK', headers: {} })
  }
})

afterEach(async () => {
  cleanup()
  if (originalAdapter === undefined) delete sharedAuthApi.apiClient.defaults.adapter
  else sharedAuthApi.apiClient.defaults.adapter = originalAdapter
  vi.useRealTimers()
  await changeDesktopLanguage('zh-CN')
})

async function approve(): Promise<void> {
  render(
    <DesktopI18nProvider>
      <QrLoginPanel onBack={vi.fn()} />
    </DesktopI18nProvider>
  )
  await act(async () => {
    await Promise.resolve()
  })
  await act(async () => {
    await vi.advanceTimersByTimeAsync(1000)
  })
  expect(exchange).toHaveBeenCalledOnce()
  expect(exchangeRequests).toBe(1)
}

describe('桌面扫码的共享 HTTP 认证边界', () => {
  it('普通扫码成功仍写入正式会话', async () => {
    await approve()
    await expect(exchange.mock.results[0]?.value).resolves.toEqual(session)
    expect(auth.setAuth).toHaveBeenCalledWith(session.user, 'access', 'refresh', true)
  })

  it.each(['en', 'zh-CN'] as const)('%s 的 MFA 错误退出兑换中并提示使用 Web', async (locale) => {
    await changeDesktopLanguage(locale)
    result = 'mfa'
    await approve()
    await expect(exchange.mock.results[0]?.value).rejects.toBeInstanceOf(
      sharedAuthApi.MfaRequiredError
    )
    expect(auth.setAuth).not.toHaveBeenCalled()
    expect(screen.queryByText(desktopI18n.t('auth.qrCompleting'))).not.toBeInTheDocument()
    expect(screen.getByText(desktopI18n.t('mfa.desktopRequired'))).toBeInTheDocument()
    expect(desktopI18n.t('mfa.desktopRequired')).not.toBe('mfa.desktopRequired')
    expect(screen.getByRole('button', { name: desktopI18n.t('auth.qrRefresh') })).toBeEnabled()
  })

  it('普通兑换服务故障也结束兑换中并保留重试入口', async () => {
    result = 'unavailable'
    await approve()
    expect(auth.setAuth).not.toHaveBeenCalled()
    expect(screen.queryByText(desktopI18n.t('auth.qrCompleting'))).not.toBeInTheDocument()
    expect(screen.getByText(desktopI18n.t('auth.qrFailed'))).toBeInTheDocument()
    expect(screen.getByRole('button', { name: desktopI18n.t('auth.qrRefresh') })).toBeEnabled()
  })
})
