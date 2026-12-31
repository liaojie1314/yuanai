import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render } from '@testing-library/react'
import { useAuthStore } from '@yuanai/core/stores'
import { HttpResponse, http } from 'msw'
import { NextIntlClientProvider } from 'next-intl'
import type { ReactNode } from 'react'

import en from '../src/i18n/en.json'
import zh from '../src/i18n/zh-CN.json'
import { USER } from './fixtures'
import { server } from './setup'

export const BASE = 'http://localhost:8000/api/v1'
export const PERMISSIONS = [
  'admin.users:write',
  'admin.runs:read',
  'admin.models:write',
  'admin.flags:write',
  'admin.tools:write',
  'admin.nodes:write',
  'admin.dlq:operate',
  'admin.policies:read',
  'admin.policies:write',
  'admin.break_glass:request',
  'admin.break_glass:approve',
]

/** 测试中不 mock 查询 Hook 或 API 函数，所有请求经 MSW HTTP 边界。 */
export function renderAdmin(
  ui: ReactNode,
  locale: 'en' | 'zh-CN' = 'en',
  permissions = PERMISSIONS
): ReturnType<typeof render> & { client: QueryClient } {
  useAuthStore.getState().setAuth(USER, 'synthetic-token', 'synthetic-refresh')
  server.use(
    http.get(`${BASE}/admin/session`, () =>
      HttpResponse.json({ userId: USER.id, role: USER.role, permissions })
    )
  )
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, gcTime: 0 }, mutations: { retry: false } },
  })
  const result = render(
    <QueryClientProvider client={client}>
      <NextIntlClientProvider timeZone="UTC" locale={locale} messages={locale === 'en' ? en : zh}>
        {ui}
      </NextIntlClientProvider>
    </QueryClientProvider>
  )
  return { ...result, client }
}
