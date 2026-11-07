import { afterEach, expect, it, vi } from 'vitest'

import AdminAgentRunsPage from './page'

const { redirect } = vi.hoisted(() => ({
  redirect: vi.fn((path: string): never => {
    throw new Error(path)
  }),
}))
vi.mock('next/navigation', () => ({ redirect }))
afterEach(() => {
  vi.unstubAllEnvs()
  vi.clearAllMocks()
})

it('旧管理入口只转到固定后台路径，去除配置中的凭据和查询参数', () => {
  vi.stubEnv('ADMIN_URL', 'https://user:secret@admin.example.test/ignored?token=not-forwarded')
  expect(() => AdminAgentRunsPage()).toThrow('https://admin.example.test/agent-runs')
  expect(redirect).toHaveBeenCalledWith('https://admin.example.test/agent-runs')
})
