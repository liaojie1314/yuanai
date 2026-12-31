import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, it } from 'vitest'

import { renderAdmin } from '../../tests/render'
import { DisplayControls } from './Controls'
import { Providers } from './Providers'

it('图标菜单可用键盘选择主题并归还焦点，语言选择保留选中标记', async () => {
  renderAdmin(
    <Providers>
      <DisplayControls />
    </Providers>
  )
  const user = userEvent.setup()
  const appearance = screen.getByRole('button', { name: '外观' })
  appearance.focus()
  await user.keyboard('{ArrowDown}')
  expect(screen.getByRole('menu', { name: '外观' })).toBeVisible()
  expect(screen.getByRole('menuitemradio', { name: '跟随系统' })).toHaveFocus()
  await user.keyboard('{End}{Enter}')
  expect(localStorage.getItem('yuanai-admin-theme')).toBe('dark')
  expect(document.documentElement.dataset.theme).toBe('dark')
  expect(appearance).toHaveFocus()
  expect(screen.queryByRole('menu')).not.toBeInTheDocument()
  await user.click(screen.getByRole('button', { name: '语言' }))
  expect(screen.getByRole('menuitemradio', { name: '简体中文' })).toHaveAttribute(
    'aria-checked',
    'true'
  )
  await user.click(screen.getByRole('menuitemradio', { name: 'English' }))
  expect(localStorage.getItem('yuanai-admin-locale')).toBe('en')
  await user.click(screen.getByRole('button', { name: 'Appearance' }))
  expect(screen.getByRole('menuitemradio', { name: 'Dark theme' })).toHaveAttribute(
    'aria-checked',
    'true'
  )
  await user.click(screen.getByRole('menuitemradio', { name: 'System theme' }))
  expect(localStorage.getItem('yuanai-admin-theme')).toBe('system')
})

it('Escape、Tab 与点击外部关闭菜单，不丢失键盘焦点', async () => {
  renderAdmin(
    <Providers>
      <DisplayControls />
      <button type="button">After controls</button>
    </Providers>
  )
  const user = userEvent.setup()
  const language = screen.getByRole('button', { name: '语言' })
  await user.click(language)
  await user.keyboard('{Escape}')
  expect(language).toHaveFocus()
  expect(language).toHaveAttribute('aria-expanded', 'false')
  await user.click(language)
  await user.keyboard('{ArrowDown}{ArrowUp}{Home}')
  expect(screen.getByRole('menuitemradio', { name: '简体中文' })).toHaveFocus()
  await user.tab()
  await waitFor(() => expect(screen.queryByRole('menu')).not.toBeInTheDocument())
  expect(screen.getByRole('button', { name: '外观' })).toHaveFocus()
  await user.click(language)
  await user.click(screen.getByRole('button', { name: 'After controls' }))
  expect(screen.queryByRole('menu')).not.toBeInTheDocument()
})
