import '@testing-library/jest-dom/vitest'
import { cleanup, configure } from '@testing-library/react'
import { afterAll, afterEach, beforeAll, vi } from 'vitest'
import { setupServer } from 'msw/node'
import { setApiBaseUrl, setTokenGetter, setRefreshTokenGetter } from '@yuanai/core/api'
import { useAuthStore } from '@yuanai/core/stores'

/** 组件测试经过真实共享 HTTP client。 */
export const server = setupServer()
// 管理操作按钮要等 /admin/session 权限回包后才渲染；并发跑覆盖率时 1 秒默认等待会偶发超时。
configure({ asyncUtilTimeout: 5_000 })
setApiBaseUrl('http://localhost:8000/api/v1')
setTokenGetter(() => useAuthStore.getState().accessToken)
setRefreshTokenGetter(() => null)
beforeAll(() => server.listen({ onUnhandledRequest: 'error' }))
afterEach(() => {
  cleanup()
  server.resetHandlers()
  localStorage.clear()
  vi.useRealTimers()
})
afterAll(() => server.close())
Object.defineProperty(HTMLDialogElement.prototype, 'showModal', {
  value(this: HTMLDialogElement) {
    this.setAttribute('open', '')
  },
})
Object.defineProperty(HTMLDialogElement.prototype, 'close', {
  value(this: HTMLDialogElement) {
    this.removeAttribute('open')
  },
})
Object.defineProperty(window, 'matchMedia', {
  value: () => ({ matches: false, addEventListener: vi.fn(), removeEventListener: vi.fn() }),
})
vi.mock('next/navigation', () => ({
  useRouter: () => ({ replace: vi.fn() }),
  usePathname: () => '/overview',
}))
