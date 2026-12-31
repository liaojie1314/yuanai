/** 诊断 hooks 在 HTTP 边界验证查询门禁与敏感缓存释放。 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, renderHook, waitFor } from '@testing-library/react'
import { HttpResponse, http } from 'msw'
import type { ReactNode } from 'react'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'

import { server } from '../../../tests/mocks/server'
import { API_BASE_URL } from '../../api/client'
import { useAuthStore } from '../../stores/auth.store'
import { useRevokeMyDiagnostics, useRunDiagnostic, useRetryRunStep } from '../useGovernance'

function provider(client: QueryClient): ({ children }: { children: ReactNode }) => ReactNode {
  return ({ children }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>
}

beforeEach(() => {
  useAuthStore.getState().setAccessToken('test-token')
})
afterEach(() => {
  useAuthStore.getState().clearAuth()
})

describe('诊断授权消费者', () => {
  it('读取精确 Run，卸载后不保留授权内容', async () => {
    server.use(
      http.get(`${API_BASE_URL}/admin/agent-runs/source/diagnostic`, () =>
        HttpResponse.json({
          run: {
            id: 'source',
            status: 'failed',
            model: 'deepseek-v4-flash',
            goalHash: 'hash',
            goalStructure: 'str',
            estimatedCostCny: 0,
            reservedTokens: 0,
            reservedCostCny: 0,
          },
          timeline: [],
          steps: [],
          tools: [],
        })
      )
    )
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const query = renderHook(() => useRunDiagnostic('source'), { wrapper: provider(client) })
    await waitFor(() => expect(query.result.current.data?.run.id).toBe('source'))
    query.unmount()
    await waitFor(() =>
      expect(client.getQueryData(['admin', 'diagnostic', 'source'])).toBeUndefined()
    )
  })

  it('撤销授权删除诊断缓存，安全重试返回新 Run', async () => {
    server.use(
      http.post(`${API_BASE_URL}/me/diagnostics/grant/revoke`, () =>
        HttpResponse.json({
          id: 'grant',
          runId: 'source',
          fields: ['arguments'],
          durationMinutes: 15,
          expiresAt: null,
          status: 'revoked',
          ticket: 'user-grant',
        })
      ),
      http.post(`${API_BASE_URL}/admin/agent-runs/source/steps/1/retry`, () =>
        HttpResponse.json({
          runId: 'replacement',
          status: 'succeeded',
        })
      )
    )
    const client = new QueryClient({
      defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    })
    client.setQueryData(['admin', 'diagnostic', 'source'], { content: 'sensitive' })
    const wrapper = provider(client)
    const revoke = renderHook(() => useRevokeMyDiagnostics(), { wrapper })
    await act(async () => {
      await revoke.result.current.mutateAsync('grant')
    })
    expect(client.getQueryData(['admin', 'diagnostic', 'source'])).toBeUndefined()
    const retry = renderHook(() => useRetryRunStep('source'), { wrapper })
    await act(async () => {
      expect(await retry.result.current.mutateAsync(1)).toEqual({
        runId: 'replacement',
        status: 'succeeded',
      })
    })
  })

  it('未认证或没有目标 Run 时禁用查询', () => {
    useAuthStore.getState().clearAuth()
    const client = new QueryClient()
    const query = renderHook(() => useRunDiagnostic(null), { wrapper: provider(client) })
    expect(query.result.current.fetchStatus).toBe('idle')
    expect(query.result.current.data).toBeUndefined()
  })
})
