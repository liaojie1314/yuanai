/** 后台工具动作与真实权限会话使用共享 HTTP 契约。 */
import { HttpResponse, http } from 'msw'
import { expect, it } from 'vitest'

import { server } from '../../../tests/mocks/server'
import { enableAdminMcp, getAdminSession, getAdminTools, setAdminToolEnabled } from '../admin'
import { API_BASE_URL } from '../client'

it('从后端获取权限并显式提交工具选择', async () => {
  server.use(
    http.get(`${API_BASE_URL}/admin/session`, () =>
      HttpResponse.json({
        userId: 'operator',
        role: 'operator',
        permissions: ['admin.tools:write'],
      })
    ),
    http.get(`${API_BASE_URL}/admin/tools`, () =>
      HttpResponse.json({
        tools: [{ name: 'calculate', enabled: false, dataRegion: null }],
        servers: [],
      })
    ),
    http.patch(`${API_BASE_URL}/admin/tools/calculate`, async ({ request }) => {
      expect(await request.json()).toEqual({ enabled: true })
      return new HttpResponse(null, { status: 204 })
    }),
    http.post(`${API_BASE_URL}/admin/mcp-servers/server/enable`, async ({ request }) => {
      expect(await request.json()).toEqual({ enabledTools: ['lookup'] })
      return HttpResponse.json({ id: 'server', enabledTools: ['lookup'] })
    })
  )
  expect((await getAdminSession()).permissions).toEqual(['admin.tools:write'])
  expect((await getAdminTools()).tools[0]?.enabled).toBe(false)
  expect((await getAdminTools()).tools[0]?.dataRegion).toBeNull()
  await setAdminToolEnabled('calculate', true)
  expect((await enableAdminMcp('server', ['lookup'])).enabledTools).toEqual(['lookup'])
})
