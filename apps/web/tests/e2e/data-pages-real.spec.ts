import { expect, test } from '@playwright/test'
import { loginRealUser } from './real-auth'

const email = process.env['DATA_E2E_EMAIL']
const password = process.env['DATA_E2E_PASSWORD']
const executablePath = process.env['PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH']
test.use({
  viewport: { width: 1440, height: 900 },
  trace: 'off',
  video: 'off',
  screenshot: 'off',
  ...(executablePath ? { launchOptions: { executablePath } } : {}),
})

test('真实数据页面在数据加载完成后取整页双语与窄屏截图', async ({ page, context, baseURL }) => {
  test.skip(!email || !password, '需要已完成数据功能验收的专属合成账户')
  if (!email || !password || !baseURL) return
  await context.addCookies([{ name: 'NEXT_LOCALE', value: 'zh-CN', url: baseURL }])
  await page.addInitScript(() => {
    if (!localStorage.getItem('theme')) localStorage.setItem('theme', 'light')
  })
  await loginRealUser(page, email, password, '/agent/data')
  await expect(page.getByRole('button', { name: '保存保留期限' })).toBeVisible()
  await expect(page.getByRole('progressbar').first()).toBeVisible()
  await expect(page.getByText('加载中…', { exact: true })).toHaveCount(0)
  await page.screenshot({ path: test.info().outputPath('web-data-center.png'), fullPage: true })
  await page.getByRole('link', { name: '设备与本机数据' }).click()
  await expect(page.getByText('Synthetic offline workstation')).toBeVisible()
  await expect(page.getByRole('progressbar').first()).toBeVisible()
  await page.screenshot({ path: test.info().outputPath('web-devices-center.png'), fullPage: true })
  await context.addCookies([{ name: 'NEXT_LOCALE', value: 'en', url: baseURL }])
  await page.evaluate(() => localStorage.setItem('theme', 'dark'))
  await page.reload()
  await page.setViewportSize({ width: 390, height: 844 })
  await expect(page.getByText('Synthetic offline workstation')).toBeVisible()
  await expect(page.getByRole('progressbar').first()).toBeVisible()
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark')
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(
    true
  )
  await page.screenshot({
    path: test.info().outputPath('web-devices-center-dark-mobile.png'),
    fullPage: true,
  })
  await page.getByRole('link', { name: 'Data export and deletion' }).click()
  await expect(page.getByRole('button', { name: 'Save retention' })).toBeVisible()
  await expect(page.getByRole('progressbar').first()).toBeVisible()
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(
    true
  )
  await page.screenshot({
    path: test.info().outputPath('web-data-center-dark-mobile.png'),
    fullPage: true,
  })
})
