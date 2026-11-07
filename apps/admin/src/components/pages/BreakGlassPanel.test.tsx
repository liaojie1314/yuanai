import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { expect, it } from 'vitest'

import { USER } from '../../../tests/fixtures'
import { BASE, renderAdmin } from '../../../tests/render'
import { server } from '../../../tests/setup'
import { BreakGlassPanel } from './BreakGlassPanel'

const request = {
  id: 'request-one',
  targetUserId: 'target-one',
  requestedBy: 'another-operator',
  targetLabel: 'Target person',
  requesterLabel: 'Operator',
  ticket: 'TICKET-1',
  reason: 'Synthetic incident',
  fields: ['arguments'],
  durationMinutes: 5,
  status: 'pending',
  expiresAt: null,
  createdAt: '2026-11-07T00:00:00Z',
}

it('从真实用户搜索创建工单，并由独立批准人携带 TOTP 决定', async () => {
  const bodies: unknown[] = []
  server.use(
    http.get(`${BASE}/admin/break-glass`, () =>
      HttpResponse.json({ requests: [request], total: 1 })
    ),
    http.get(`${BASE}/admin/users`, () =>
      HttpResponse.json({ users: [{ ...USER, id: 'target-one' }], total: 1 })
    ),
    http.post(`${BASE}/admin/break-glass`, async ({ request: incoming }) => {
      bodies.push(await incoming.json())
      return HttpResponse.json(request)
    }),
    http.post(`${BASE}/admin/break-glass/request-one/approve`, async ({ request: incoming }) => {
      bodies.push(await incoming.json())
      return HttpResponse.json({ ...request, status: 'approved' })
    })
  )
  renderAdmin(<BreakGlassPanel />)
  const user = userEvent.setup()
  await user.click(await screen.findByRole('button', { name: 'Request diagnostic access' }))
  await user.selectOptions(
    await screen.findByRole('combobox', { name: 'Target user' }),
    'target-one'
  )
  await user.type(screen.getByRole('textbox', { name: 'Ticket' }), 'TICKET-2')
  await user.type(screen.getByRole('textbox', { name: 'Reason' }), 'Review synthetic issue')
  await user.click(screen.getByRole('button', { name: 'Confirm action' }))
  await waitFor(() =>
    expect(bodies[0]).toMatchObject({
      targetUserId: 'target-one',
      ticket: 'TICKET-2',
      fields: ['arguments'],
      durationMinutes: 15,
    })
  )
  await user.click(screen.getByRole('button', { name: 'Approve access' }))
  await user.type(screen.getByRole('textbox', { name: 'Current six-digit TOTP code' }), '123456')
  await user.click(screen.getByRole('button', { name: 'Confirm action' }))
  await waitFor(() => expect(bodies[1]).toEqual({ totpCode: '123456' }))
})

it('请求人不能自批，operator 没有批准/拒绝/撤销按钮', async () => {
  server.use(
    http.get(`${BASE}/admin/break-glass`, () =>
      HttpResponse.json({ requests: [{ ...request, requestedBy: USER.id }], total: 1 })
    )
  )
  const view = renderAdmin(<BreakGlassPanel />)
  expect(await screen.findByRole('button', { name: 'Approve access' })).toBeDisabled()
  view.unmount()
  renderAdmin(<BreakGlassPanel />, 'en', ['admin.break_glass:request'])
  await screen.findByText('TICKET-1')
  expect(screen.queryByRole('button', { name: 'Approve access' })).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Deny request' })).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Revoke access' })).not.toBeInTheDocument()
})

it('批准人可拒绝或撤销有效申请', async () => {
  const actions: string[] = []
  server.use(
    http.get(`${BASE}/admin/break-glass`, () =>
      HttpResponse.json({ requests: [request], total: 1 })
    ),
    http.post(`${BASE}/admin/break-glass/request-one/:action`, ({ params }) => {
      actions.push(String(params.action))
      return HttpResponse.json(request)
    })
  )
  renderAdmin(<BreakGlassPanel />)
  const user = userEvent.setup()
  await user.click(await screen.findByRole('button', { name: 'Deny request' }))
  await user.click(screen.getByRole('button', { name: 'Confirm action' }))
  await waitFor(() => expect(actions).toContain('deny'))
  await user.click(screen.getByRole('button', { name: 'Revoke access' }))
  await user.click(screen.getByRole('button', { name: 'Confirm action' }))
  await waitFor(() => expect(actions).toContain('revoke'))
})
