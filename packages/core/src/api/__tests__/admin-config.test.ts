/** 治理配置客户端不丢弃显式 null。 */
import { HttpResponse, http } from 'msw'
import { expect, it } from 'vitest'

import { server } from '../../../tests/mocks/server'
import { updateFeatureFlag, updateModelConfig } from '../admin'
import { API_BASE_URL } from '../client'

it('模型和开关的清除请求保留 null 而非省略字段', async () => {
  server.use(
    http.put(`${API_BASE_URL}/admin/models/model`, async ({ request }) => {
      expect(await request.json()).toEqual({ dailyTokenLimit: null, fallbackModelKey: null })
      return new HttpResponse(null, { status: 204 })
    }),
    http.put(`${API_BASE_URL}/admin/feature-flags/flag`, async ({ request }) => {
      expect(await request.json()).toEqual({ rolloutPercent: null, userIds: null })
      return new HttpResponse(null, { status: 204 })
    })
  )
  await updateModelConfig('model', { dailyTokenLimit: null, fallbackModelKey: null })
  await updateFeatureFlag('flag', { rolloutPercent: null, userIds: null })
})
