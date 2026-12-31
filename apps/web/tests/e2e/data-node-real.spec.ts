import { expect, test } from '@playwright/test'
import { loginRealUser } from './real-auth'

const email = process.env['DATA_E2E_EMAIL']
const password = process.env['DATA_E2E_PASSWORD']
const nodeId = process.env['DATA_NODE_E2E_ID']
const nodeName = process.env['DATA_NODE_E2E_NAME']
const apiURL = process.env['NEXT_PUBLIC_API_URL'] ?? 'http://localhost:8000/api/v1'
const executablePath = process.env['PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH']

test.use({
  viewport: { width: 1440, height: 900 },
  trace: 'off',
  video: 'off',
  screenshot: 'off',
  ...(executablePath ? { launchOptions: { executablePath } } : {}),
})

test('真实Web发起指定节点清除并等到实际节点确认后的零占用', async ({
  page,
  context,
  request,
  baseURL,
}) => {
  test.skip(!email || !password || !nodeId || !nodeName, '需要正在运行的隔离签名节点驱动')
  if (!email || !password || !nodeId || !nodeName || !baseURL) return
  test.setTimeout(90000)
  const errors: string[] = []
  page.on('pageerror', (error) => errors.push(error.message))
  page.on('console', (message) => {
    if (message.type() === 'error') errors.push(message.text())
  })
  await context.addCookies([{ name: 'NEXT_LOCALE', value: 'en', url: baseURL }])
  const token = await loginRealUser(page, email, password, '/agent/devices')
  const headers = { Authorization: `Bearer ${token}` }
  const node = page
    .getByRole('listitem')
    .filter({ has: page.getByRole('heading', { name: nodeName, exact: true }) })
  await expect(node.getByText('Stores 1 local memories')).toBeVisible()
  await expect(node.getByRole('button', { name: 'Clear local memories' })).toBeEnabled()
  await page.screenshot({ path: test.info().outputPath('web-devices-online.png'), fullPage: true })
  await node.getByRole('button', { name: 'Clear local memories' }).click()
  const pending = page.waitForResponse(
    (response) =>
      response.url().endsWith(`/me/nodes/${nodeId}/purge-local`) &&
      response.request().method() === 'POST'
  )
  await page.getByRole('dialog').getByRole('button', { name: 'Confirm', exact: true }).click()
  const response = await pending
  expect(response.status()).toBe(202)
  const job: unknown = await response.json()
  if (!job || typeof job !== 'object' || !('id' in job) || typeof job.id !== 'string')
    throw new Error('清除任务没有返回标识')
  await expect
    .poll(
      async () =>
        (await (await request.get(`${apiURL}/me/data/jobs/${job.id}`, { headers })).json()).status,
      { timeout: 30000 }
    )
    .toBe('completed')
  await expect(node.getByText('Stores 0 local memories')).toBeVisible({ timeout: 10000 })
  await expect(node.getByRole('button', { name: 'Clear local memories' })).toBeDisabled()
  expect(errors).toEqual([])
})
