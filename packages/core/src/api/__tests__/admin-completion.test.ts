import { http, HttpResponse } from 'msw'
import { expect, it } from 'vitest'

import { server } from '../../../tests/mocks/server'
import { listAuditEvents, listBreakGlass, listNodes } from '../admin'
import { API_BASE_URL } from '../client'

it('审计人员时间筛选与紧急工单分页经过真实 HTTP client', async () => {
  server.use(
    http.get(`${API_BASE_URL}/admin/audit-log`, ({ request }) => {
      const params = new URL(request.url).searchParams
      expect(params.get('actor_user_id')).toBe('user-one')
      expect(params.get('since')).toBe('2026-11-01T00:00:00Z')
      return HttpResponse.json({ events: [], total: 0, chainValid: true })
    }),
    http.get(`${API_BASE_URL}/admin/break-glass`, ({ request }) => {
      const params = new URL(request.url).searchParams
      expect(params.get('status')).toBe('pending')
      expect(params.get('offset')).toBe('20')
      return HttpResponse.json({ requests: [], total: 20 })
    }),
    http.get(`${API_BASE_URL}/admin/nodes`, () =>
      HttpResponse.json({
        nodes: [
          {
            id: 'n',
            name: 'Node',
            status: 'online',
            appVersion: '0.2',
            protocolVersion: null,
            requiredProtocolVersion: '1',
            activeJobCount: 0,
            currentJobs: [],
          },
        ],
      })
    )
  )
  expect(
    (await listAuditEvents('', 20, 0, { actorUserId: 'user-one', since: '2026-11-01T00:00:00Z' }))
      .chainValid
  ).toBe(true)
  expect((await listBreakGlass('pending', 20, 20)).total).toBe(20)
  expect((await listNodes()).nodes[0]?.protocolVersion).toBeNull()
})
