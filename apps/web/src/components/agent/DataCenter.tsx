'use client'

import { useEffect, useRef, useState } from 'react'
import type { FormEvent, JSX } from 'react'
import Link from 'next/link'
import { useRouter } from 'next/navigation'
import { useTranslations } from 'next-intl'
import {
  useDataRetention,
  useDeletionReceipt,
  useRequestDataDelete,
  useRequestDataExport,
} from '@yuanai/core/hooks'
import { useAuthStore } from '@yuanai/core/stores'
import type { DataJob, DataRetention, DataScope } from '@yuanai/types'

import { resolveApiErrorMessage } from '@/lib/apiError'
import DataJobPanel, { DataConfirmDialog, DataJobProgress } from './DataJobPanel'
import './agent.css'
import './permissions.css'
import './data.css'

const SCOPES: readonly DataScope[] = [
  'conversations',
  'runs',
  'memories',
  'knowledge',
  'skills',
  'automations',
  'all_account',
]
const RETENTION_FIELDS = [
  'conversationsDays',
  'screenshotDays',
  'toolLogDays',
  'artifactDays',
] as const
const RECEIPT_KEY = 'yuanai-data-deletion-receipt'
interface Receipt {
  id: string
  token: string
}

function storedReceipt(): Receipt | null {
  try {
    const raw: unknown = JSON.parse(sessionStorage.getItem(RECEIPT_KEY) ?? 'null')
    return typeof raw === 'object' &&
      raw !== null &&
      'id' in raw &&
      typeof raw.id === 'string' &&
      'token' in raw &&
      typeof raw.token === 'string'
      ? { id: raw.id, token: raw.token }
      : null
  } catch {
    return null
  }
}

function RetentionForm({
  policy,
  busy,
  onSave,
}: {
  policy: DataRetention
  busy: boolean
  onSave: (value: DataRetention) => void
}): JSX.Element {
  const t = useTranslations('data')
  const [draft, setDraft] = useState({
    conversationsDays: policy.conversationsDays?.toString() ?? '',
    screenshotDays: policy.screenshotDays?.toString() ?? '',
    toolLogDays: policy.toolLogDays?.toString() ?? '',
    artifactDays: policy.artifactDays?.toString() ?? '',
  })
  function submit(event: FormEvent<HTMLFormElement>): void {
    event.preventDefault()
    const days = (value: string): number | null => (value === '' ? null : Number(value))
    onSave({
      conversationsDays: days(draft.conversationsDays),
      screenshotDays: days(draft.screenshotDays),
      toolLogDays: days(draft.toolLogDays),
      artifactDays: days(draft.artifactDays),
    })
  }
  return (
    <form onSubmit={submit} aria-label={t('retention')}>
      <fieldset className="data-retention-fields" disabled={busy}>
        <legend className="sr-only">{t('retention')}</legend>
        {RETENTION_FIELDS.map((field) => (
          <label key={field}>
            {t(`retentionFields.${field}`)}
            <input
              type="number"
              min="1"
              max="3650"
              step="1"
              value={draft[field]}
              placeholder={t('noLimit')}
              onChange={(event) => setDraft({ ...draft, [field]: event.target.value })}
            />
          </label>
        ))}
        <button className="agent-btn permissions-button" type="submit">
          {t(busy ? 'working' : 'saveRetention')}
        </button>
      </fieldset>
    </form>
  )
}

/** 导出、按类删除、账号注销及其实际保留策略的用户入口。 */
export default function DataCenter(): JSX.Element {
  const t = useTranslations()
  const router = useRouter()
  const signedIn = useAuthStore((s) => Boolean(s.accessToken && s.user?.id))
  const [receipt, setReceipt] = useState<Receipt | null>(null)
  const [ready, setReady] = useState(false)
  const receiptQuery = useDeletionReceipt(receipt?.id ?? null, receipt?.token ?? null)
  const { query: retention, save } = useDataRetention(ready && !receipt)
  const requestExport = useRequestDataExport()
  const requestDelete = useRequestDataDelete()
  const [scope, setScope] = useState<DataScope>('conversations')
  const [confirming, setConfirming] = useState(false)
  const [error, setError] = useState('')
  const trigger = useRef<HTMLButtonElement | null>(null)
  const heading = useRef<HTMLHeadingElement>(null)
  useEffect(() => {
    const saved = storedReceipt()
    setReceipt(saved)
    setReady(true)
    const auth = useAuthStore.getState()
    if (!saved && (!auth.accessToken || !auth.user?.id)) router.replace('/login?from=/agent/data')
  }, [router, signedIn])
  function accountJob(job: DataJob): void {
    if (job.receiptToken) {
      const next = { id: job.id, token: job.receiptToken }
      sessionStorage.setItem(RECEIPT_KEY, JSON.stringify(next))
      setReceipt(next)
      useAuthStore.getState().clearAuth()
      window.location.replace('/data-deletion')
    }
  }
  async function confirmDelete(): Promise<void> {
    setError('')
    try {
      const job = await requestDelete.mutateAsync(scope)
      if (scope === 'all_account') accountJob(job)
      setConfirming(false)
    } catch (caught) {
      setError(resolveApiErrorMessage(caught, t))
    }
  }
  return (
    <main className="agent-shell permissions-center data-center">
      <header className="agent-page-header">
        <div>
          <h1 ref={heading} tabIndex={-1}>
            {t('data.title')}
          </h1>
          <p>{t('data.description')}</p>
        </div>
        <Link className="agent-btn permissions-button" href="/agent/devices">
          {t('devices.title')}
        </Link>
      </header>
      <div className="permissions-body">
        {receipt ? (
          <section className="permissions-panel" aria-label={t('data.accountReceipt')}>
            <h2>{t('data.accountReceipt')}</h2>
            <p>{t('data.receiptNote')}</p>
            {receiptQuery.data ? (
              <DataJobProgress job={receiptQuery.data} />
            ) : (
              <p role="status">{t('common.loading')}</p>
            )}
            {receiptQuery.isError ? (
              <p className="permissions-error" role="alert">
                {resolveApiErrorMessage(receiptQuery.error, t)}
              </p>
            ) : null}
            {receiptQuery.isError ||
            receiptQuery.data?.status === 'failed' ||
            receiptQuery.data?.status === 'completed' ? (
              <button
                className="agent-btn permissions-button"
                onClick={() => {
                  sessionStorage.removeItem(RECEIPT_KEY)
                  useAuthStore.getState().clearAuth()
                  router.replace('/login')
                }}
              >
                {t('data.returnToLogin')}
              </button>
            ) : null}
          </section>
        ) : ready ? (
          <>
            <section className="permissions-panel">
              <div className="permissions-list-heading">
                <div>
                  <h2>{t('data.export')}</h2>
                  <p>{t('data.exportNote')}</p>
                </div>
                <button
                  className="agent-btn permissions-button"
                  disabled={requestExport.isPending}
                  onClick={() => requestExport.mutate()}
                >
                  {t(requestExport.isPending ? 'data.working' : 'data.requestExport')}
                </button>
              </div>
              <p className="data-note">{t('data.localExportNote')}</p>
              {requestExport.isError ? (
                <p className="permissions-error" role="alert">
                  {resolveApiErrorMessage(requestExport.error, t)}
                </p>
              ) : null}
            </section>
            <section className="permissions-panel">
              <h2>{t('data.retention')}</h2>
              <p>{t('data.retentionNote')}</p>
              {retention.isPending ? (
                <p role="status">{t('common.loading')}</p>
              ) : retention.isError ? (
                <p className="permissions-error" role="alert">
                  {resolveApiErrorMessage(retention.error, t)}
                </p>
              ) : (
                <RetentionForm
                  key={JSON.stringify(retention.data)}
                  policy={retention.data}
                  busy={save.isPending}
                  onSave={save.mutate}
                />
              )}
              {save.isSuccess ? (
                <p role="status" className="data-note">
                  {t('data.retentionSaved')}
                </p>
              ) : null}
              {save.isError ? (
                <p className="permissions-error" role="alert">
                  {resolveApiErrorMessage(save.error, t)}
                </p>
              ) : null}
              {retention.data?.lastError ? (
                <p className="permissions-error" role="alert">
                  {t('data.retentionFailed')}
                </p>
              ) : null}
              {retention.isError ? (
                <button
                  className="agent-btn permissions-button"
                  onClick={() => {
                    void retention.refetch()
                  }}
                >
                  {t('data.retry')}
                </button>
              ) : null}
            </section>
            <section className="permissions-panel">
              <h2>{t('data.delete')}</h2>
              <p>{t('data.deleteNote')}</p>
              <div className="data-delete-controls">
                <label>
                  {t('data.deleteScope')}
                  <select
                    value={scope}
                    disabled={requestDelete.isPending}
                    onChange={(event) => {
                      const next = SCOPES.find((item) => item === event.target.value)
                      if (next) setScope(next)
                    }}
                  >
                    {SCOPES.map((item) => (
                      <option key={item} value={item}>
                        {t(`data.scopes.${item}`)}
                      </option>
                    ))}
                  </select>
                </label>
                <button
                  className="agent-btn permissions-danger"
                  disabled={requestDelete.isPending}
                  onClick={(event) => {
                    trigger.current = event.currentTarget
                    setError('')
                    setConfirming(true)
                  }}
                >
                  {t('data.requestDelete')}
                </button>
              </div>
            </section>
            <DataJobPanel onAccountJob={accountJob} />
          </>
        ) : (
          <p role="status">{t('common.loading')}</p>
        )}
      </div>
      <DataConfirmDialog
        title={t('data.confirmTitle', { scope: t(`data.scopes.${scope}`) })}
        description={t(scope === 'all_account' ? 'data.confirmAccount' : 'data.confirmDelete')}
        open={confirming}
        busy={requestDelete.isPending}
        error={error}
        onClose={() => setConfirming(false)}
        onConfirm={() => {
          void confirmDelete()
        }}
        trigger={trigger}
        fallback={heading}
      />
    </main>
  )
}
