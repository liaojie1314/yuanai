import { readFileSync } from 'node:fs'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { NextIntlClientProvider } from 'next-intl'
import { afterEach, expect, it, vi } from 'vitest'
import { API_BASE_URL, setTokenGetter } from '@yuanai/core/api'
import { useAuthStore } from '@yuanai/core/stores'
import type { Automation, UserBudget } from '@yuanai/types'

import { server } from '../../../tests/mocks/server'
import en from '../../i18n/locales/en.json'
import UsageCenter from './UsageCenter'

const router = vi.hoisted(() => ({ replace: vi.fn() }))
vi.mock('next/navigation', () => ({ useRouter: () => router }))
const clients: QueryClient[] = []
afterEach(() => {
  clients.splice(0).forEach((client) => client.clear())
})

const BUDGET: UserBudget = {
  monthlyTokenLimit: null,
  monthlyCostCnyLimit: '20.0000',
  dailyCostCnyLimit: null,
  softWarnPercent: 80,
}
const AUTOMATION: Automation = {
  id: 'automation-one',
  userId: 'owner',
  assistantId: 'assistant-one',
  name: 'Daily notes',
  goal: 'Keep this goal',
  model: 'model-one',
  maxSteps: 8,
  timezone: 'UTC',
  status: 'paused',
  budgetPerRunCny: '2.0000',
  budgetDailyCny: null,
  budgetMonthlyCny: '20.0000',
  trigger: {
    id: 'trigger-one',
    automationId: 'automation-one',
    triggerType: 'once',
    cronExpression: null,
    scheduledAt: null,
    nextRunAt: null,
    lastRunAt: null,
    occurrence: 0,
  },
  runs: [],
  createdAt: '',
  updatedAt: '',
}

function start({ failUsage = false, noAutomations = false } = {}): {
  state: { budget: UserBudget; automations: Automation[]; failUsage: boolean }
  requests: string[]
} {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  clients.push(client)
  const requests: string[] = []
  const state = {
    budget: { ...BUDGET },
    automations: noAutomations
      ? []
      : [{ ...AUTOMATION }, { ...AUTOMATION, id: 'automation-two', name: 'Weekly notes' }],
    failUsage,
  }
  server.use(
    http.get(`${API_BASE_URL}/me/usage`, ({ request }) => {
      const params = new URL(request.url).searchParams
      const offset = Number(params.get('offset'))
      requests.push(`usage:${params.get('period')}:${params.get('group_by')}:${offset}`)
      if (state.failUsage) return new HttpResponse(null, { status: 503 })
      return HttpResponse.json({
        period: params.get('period'),
        groupBy: params.get('group_by'),
        since: '2026-11-01T00:00:00Z',
        timezone: 'UTC',
        tokens: 120,
        costCny: '0.123456789',
        reservedTokens: 15,
        reservedCostCny: '0.250000000',
        runs: 2,
        toolCalls: 3,
        storageBytes: 123,
        breakdownTotal: 22,
        breakdown: Array.from({ length: 22 }, (_, index) => ({
          key: `model-${index}`,
          label: `Model ${index}`,
          tokens: 1,
          costCny: '0.000000001',
        })).slice(offset, offset + 20),
      })
    }),
    http.get(`${API_BASE_URL}/me/budgets`, () => {
      requests.push('budgets')
      return HttpResponse.json(state.budget)
    }),
    http.get(`${API_BASE_URL}/automations`, () => HttpResponse.json(state.automations))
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
        <UsageCenter />
      </NextIntlClientProvider>
    </QueryClientProvider>
  )
  return { state, requests }
}

it('英文界面保留费用精度、预留和实际占用，并使用主题变量', async () => {
  start()
  expect(await screen.findByRole('table', { name: 'Recorded cost breakdown' })).toBeVisible()
  expect(screen.getByText('¥0.123456789')).toBeVisible()
  expect(screen.getAllByText('¥0.000000001')).toHaveLength(20)
  expect(screen.getByText('¥0.25')).toBeVisible()
  expect(screen.getByText('15 tokens reserved')).toBeVisible()
  expect(screen.getByText('123 B')).toBeVisible()
  expect(screen.getByRole('link', { name: 'Agent settings' })).toHaveAttribute(
    'href',
    '/settings/agent'
  )
  expect(screen.getByText(en.usage.coverageNote)).toBeVisible()
  const css = readFileSync('src/components/agent/usage.css', 'utf8')
  expect(css).toContain('var(--surface)')
  expect(css).toContain('var(--error)')
  expect(css).not.toMatch(/#[\da-f]{3,8}\b/i)
})

it('个人预算的零额度、精确金额和 null 清空送达 HTTP，保存后刷新用量与配置', async () => {
  const user = userEvent.setup()
  const { state, requests } = start()
  const expected: UserBudget = {
    monthlyTokenLimit: 0,
    monthlyCostCnyLimit: '0',
    dailyCostCnyLimit: '1.2345',
    softWarnPercent: 75,
  }
  const patches: unknown[] = []
  server.use(
    http.put(`${API_BASE_URL}/me/budgets`, async ({ request }) => {
      patches.push(await request.json())
      state.budget = { ...expected, monthlyCostCnyLimit: patches.length === 1 ? '0' : null }
      return HttpResponse.json(state.budget)
    })
  )
  const form = await screen.findByRole('form', { name: 'Personal limits' })
  await user.clear(within(form).getByLabelText('Monthly cost limit (CNY)'))
  await user.type(within(form).getByLabelText('Monthly cost limit (CNY)'), '0')
  await user.type(within(form).getByLabelText('Monthly token limit'), '0')
  await user.type(within(form).getByLabelText('Daily cost limit (CNY)'), '1.2345')
  await user.clear(within(form).getByLabelText('Warn at (%)'))
  await user.type(within(form).getByLabelText('Warn at (%)'), '75')
  await user.click(within(form).getByRole('button', { name: 'Save personal limits' }))
  expect(await screen.findByText(en.usage.saved)).toBeVisible()
  expect(patches[0]).toEqual(expected)
  expect(requests.filter((entry) => entry === 'budgets').length).toBeGreaterThan(1)
  expect(requests.filter((entry) => entry.startsWith('usage:')).length).toBeGreaterThan(1)
  const refreshed = screen.getByRole('form', { name: 'Personal limits' })
  expect(within(refreshed).getByLabelText('Monthly token limit')).toHaveValue(0)
  await user.clear(within(refreshed).getByLabelText('Monthly cost limit (CNY)'))
  await user.click(within(refreshed).getByRole('button', { name: 'Save personal limits' }))
  await waitFor(() => expect(patches[1]).toEqual({ ...expected, monthlyCostCnyLimit: null }))
})

it('自动化只提交选中对象的三个预算，不改变状态、目标或模型', async () => {
  const user = userEvent.setup()
  const { state } = start()
  let patch: unknown
  const expected = { budgetPerRunCny: '0', budgetDailyCny: '1.2345', budgetMonthlyCny: null }
  server.use(
    http.patch(`${API_BASE_URL}/automations/automation-two`, async ({ request }) => {
      patch = await request.json()
      state.automations = state.automations.map((entry) =>
        entry.id === 'automation-two' ? { ...entry, ...expected } : entry
      )
      return HttpResponse.json(state.automations[1])
    })
  )
  await user.selectOptions(await screen.findByLabelText('Choose an automation'), 'automation-two')
  const form = screen.getByRole('form', { name: 'Automation limits' })
  await user.clear(within(form).getByLabelText('Per-run limit (CNY)'))
  await user.type(within(form).getByLabelText('Per-run limit (CNY)'), '0')
  await user.type(within(form).getByLabelText('Automation daily limit (CNY)'), '1.2345')
  await user.clear(within(form).getByLabelText('Automation monthly limit (CNY)'))
  await user.click(within(form).getByRole('button', { name: 'Save automation limits' }))
  expect(await screen.findByText(en.usage.automationSaved)).toBeVisible()
  expect(patch).toEqual(expected)
  expect(state.automations[1]).toMatchObject({
    status: 'paused',
    goal: 'Keep this goal',
    model: 'model-one',
  })
  expect(screen.getByLabelText('Per-run limit (CNY)')).toHaveValue(0)
})

it('保存失败不清空草稿、不报告成功，并允许重试', async () => {
  const user = userEvent.setup()
  start()
  server.use(http.put(`${API_BASE_URL}/me/budgets`, () => new HttpResponse(null, { status: 503 })))
  const form = await screen.findByRole('form', { name: 'Personal limits' })
  await user.type(within(form).getByLabelText('Daily cost limit (CNY)'), '3.2500')
  await user.click(within(form).getByRole('button', { name: 'Save personal limits' }))
  expect(await screen.findByRole('alert')).toHaveTextContent(en.errors.generic)
  expect(screen.getByLabelText('Daily cost limit (CNY)')).toHaveValue(3.25)
  expect(screen.getByRole('button', { name: 'Save personal limits' })).toBeEnabled()
  expect(screen.queryByText(en.usage.saved)).not.toBeInTheDocument()
})

it('翻页与分组使用服务端参数，切换周期后回到第一页', async () => {
  const user = userEvent.setup()
  const { requests } = start()
  await screen.findByText('Model 0')
  await user.click(screen.getByRole('button', { name: 'Next' }))
  expect(await screen.findByText('Model 20')).toBeVisible()
  expect(requests).toContain('usage:month:model:20')
  await user.click(screen.getByRole('button', { name: 'Today' }))
  expect(await screen.findByText('Model 0')).toBeVisible()
  expect(requests).toContain('usage:today:model:0')
  await user.click(screen.getByRole('button', { name: 'Assistant' }))
  await waitFor(() => expect(requests).toContain('usage:today:assistant:0'))
  expect(screen.getByRole('button', { name: 'Previous' })).toBeDisabled()
})

it('读取失败有重试，自动化空态提供已有管理入口', async () => {
  const user = userEvent.setup()
  const { state } = start({ failUsage: true, noAutomations: true })
  expect(await screen.findByRole('alert')).toHaveTextContent(en.errors.generic)
  expect(screen.getByText(en.usage.noAutomations)).toBeVisible()
  expect(screen.getByRole('link', { name: 'Manage automations' })).toHaveAttribute(
    'href',
    '/agent/automations'
  )
  state.failUsage = false
  await user.click(screen.getByRole('button', { name: 'Refresh' }))
  expect(await screen.findByText('Model 0')).toBeVisible()
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
})
