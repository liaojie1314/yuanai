import { readFileSync } from 'node:fs'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { NextIntlClientProvider } from 'next-intl'
import { beforeEach, expect, it } from 'vitest'
import { API_BASE_URL } from '@yuanai/core/api'
import { useAuthStore } from '@yuanai/core/stores'

import { server } from '../../../tests/mocks/server'
import en from '../../i18n/locales/en.json'
import AgentSettings from './AgentSettings'

const choices = [
  { id: 'first', name: 'Work', defaultModel: 'model-one', isDefault: false },
  { id: 'second', name: 'Personal', defaultModel: 'model-two', isDefault: true },
]

beforeEach(() => {
  useAuthStore.getState().setAccessToken('test-token')
  window.localStorage.removeItem('yuanai-agent-enabled')
})

function start(): QueryClient {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  server.use(http.get(`${API_BASE_URL}/agent/assistants`, () => HttpResponse.json(choices)))
  render(
    <QueryClientProvider client={client}>
      <NextIntlClientProvider locale="en" timeZone="UTC" messages={en}>
        <AgentSettings />
      </NextIntlClientProvider>
    </QueryClientProvider>
  )
  return client
}

it('按后端默认项初始化，保存仅修改默认标记并刷新同一查询', async () => {
  const user = userEvent.setup()
  const client = start()
  await waitFor(() => expect(screen.getByLabelText('Default assistant')).toHaveValue('second'))
  let body: unknown
  server.use(
    http.patch(`${API_BASE_URL}/agent/assistants/first`, async ({ request }) => {
      body = await request.json()
      const updated = choices.map((entry) => ({ ...entry, isDefault: entry.id === 'first' }))
      server.use(http.get(`${API_BASE_URL}/agent/assistants`, () => HttpResponse.json(updated)))
      return HttpResponse.json(updated[0])
    })
  )
  await user.selectOptions(screen.getByLabelText('Default assistant'), 'first')
  await user.click(screen.getByRole('checkbox', { name: 'Show Agent mode in chat' }))
  await user.click(screen.getByRole('button', { name: 'Save settings' }))
  expect(await screen.findByRole('status')).toHaveTextContent('Settings saved.')
  expect(body).toEqual({ isDefault: true })
  expect(window.localStorage.getItem('yuanai-agent-enabled')).toBe('1')
  expect(client.getQueryData(['assistants'])).toEqual([
    { ...choices[0], isDefault: true },
    { ...choices[1], isDefault: false },
  ])
  expect(screen.getByText('This is your default assistant')).toBeVisible()
  client.clear()
})

it('保存失败保留原偏好和未保存选择，展示错误并允许重试', async () => {
  const user = userEvent.setup()
  const client = start()
  server.use(
    http.patch(`${API_BASE_URL}/agent/assistants/first`, () =>
      HttpResponse.json({ detail: 'ASSISTANT_NOT_FOUND' }, { status: 404 })
    )
  )
  await screen.findByRole('option', { name: 'Work' })
  await user.selectOptions(screen.getByLabelText('Default assistant'), 'first')
  await user.click(screen.getByRole('checkbox'))
  await user.click(screen.getByRole('button', { name: 'Save settings' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('That assistant no longer exists.')
  expect(window.localStorage.getItem('yuanai-agent-enabled')).toBeNull()
  expect(screen.getByLabelText('Default assistant')).toHaveValue('first')
  expect(screen.getByRole('button', { name: 'Save settings' })).toBeEnabled()
  expect(screen.queryByRole('status')).not.toBeInTheDocument()
  client.clear()
})

it('无助理时不能保存，状态颜色与焦点使用主题变量', async () => {
  const client = start()
  server.use(http.get(`${API_BASE_URL}/agent/assistants`, () => HttpResponse.json([])))
  await client.invalidateQueries({ queryKey: ['assistants'] })
  expect(await screen.findByText(en.agentSettings.empty)).toBeVisible()
  expect(screen.getByRole('button', { name: 'Save settings' })).toBeDisabled()
  const css = readFileSync('src/components/agent/agent.css', 'utf8')
  expect(css).toContain(".agent-settings-feedback[role='alert']")
  expect(css).toContain('color-mix(in srgb, var(--error) 50%, var(--fg))')
  client.clear()
})
