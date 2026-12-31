import { expect, test } from '@playwright/test'
import { loginRealUser } from './real-auth'

const email = process.env['AGENT_SETTINGS_E2E_EMAIL']
const password = process.env['AGENT_SETTINGS_E2E_PASSWORD']
const apiURL = process.env['NEXT_PUBLIC_API_URL'] ?? 'http://localhost:8000/api/v1'
const executablePath = process.env['PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH']

test.use({
  viewport: { width: 1440, height: 900 },
  trace: 'off',
  video: 'off',
  screenshot: 'off',
  ...(executablePath ? { launchOptions: { executablePath } } : {}),
})

interface AssistantChoice {
  id: string
  defaultModel: string
  isDefault: boolean
}

function assistantChoices(value: unknown): AssistantChoice[] {
  if (!Array.isArray(value)) throw new Error('助理接口没有返回列表')
  return value.map((entry: unknown) => {
    if (
      !entry ||
      typeof entry !== 'object' ||
      !('id' in entry) ||
      typeof entry.id !== 'string' ||
      !('defaultModel' in entry) ||
      typeof entry.defaultModel !== 'string' ||
      !('isDefault' in entry) ||
      typeof entry.isDefault !== 'boolean'
    )
      throw new Error('助理摘要缺少必需字段')
    return { id: entry.id, defaultModel: entry.defaultModel, isDefault: entry.isDefault }
  })
}

test('默认助理设置保存到真实后端并在刷新后保持', async ({ page, request }) => {
  test.skip(!email || !password, '需要隔离真实后端的合成用户')
  if (!email || !password) return
  test.setTimeout(90000)
  expect(['localhost', '127.0.0.1']).toContain(new URL(apiURL).hostname)
  const errors: string[] = []
  page.on('pageerror', (error) => errors.push(error.message))
  page.on('console', (message) => {
    if (message.type() === 'error') errors.push(message.text())
  })
  const token = await loginRealUser(page, email, password, '/settings/agent')
  const headers = { Authorization: `Bearer ${token}` }
  await expect(page).toHaveURL(/\/settings\/agent$/)
  const listed = await request.get(`${apiURL}/agent/assistants`, { headers })
  expect(listed.status()).toBe(200)
  const original = assistantChoices(await listed.json()).find((entry) => entry.isDefault)
  if (!original) throw new Error('合成账户没有默认助理')
  const created = await request.post(`${apiURL}/agent/assistants`, {
    headers,
    data: { name: '预算验收助理', defaultModel: original.defaultModel },
  })
  expect(created.status()).toBe(201)
  const [added] = assistantChoices([await created.json()])
  if (!added) throw new Error('没有获得新助理标识')
  try {
    await page.reload()
    await page.locator('#agent-assistant').selectOption(added.id)
    const enabled = await page.getByRole('checkbox').isChecked()
    await page.getByRole('button', { name: '保存设置' }).click()
    await expect
      .poll(async () => {
        const response = await request.get(`${apiURL}/agent/assistants`, { headers })
        return assistantChoices(await response.json()).find((entry) => entry.id === added.id)
          ?.isDefault
      })
      .toBe(true)
    await page.reload()
    await expect(page.locator('#agent-assistant')).toHaveValue(added.id)
    await expect(page.getByRole('checkbox')).toBeChecked({ checked: enabled })
    await expect(page.getByRole('heading', { name: 'Agent 设置' })).toBeVisible()
    await page.screenshot({
      path: test.info().outputPath('web-agent-settings.png'),
      fullPage: true,
    })
    await page.evaluate(() => {
      document.documentElement.setAttribute('data-theme', 'dark')
    })
    await page.setViewportSize({ width: 390, height: 844 })
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)
    ).toBe(true)
    await page.screenshot({
      path: test.info().outputPath('web-agent-settings-dark-mobile.png'),
      fullPage: true,
    })
    expect(errors).toEqual([])
  } finally {
    await request.patch(`${apiURL}/agent/assistants/${original.id}`, {
      headers,
      data: { isDefault: true },
    })
    await request.delete(`${apiURL}/agent/assistants/${added.id}`, { headers })
  }
})
