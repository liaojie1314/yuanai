import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { NextIntlClientProvider } from 'next-intl'
import { HttpResponse, http } from 'msw'
import { beforeAll, beforeEach, expect, it, vi } from 'vitest'
import type { MePermissionItem } from '@yuanai/types'
import { API_BASE_URL, setTokenGetter } from '@yuanai/core/api'
import { useAuthStore } from '@yuanai/core/stores'

import { server } from '../../../tests/mocks/server'
import en from '../../i18n/locales/en.json'
import PermissionsCenter from './PermissionsCenter'

const navigation = vi.hoisted(() => ({ replace: vi.fn() }))
vi.mock('next/navigation', () => ({ useRouter: () => navigation }))
beforeEach(() => navigation.replace.mockClear())

const BASE = API_BASE_URL
const ITEM: MePermissionItem = {
  id: 'connection-one',
  kind: 'connection',
  name: 'Work calendar',
  scopes: ['read'],
  executionLocation: 'per_tool',
  grantedAt: '2026-11-07T05:00:00Z',
  expiresAt: null,
  lastUsedAt: '2026-11-07T05:00:00Z',
  lastRunId: 'run-one',
  revocable: true,
}
const DEVICE: MePermissionItem = {
  ...ITEM,
  id: 'node-one',
  kind: 'device',
  name: 'Local workstation',
  executionLocation: 'desktop',
  scopes: ['node_grants'],
  lastRunId: null,
}

beforeAll(() => {
  Object.defineProperty(HTMLDialogElement.prototype, 'showModal', {
    configurable: true,
    value: function (this: HTMLDialogElement) {
      this.open = true
    },
  })
  Object.defineProperty(HTMLDialogElement.prototype, 'close', {
    configurable: true,
    value: function (this: HTMLDialogElement) {
      this.open = false
      this.dispatchEvent(new Event('close'))
    },
  })
})

function start(initialItems: MePermissionItem[] = [ITEM, DEVICE]): {
  requests: string[]
  client: QueryClient
} {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  let items = initialItems
  let paused = false
  const requests: string[] = []
  server.use(
    http.get(`${BASE}/me/permissions`, ({ request }) => {
      const params = new URL(request.url).searchParams
      requests.push(`GET:${params.get('kind') ?? 'all'}:${params.get('offset')}`)
      const selected = items.filter(
        (item) => !params.get('kind') || item.kind === params.get('kind')
      )
      const offset = Number(params.get('offset') ?? 0)
      const limit = Number(params.get('limit') ?? 20)
      return HttpResponse.json({
        items: selected.slice(offset, offset + limit),
        total: selected.length,
        agentPaused: paused,
        counts: {
          tool: items.filter((item) => item.kind === 'tool').length,
          connection: items.filter((item) => item.kind === 'connection').length,
          device: items.filter((item) => item.kind === 'device').length,
          memory: items.filter((item) => item.kind === 'memory').length,
          automation: items.filter((item) => item.kind === 'automation').length,
        },
      })
    }),
    http.post(`${BASE}/me/agent-pause`, async ({ request }) => {
      const body: unknown = await request.json()
      expect(body).toEqual({ paused: true })
      paused = true
      requests.push('POST:pause')
      return HttpResponse.json({ agentPaused: true })
    }),
    http.post(`${BASE}/me/revoke-all/:kind`, ({ params }) => {
      const kind = params['kind'] === 'connections' ? 'connection' : 'device'
      const revoked = items.filter((item) => item.kind === kind).length
      items = items.filter((item) => item.kind !== kind)
      requests.push(`POST:${String(params['kind'])}`)
      return HttpResponse.json({ revoked })
    })
  )
  useAuthStore.getState().setAuth(
    {
      id: 'owner',
      username: 'owner',
      email: 'owner@example.test',
      avatarUrl: null,
      createdAt: '',
    },
    'token',
    'refresh'
  )
  setTokenGetter(() => useAuthStore.getState().accessToken)
  render(
    <QueryClientProvider client={client}>
      <NextIntlClientProvider locale="en" timeZone="UTC" messages={en}>
        <PermissionsCenter />
      </NextIntlClientProvider>
    </QueryClientProvider>
  )
  return { requests, client }
}

it('显示授权位置、范围、最近运行和已存在的管理入口', async () => {
  const { client } = start()
  expect(await screen.findByRole('table', { name: 'Authorization records' })).toBeVisible()
  expect(screen.getByRole('link', { name: 'View run' })).toHaveAttribute(
    'href',
    '/agent/runs?run=run-one'
  )
  expect(screen.getByRole('link', { name: 'Manage Work calendar' })).toHaveAttribute(
    'href',
    '/agent/tools'
  )
  expect(screen.getByText('Local device')).toBeVisible()
  expect(screen.getByText('Subject to device grants')).toBeVisible()
  expect(screen.getByRole('button', { name: 'Connections 1' })).toBeVisible()
  const css = readFileSync(resolve('src/components/agent/permissions.css'), 'utf8')
  expect(css).toContain('var(--surface)')
  expect(css).toContain('var(--error)')
  expect(css).not.toMatch(/#[\da-f]{3,8}\b/i)
  client.clear()
})

it('暂停必须确认，取消不发请求，成功后读取后端状态', async () => {
  const user = userEvent.setup()
  const { requests, client } = start()
  await screen.findByText('Work calendar')
  await user.click(screen.getByRole('button', { name: 'Pause all agents' }))
  const confirmation = screen.getByRole('dialog', { name: 'Pause all agents' })
  expect(requests).not.toContain('POST:pause')
  await user.click(within(confirmation).getByRole('button', { name: 'Cancel' }))
  expect(requests).not.toContain('POST:pause')
  await user.click(screen.getByRole('button', { name: 'Pause all agents' }))
  await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Confirm' }))
  expect(await screen.findByRole('button', { name: 'Resume agents' })).toBeVisible()
  expect(requests).toContain('POST:pause')
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  expect(screen.getByRole('status')).toHaveTextContent(en.permissions.pausedNotice)
  client.clear()
})

it('撤销连接后刷新分类与列表，保留设备并显示实际数量', async () => {
  const user = userEvent.setup()
  const { client, requests } = start()
  await screen.findByText('Work calendar')
  await user.click(screen.getByRole('button', { name: 'Revoke all connections' }))
  expect(requests).not.toContain('POST:connections')
  await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Confirm' }))
  await waitFor(() => expect(screen.queryByText('Work calendar')).not.toBeInTheDocument())
  expect(screen.getByText('Local workstation')).toBeVisible()
  expect(await screen.findByRole('status')).toHaveTextContent('Revoked 1 authorization.')
  expect(screen.getByRole('button', { name: 'Connections 0' })).toBeVisible()
  expect(screen.getByRole('button', { name: 'Revoke all connections' })).toBeDisabled()
  await waitFor(() =>
    expect(screen.getByRole('heading', { name: 'Permissions overview' })).toHaveFocus()
  )
  client.clear()
})

it('分页使用后端 offset，筛选会回到第一页并保留真实空态', async () => {
  const user = userEvent.setup()
  const { client, requests } = start(
    Array.from({ length: 22 }, (_, index) => ({
      ...ITEM,
      id: `tool-${index}`,
      name: `Document ${index}`,
      kind: 'tool',
    }))
  )
  await screen.findByText('Document 0')
  await user.click(screen.getByRole('button', { name: 'Next' }))
  expect(await screen.findByText('Document 20')).toBeVisible()
  expect(requests).toContain('GET:all:20')
  expect(screen.getByRole('button', { name: 'Next' })).toBeDisabled()
  await user.click(screen.getByRole('button', { name: 'Connections 0' }))
  expect(await screen.findByText(en.permissions.empty)).toBeVisible()
  expect(requests).toContain('GET:connection:0')
  expect(screen.getByText('Page 1')).toBeVisible()
  client.clear()
})

it('撤销失败保持确认界面并显示可读错误，不能宣称成功', async () => {
  const user = userEvent.setup()
  const { client } = start()
  server.use(
    http.post(`${BASE}/me/revoke-all/devices`, () => new HttpResponse(null, { status: 503 }))
  )
  await screen.findByText('Local workstation')
  await user.click(screen.getByRole('button', { name: 'Revoke all devices' }))
  await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Confirm' }))
  expect(await within(screen.getByRole('dialog')).findByRole('alert')).toHaveTextContent(
    en.errors.generic
  )
  expect(screen.getByText('Local workstation')).toBeVisible()
  expect(screen.queryByRole('status')).not.toBeInTheDocument()
  client.clear()
})

it('读取失败显示错误和重试入口', async () => {
  const { client } = start([])
  server.use(http.get(`${BASE}/me/permissions`, () => new HttpResponse(null, { status: 503 })))
  await client.invalidateQueries({ queryKey: ['me', 'permissions'] })
  expect(await screen.findByRole('alert')).toHaveTextContent(en.errors.generic)
  expect(screen.getByRole('button', { name: 'Refresh' })).toBeEnabled()
  client.clear()
})

it('已恢复的会话可以读取，登录信息清除后返回登录页', async () => {
  const { client } = start()
  await screen.findByText('Work calendar')
  expect(navigation.replace).not.toHaveBeenCalled()
  act(() => useAuthStore.getState().clearAuth())
  await waitFor(() =>
    expect(navigation.replace).toHaveBeenCalledWith('/login?from=/agent/permissions')
  )
  client.clear()
})
