import type { InternalAxiosRequestConfig } from 'axios'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'

import * as authApi from '../auth'
import { apiClient } from '../client'

const user = {
  id: 'user-1',
  email: 'test@example.com',
  username: 'tester',
  avatarUrl: null,
  bio: null,
  createdAt: '2026-01-01T00:00:00Z',
}
const session = {
  user,
  access_token: 'access-token',
  refresh_token: 'refresh-token',
  token_type: 'bearer',
}
const preferences = {
  theme: 'dark',
  fontSize: 'medium',
  density: 'standard',
  timeFormat: '24h',
  dateFormat: 'ymd',
  language: 'zh-CN',
}

let nextResponse: unknown = {}
let requests: InternalAxiosRequestConfig[] = []
let previousAdapter: typeof apiClient.defaults.adapter

beforeEach(() => {
  nextResponse = {}
  requests = []
  previousAdapter = apiClient.defaults.adapter
  apiClient.defaults.adapter = (config: InternalAxiosRequestConfig) => {
    requests.push(config)
    return Promise.resolve({
      data: nextResponse,
      status: 200,
      statusText: 'OK',
      headers: {},
      config,
    })
  }
})

afterEach(() => {
  if (previousAdapter === undefined) delete apiClient.defaults.adapter
  else apiClient.defaults.adapter = previousAdapter
})

function lastRequest(): InternalAxiosRequestConfig | undefined {
  return requests.at(-1)
}

describe('auth api wrappers', () => {
  it('serializes registration, verification and password recovery payloads', async () => {
    nextResponse = session
    await expect(
      authApi.register('new@example.com', 'Test1234!', 'newuser', '123456')
    ).resolves.toEqual(session)
    expect(lastRequest()).toMatchObject({ method: 'post', url: '/auth/register' })
    expect(JSON.parse(String(lastRequest()?.data))).toEqual({
      email: 'new@example.com',
      password: 'Test1234!',
      username: 'newuser',
      verifyCode: '123456',
    })

    await authApi.sendVerifyCode('new@example.com', 'reset_password')
    expect(lastRequest()).toMatchObject({ method: 'post', url: '/auth/send-verify-code' })
    expect(JSON.parse(String(lastRequest()?.data))).toEqual({
      email: 'new@example.com',
      scene: 'reset_password',
    })

    await authApi.resetPassword('new@example.com', '123456', 'NewTest1234!')
    expect(lastRequest()).toMatchObject({ method: 'post', url: '/auth/reset-password' })
    expect(JSON.parse(String(lastRequest()?.data))).toEqual({
      email: 'new@example.com',
      verifyCode: '123456',
      newPassword: 'NewTest1234!',
    })
  })

  it('calls MFA challenge, logout and refresh endpoints', async () => {
    nextResponse = session
    await expect(authApi.challengeMfa('pending-token', '654321')).resolves.toEqual(session)
    expect(lastRequest()).toMatchObject({ method: 'post', url: '/auth/mfa/challenge' })
    expect(JSON.parse(String(lastRequest()?.data))).toEqual({
      mfaToken: 'pending-token',
      code: '654321',
    })

    nextResponse = undefined
    await authApi.logout()
    expect(lastRequest()).toMatchObject({ method: 'post', url: '/auth/logout' })

    nextResponse = { access_token: 'new-access' }
    await expect(authApi.refreshAccessToken('refresh-token')).resolves.toEqual({
      access_token: 'new-access',
    })
    expect(lastRequest()).toMatchObject({ method: 'post', url: '/auth/refresh' })
    expect(JSON.parse(String(lastRequest()?.data))).toEqual({ refresh_token: 'refresh-token' })
  })

  it('covers profile, preferences, stats and account deletion wrappers', async () => {
    nextResponse = user
    await expect(authApi.getMe()).resolves.toEqual(user)
    expect(lastRequest()).toMatchObject({ method: 'get', url: '/auth/me' })

    await expect(authApi.getMeWithToken('explicit-token')).resolves.toEqual(user)
    expect(lastRequest()?.headers?.['Authorization']).toBe('Bearer explicit-token')

    await expect(authApi.updateMe({ username: 'updated' })).resolves.toEqual(user)
    expect(lastRequest()).toMatchObject({ method: 'patch', url: '/auth/me' })

    nextResponse = preferences
    await expect(authApi.getMyPreferences()).resolves.toEqual(preferences)
    expect(lastRequest()).toMatchObject({ method: 'get', url: '/auth/me/preferences' })

    nextResponse = { ...preferences, theme: 'light' }
    await expect(authApi.updateMyPreferences({ theme: 'light' })).resolves.toEqual({
      ...preferences,
      theme: 'light',
    })
    expect(lastRequest()).toMatchObject({ method: 'patch', url: '/auth/me/preferences' })

    nextResponse = { ...user, email: 'changed@example.com' }
    await expect(authApi.changeEmail('changed@example.com', '123456')).resolves.toEqual({
      ...user,
      email: 'changed@example.com',
    })
    expect(lastRequest()).toMatchObject({ method: 'patch', url: '/auth/me/email' })

    nextResponse = { deleted: 2 }
    await expect(authApi.clearAllConversations()).resolves.toEqual({ deleted: 2 })
    expect(lastRequest()).toMatchObject({ method: 'delete', url: '/chat/conversations' })

    nextResponse = { conversations: 1, messages: 2, memories: 3 }
    await expect(authApi.getMyStats()).resolves.toEqual({
      conversations: 1,
      messages: 2,
      memories: 3,
    })
    expect(lastRequest()).toMatchObject({ method: 'get', url: '/auth/me/stats' })

    nextResponse = undefined
    await authApi.changePassword('OldTest1234!', 'NewTest1234!')
    expect(lastRequest()).toMatchObject({ method: 'patch', url: '/auth/me/password' })
    expect(JSON.parse(String(lastRequest()?.data))).toEqual({
      old_password: 'OldTest1234!',
      new_password: 'NewTest1234!',
    })

    await authApi.deleteMe()
    expect(lastRequest()).toMatchObject({ method: 'delete', url: '/auth/me' })
  })

  it('covers OAuth unlinking and avatar upload', async () => {
    nextResponse = user
    await expect(authApi.unlinkGithub()).resolves.toEqual(user)
    expect(lastRequest()).toMatchObject({ method: 'delete', url: '/auth/me/github' })

    await expect(authApi.unlinkGoogle()).resolves.toEqual(user)
    expect(lastRequest()).toMatchObject({ method: 'delete', url: '/auth/me/google' })

    const file = new File(['avatar'], 'avatar.png', { type: 'image/png' })
    await expect(authApi.uploadAvatar(file)).resolves.toEqual(user)
    expect(lastRequest()).toMatchObject({ method: 'post', url: '/auth/me/avatar' })
    expect(lastRequest()?.data).toBeInstanceOf(FormData)
    expect(lastRequest()?.headers?.['Content-Type']).toBe('multipart/form-data')
  })
})
