import { expect } from '@playwright/test'
import type { Page } from '@playwright/test'

/** 从私有页面走真实密码登录；只向用例返回令牌，不输出凭据。 */
export async function loginRealUser(
  page: Page,
  email: string,
  password: string,
  destination: string
): Promise<string> {
  await page.goto(destination)
  await expect(page).toHaveURL(/\/login\?from=/)
  await page.locator('input[type="email"]').fill(email)
  await page.locator('input[type="password"]').fill(password)
  const response = page.waitForResponse(
    (entry) => entry.url().endsWith('/auth/login') && entry.request().method() === 'POST'
  )
  await page.locator('button[type="submit"]').click()
  const login: unknown = await (await response).json()
  if (
    !login ||
    typeof login !== 'object' ||
    !('access_token' in login) ||
    typeof login.access_token !== 'string' ||
    !login.access_token
  )
    throw new Error('合成账户未获得正常登录凭据')
  return login.access_token
}
