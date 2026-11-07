'use client'

import { useEffect, useState } from 'react'
import type { JSX } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Bot, Check, Save } from 'lucide-react'
import { useTranslations } from 'next-intl'
import { updateAssistant } from '@yuanai/core/api'
import { useAssistants } from '@yuanai/core/hooks'

import { resolveApiErrorMessage } from '@/lib/apiError'
import './agent.css'

/** 保存后端默认助理与本机的聊天模式偏好。 */
export default function AgentSettings(): JSX.Element {
  const t = useTranslations()
  const query = useAssistants()
  const client = useQueryClient()
  const [selected, setSelected] = useState('')
  const [enabled, setEnabled] = useState(false)
  const assistant =
    query.data?.find((item) => item.id === selected) ??
    query.data?.find((item) => item.isDefault) ??
    query.data?.[0]
  const save = useMutation({
    mutationFn: async ({ id, showAgent }: { id: string; showAgent: boolean }) => {
      await updateAssistant(id, { isDefault: true })
      window.localStorage.setItem('yuanai-agent-enabled', showAgent ? '1' : '0')
    },
    onSuccess: () => client.invalidateQueries({ queryKey: ['assistants'] }),
  })
  useEffect(() => {
    setEnabled(window.localStorage.getItem('yuanai-agent-enabled') === '1')
  }, [])
  return (
    <main className="agent-shell">
      <section className="agent-settings-page">
        <header className="agent-page-header">
          <div>
            <span className="agent-eyebrow">{t('agentSettings.preferences')}</span>
            <h1>{t('agentSettings.title')}</h1>
            <p>{t('agentSettings.description')}</p>
          </div>
          <Bot size={28} aria-hidden="true" />
        </header>
        <div className="agent-settings-panel">
          {query.isLoading ? <p role="status">{t('common.loading')}</p> : null}
          {query.isError ? (
            <p className="agent-settings-feedback" role="alert">
              {resolveApiErrorMessage(query.error, t)}
            </p>
          ) : null}
          {query.data?.length === 0 ? <p>{t('agentSettings.empty')}</p> : null}
          <label htmlFor="agent-assistant">{t('agentSettings.defaultAssistant')}</label>
          <select
            id="agent-assistant"
            value={assistant?.id ?? ''}
            disabled={save.isPending || !assistant}
            onChange={(event) => {
              setSelected(event.target.value)
              save.reset()
            }}
          >
            {(query.data ?? []).map((item) => (
              <option key={item.id} value={item.id}>
                {item.name}
              </option>
            ))}
          </select>
          <label className="agent-toggle-row">
            <input
              type="checkbox"
              checked={enabled}
              disabled={save.isPending}
              onChange={(event) => {
                setEnabled(event.target.checked)
                save.reset()
              }}
            />
            {t('agentSettings.showAgent')}
          </label>
          <button
            type="button"
            className="agent-btn agent-settings-save"
            onClick={() => {
              if (assistant) save.mutate({ id: assistant.id, showAgent: enabled })
            }}
            disabled={!assistant || save.isPending || query.isError}
          >
            <Save size={15} aria-hidden="true" />
            {t(save.isPending ? 'agentSettings.saving' : 'agentSettings.save')}
          </button>
          {assistant?.isDefault ? (
            <span className="agent-settings-default">
              <Check size={14} aria-hidden="true" /> {t('agentSettings.isDefault')}
            </span>
          ) : null}
          {save.isError ? (
            <p className="agent-settings-feedback" role="alert">
              {resolveApiErrorMessage(save.error, t)}
            </p>
          ) : null}
          {save.isSuccess ? (
            <p className="agent-settings-feedback" role="status">
              {t('agentSettings.saved')}
            </p>
          ) : null}
        </div>
      </section>
    </main>
  )
}
