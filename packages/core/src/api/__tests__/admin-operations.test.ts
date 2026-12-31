import type { InternalAxiosRequestConfig } from 'axios'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'

import * as adminApi from '../admin'
import { apiClient } from '../client'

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

describe('admin operations api wrappers', () => {
  it('queries and mutates users, tenants and feature flags', async () => {
    nextResponse = { users: [], total: 0 }
    await expect(adminApi.listAdminUsers('alice', 20, 10)).resolves.toEqual({ users: [], total: 0 })
    expect(lastRequest()).toMatchObject({
      method: 'get',
      url: '/admin/users',
      params: { q: 'alice', limit: 20, offset: 10 },
    })

    nextResponse = undefined
    await adminApi.patchAdminUser('user-1', { role: 'operator', isActive: false })
    expect(lastRequest()).toMatchObject({ method: 'patch', url: '/admin/users/user-1' })

    nextResponse = { tenants: [] }
    await expect(adminApi.listTenants()).resolves.toEqual({ tenants: [] })
    expect(lastRequest()).toMatchObject({ method: 'get', url: '/admin/tenants' })

    nextResponse = { flags: [] }
    await expect(adminApi.listFeatureFlags()).resolves.toEqual({ flags: [] })
    expect(lastRequest()).toMatchObject({ method: 'get', url: '/admin/feature-flags' })
  })

  it('covers model pricing, usage cost and safety events queries', async () => {
    nextResponse = { configs: [], catalog: [] }
    await expect(adminApi.listModelConfigs()).resolves.toEqual({ configs: [], catalog: [] })
    expect(lastRequest()).toMatchObject({ method: 'get', url: '/admin/models' })

    nextResponse = undefined
    await adminApi.putModelPrice('deepseek-v4-flash', { input: 1, output: 2 })
    expect(lastRequest()).toMatchObject({
      method: 'post',
      url: '/admin/models/deepseek-v4-flash/prices',
    })

    nextResponse = { groupBy: 'model', since: '2026-01-01', rows: [] }
    await expect(adminApi.getUsageCost('model', 7)).resolves.toEqual({
      groupBy: 'model',
      since: '2026-01-01',
      rows: [],
    })
    expect(lastRequest()).toMatchObject({
      method: 'get',
      url: '/admin/usage/cost',
      params: { group_by: 'model', days: 7 },
    })

    nextResponse = { events: [] }
    await expect(adminApi.listSafetyEvents('policy_denied', 'warning', 25, 5)).resolves.toEqual({
      events: [],
    })
    expect(lastRequest()).toMatchObject({
      method: 'get',
      url: '/admin/safety-events',
      params: { kind: 'policy_denied', severity: 'warning', limit: 25, offset: 5 },
    })
  })

  it('covers node revocation, automation summary and break-glass lifecycle', async () => {
    nextResponse = undefined
    await adminApi.revokeNode('node-1')
    expect(lastRequest()).toMatchObject({ method: 'post', url: '/admin/nodes/node-1/revoke' })

    nextResponse = { automations: [] }
    await expect(adminApi.listAdminAutomations(50, 0)).resolves.toEqual({ automations: [] })
    expect(lastRequest()).toMatchObject({
      method: 'get',
      url: '/admin/automations',
      params: { limit: 50, offset: 0 },
    })

    const body = {
      targetUserId: 'user-1',
      ticket: 'INC-1',
      reason: 'diagnose incident',
      fields: ['error_message'],
      durationMinutes: 15,
    }
    nextResponse = { id: 'bg-1' }
    await expect(adminApi.requestBreakGlass(body)).resolves.toEqual({ id: 'bg-1' })
    expect(lastRequest()).toMatchObject({ method: 'post', url: '/admin/break-glass' })
    expect(JSON.parse(String(lastRequest()?.data))).toEqual(body)

    nextResponse = { id: 'bg-1', status: 'approved' }
    await expect(adminApi.approveBreakGlass('bg-1', '123456')).resolves.toEqual({
      id: 'bg-1',
      status: 'approved',
    })
    expect(lastRequest()).toMatchObject({
      method: 'post',
      url: '/admin/break-glass/bg-1/approve',
    })

    nextResponse = undefined
    await adminApi.revokeBreakGlass('bg-1')
    expect(lastRequest()).toMatchObject({
      method: 'post',
      url: '/admin/break-glass/bg-1/revoke',
    })
  })

  it('covers MCP management and execution snapshot endpoints', async () => {
    nextResponse = { id: 'mcp-1', status: 'active' }
    await expect(adminApi.manageAdminMcp('mcp-1', 'test')).resolves.toEqual({
      id: 'mcp-1',
      status: 'active',
    })
    expect(lastRequest()).toMatchObject({
      method: 'post',
      url: '/admin/mcp-servers/mcp-1/test',
    })

    nextResponse = undefined
    await adminApi.deleteAdminMcp('mcp-1')
    expect(lastRequest()).toMatchObject({ method: 'delete', url: '/admin/mcp-servers/mcp-1' })

    nextResponse = { id: 'exec-1', status: 'succeeded' }
    await expect(adminApi.getAdminExecution('exec-1')).resolves.toEqual({
      id: 'exec-1',
      status: 'succeeded',
    })
    expect(lastRequest()).toMatchObject({
      method: 'get',
      url: '/admin/tool-executions/exec-1',
    })
  })
})
