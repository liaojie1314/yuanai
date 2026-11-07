'use client'

import { useEffect, useId, useRef, useState } from 'react'
import type { JSX, RefObject } from 'react'
import { useLocale, useTranslations } from 'next-intl'
import { useQueryClient } from '@tanstack/react-query'
import { downloadMyData } from '@yuanai/core/api'
import { useDataJobs, useRetryDataJob } from '@yuanai/core/hooks'
import type { DataJob } from '@yuanai/types'

import { KNOWN_API_ERROR_CODES, resolveApiErrorMessage } from '@/lib/apiError'

/** 以持久化进度展示任务结果，错误只显示已翻译的稳定错误码。 */
export function DataJobProgress({ job }: { job: DataJob }): JSX.Element {
  const t = useTranslations()
  return (
    <div className="data-job-progress">
      <span className={`data-status data-status-${job.status}`}>
        {t(`data.status.${job.status}`)}
      </span>
      <progress value={job.progress} max={100} aria-label={t('data.progress')} />
      <span>{t('data.processed', { done: job.completedItems, total: job.totalItems })}</span>
      {job.error ? (
        <p role="alert" className="permissions-error">
          {t(KNOWN_API_ERROR_CODES.has(job.error) ? `errors.${job.error}` : 'errors.generic')}
        </p>
      ) : null}
    </div>
  )
}

/** 数据与设备页面共用的确认框，关闭后恢复键盘焦点。 */
export function DataConfirmDialog({
  title,
  description,
  open,
  busy,
  error,
  onClose,
  onConfirm,
  trigger,
  fallback,
}: {
  title: string
  description: string
  open: boolean
  busy: boolean
  error: string
  onClose: () => void
  onConfirm: () => void
  trigger: RefObject<HTMLButtonElement | null>
  fallback: RefObject<HTMLHeadingElement | null>
}): JSX.Element {
  const t = useTranslations('data')
  const ref = useRef<HTMLDialogElement>(null)
  const id = useId()
  useEffect(() => {
    if (open && !ref.current?.open) ref.current?.showModal()
    if (!open && ref.current?.open) ref.current.close()
  }, [open])
  return (
    <dialog
      ref={ref}
      className="permissions-dialog"
      aria-labelledby={id}
      aria-describedby={`${id}-help`}
      onCancel={(event) => {
        if (busy) event.preventDefault()
        else onClose()
      }}
      onClose={() => {
        onClose()
        if (!trigger.current?.isConnected || trigger.current.disabled) fallback.current?.focus()
        else trigger.current.focus()
      }}
    >
      <h2 id={id}>{title}</h2>
      <p id={`${id}-help`}>{description}</p>
      {error ? (
        <p className="permissions-error" role="alert">
          {error}
        </p>
      ) : null}
      <div className="permissions-dialog-actions">
        <button
          className="agent-btn permissions-button"
          type="button"
          autoFocus
          disabled={busy}
          onClick={onClose}
        >
          {t('cancel')}
        </button>
        <button
          className="agent-btn permissions-confirm"
          type="button"
          disabled={busy}
          onClick={onConfirm}
        >
          {t(busy ? 'working' : 'confirm')}
        </button>
      </div>
    </dialog>
  )
}

/** 刷新后可继续查看任务与下载；节点清除完成后使旧占用缓存失效。 */
export default function DataJobPanel({
  onAccountJob,
}: {
  onAccountJob?: (job: DataJob) => void
}): JSX.Element {
  const t = useTranslations()
  const locale = useLocale()
  const [page, setPage] = useState(0)
  const query = useDataJobs(page)
  const retry = useRetryDataJob()
  const client = useQueryClient()
  const [downloading, setDownloading] = useState<string | null>(null)
  const [error, setError] = useState('')
  const finished = query.data?.jobs
    .filter((job) => job.status === 'completed')
    .map((job) => job.id)
    .join(',')
  useEffect(() => {
    if (finished)
      void Promise.all([
        client.invalidateQueries({ queryKey: ['me', 'nodes'] }),
        ...[
          'memories',
          'conversations',
          'agent-runs',
          'knowledge-bases',
          'skills',
          'automations',
        ].map((key) => client.invalidateQueries({ queryKey: [key] })),
      ])
  }, [finished, client])
  async function download(job: DataJob): Promise<void> {
    setDownloading(job.id)
    setError('')
    try {
      const payload = await downloadMyData(job.id)
      const url = URL.createObjectURL(
        new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json' })
      )
      const link = document.createElement('a')
      link.href = url
      link.download = 'yuanai-data.json'
      link.click()
      URL.revokeObjectURL(url)
    } catch (caught) {
      setError(resolveApiErrorMessage(caught, t))
    } finally {
      setDownloading(null)
    }
  }
  async function retryJob(job: DataJob): Promise<void> {
    setError('')
    try {
      const result = await retry.mutateAsync(job.id)
      if (result.scope === 'all_account' && result.operation === 'delete') onAccountJob?.(result)
    } catch (caught) {
      setError(resolveApiErrorMessage(caught, t))
    }
  }
  return (
    <section className="permissions-panel" aria-labelledby="data-jobs-title">
      <div className="permissions-list-heading">
        <div>
          <h2 id="data-jobs-title">{t('data.jobs')}</h2>
          <p>{t('data.jobsNote')}</p>
        </div>
        <button
          className="agent-btn permissions-button"
          type="button"
          disabled={query.isFetching}
          onClick={() => {
            void query.refetch()
          }}
        >
          {t('data.refresh')}
        </button>
      </div>
      {query.isPending ? (
        <p role="status">{t('common.loading')}</p>
      ) : query.isError ? (
        <p role="alert" className="permissions-error">
          {resolveApiErrorMessage(query.error, t)}
        </p>
      ) : query.data.jobs.length === 0 ? (
        <p className="permissions-empty">{t('data.noJobs')}</p>
      ) : (
        <ul className="data-jobs">
          {query.data.jobs.map((job) => (
            <li key={job.id}>
              <div className="permissions-list-heading">
                <div>
                  <h3>
                    {t(`data.operations.${job.operation}`)} · {t(`data.scopes.${job.scope}`)}
                  </h3>
                  <time dateTime={job.createdAt}>
                    {new Intl.DateTimeFormat(locale, {
                      dateStyle: 'medium',
                      timeStyle: 'short',
                    }).format(new Date(job.createdAt))}
                  </time>
                </div>
                <div className="permissions-actions">
                  {job.downloadAvailable ? (
                    <button
                      className="agent-btn permissions-button"
                      disabled={downloading === job.id}
                      onClick={() => {
                        void download(job)
                      }}
                    >
                      {t(downloading === job.id ? 'data.working' : 'data.download')}
                    </button>
                  ) : null}
                  {job.status === 'failed' &&
                  (job.scope !== 'all_account' || job.operation !== 'delete' || onAccountJob) ? (
                    <button
                      className="agent-btn permissions-button"
                      disabled={retry.isPending}
                      onClick={() => {
                        void retryJob(job)
                      }}
                    >
                      {t('data.retry')}
                    </button>
                  ) : null}
                </div>
              </div>
              <DataJobProgress job={job} />
              {job.operation === 'export' &&
              job.status === 'completed' &&
              !job.downloadAvailable ? (
                <p>{t('data.exportExpired')}</p>
              ) : null}
            </li>
          ))}
        </ul>
      )}
      {error ? (
        <p role="alert" className="permissions-error">
          {error}
        </p>
      ) : null}
      {query.data ? (
        <nav className="permissions-pagination" aria-label={t('data.pagination')}>
          <span>{t('data.page', { page: page + 1 })}</span>
          <button
            className="agent-btn permissions-button"
            disabled={page === 0}
            onClick={() => setPage(page - 1)}
          >
            {t('data.previous')}
          </button>
          <button
            className="agent-btn permissions-button"
            disabled={(page + 1) * 20 >= query.data.total}
            onClick={() => setPage(page + 1)}
          >
            {t('data.next')}
          </button>
        </nav>
      ) : null}
    </section>
  )
}
