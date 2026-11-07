'use client'

import { useQueryClient } from '@tanstack/react-query'
import {
  getQueueStats,
  getRunDiagnostic,
  listAdminRuns,
  listDlq,
  reconcileDlq,
  retryDlq,
  retryRunStep,
} from '@yuanai/core/api'
import type { RunDiagnostic } from '@yuanai/types'
import { Button } from '@yuanai/ui'
import { useTranslations } from 'next-intl'
import { useEffect, useState } from 'react'
import type { ReactNode } from 'react'

import { Action, formText } from '../Action'
import { Status } from '../Controls'
import { StructuredFields } from '../StructuredFields'
import {
  DataTable,
  QueryToolbar,
  DataView,
  Metric,
  Pagination,
  useAdminData,
  useFormat,
} from '../DataView'

/** 诊断窗口到期时同时隐藏正文并清除缓存中的授权参数。 */
export function DiagnosticPanel({
  runId,
  onClose,
}: {
  runId: string
  onClose: () => void
}): ReactNode {
  const t = useTranslations()
  const f = useFormat()
  const query = useAdminData<RunDiagnostic>(['diagnostic', runId], async () => {
    const data = await getRunDiagnostic(runId)
    return data.contentExpiresAt && Date.parse(data.contentExpiresAt) > Date.now()
      ? data
      : { ...data, tools: data.tools.map(({ argumentsPreview: _preview, ...tool }) => tool) }
  })
  const client = useQueryClient()
  const [expired, setExpired] = useState(false)
  const expiresAt = query.data?.contentExpiresAt
  useEffect(() => {
    setExpired(false)
    if (!expiresAt) return
    const delay = Date.parse(expiresAt) - Date.now()
    const timer = window.setTimeout(
      () => {
        setExpired(true)
        client.setQueriesData<RunDiagnostic>(
          { queryKey: ['admin', 'diagnostic', runId] },
          (current) =>
            current
              ? {
                  ...current,
                  tools: current.tools.map(({ argumentsPreview: _preview, ...tool }) => tool),
                }
              : current
        )
      },
      Math.min(2147483647, Math.max(0, Number.isFinite(delay) ? delay : 0))
    )
    return () => window.clearTimeout(timer)
  }, [client, expiresAt, runId])
  useEffect(
    () => () => {
      client.removeQueries({ queryKey: ['admin', 'diagnostic', runId] })
    },
    [client, runId]
  )
  const visible = !expired && Boolean(expiresAt && Date.parse(expiresAt) > Date.now())
  return (
    <section className="panel diagnostic" aria-label={t('diagnostic.title')}>
      <div className="row-actions">
        <h2>{t('diagnostic.title')}</h2>
        <Button variant="ghost" onClick={onClose}>
          {t('common.close')}
        </Button>
      </div>
      <p className="muted">{t('diagnostic.metadata')}</p>
      {expired ? <p role="status">{t('diagnostic.expired')}</p> : null}
      <DataView query={query}>
        {(data) => (
          <>
            <dl className="definition">
              <dt>{t('fields.model')}</dt>
              <dd>{data.run.model}</dd>
              <dt>{t('fields.requestedModel')}</dt>
              <dd>{data.run.requestedModel ?? data.run.model}</dd>
              <dt>{t('fields.status')}</dt>
              <dd>
                <Status value={data.run.status} />
              </dd>
              <dt>{t('fields.goalHash')}</dt>
              <dd>{data.run.goalHash}</dd>
              <dt>{t('fields.errorCode')}</dt>
              <dd>{data.run.errorCode ?? t('common.none')}</dd>
              <dt>{t('fields.costCny')}</dt>
              <dd>{f.money(data.run.estimatedCostCny)}</dd>
              <dt>{t('overview.reserved')}</dt>
              <dd>
                {f.money(data.run.reservedCostCny)} · {f.number(data.run.reservedTokens)} tokens
              </dd>
            </dl>
            <h2>{t('diagnostic.timeline')}</h2>
            {data.timeline.length === 0 ? (
              <p>{t('common.empty')}</p>
            ) : (
              <DataTable
                caption={t('diagnostic.timeline')}
                rows={data.timeline}
                rowKey={(row) => row.sequence}
                columns={[
                  { label: t('fields.sequence'), render: (row) => row.sequence },
                  { label: t('fields.eventType'), render: (row) => row.eventType },
                  { label: t('fields.occurredAt'), render: (row) => f.date(row.createdAt) },
                ]}
              />
            )}
            <h2>{t('diagnostic.steps')}</h2>
            {data.steps.length === 0 ? (
              <p>{t('common.empty')}</p>
            ) : (
              data.steps.map((step) => (
                <section className="panel" key={step.sequence}>
                  <div className="row-actions">
                    <strong>
                      {step.sequence} · {step.kind}
                    </strong>
                    <Status value={step.status} />
                    <Action
                      label={t('actions.retryStep')}
                      target={`${step.sequence}`}
                      permission="admin.dlq:operate"
                      disabled={data.run.status !== 'failed' || step.status !== 'failed'}
                      onConfirm={() => retryRunStep(runId, step.sequence)}
                    />
                  </div>
                  <p>{step.errorCode ?? t('common.none')}</p>
                  <dl className="definition">
                    <dt>{t('fields.startedAt')}</dt>
                    <dd>{f.date(step.startedAt)}</dd>
                    <dt>{t('fields.finishedAt')}</dt>
                    <dd>{f.date(step.finishedAt)}</dd>
                    <dt>{t('fields.inputHash')}</dt>
                    <dd>{step.inputHash ?? t('common.none')}</dd>
                    <dt>{t('fields.outputHash')}</dt>
                    <dd>{step.outputHash ?? t('common.none')}</dd>
                  </dl>
                  <StructuredFields value={step.inputStructure} />
                  <StructuredFields value={step.outputStructure} />
                </section>
              ))
            )}
            <h2>{t('diagnostic.tools')}</h2>
            {data.tools.length === 0 ? (
              <p>{t('common.empty')}</p>
            ) : (
              data.tools.map((tool) => (
                <section className="panel" key={tool.id}>
                  <div className="row-actions">
                    <strong>{tool.toolName}</strong>
                    <Status value={tool.status} />
                  </div>
                  <dl className="definition">
                    <dt>{t('fields.argumentsHash')}</dt>
                    <dd>{tool.argumentsHash}</dd>
                    <dt>{t('fields.sideEffect')}</dt>
                    <dd>{tool.sideEffect}</dd>
                    <dt>{t('fields.errorCode')}</dt>
                    <dd>{tool.errorCode ?? t('common.none')}</dd>
                    <dt>{t('fields.node')}</dt>
                    <dd>{tool.nodeId ?? t('common.none')}</dd>
                  </dl>
                  <StructuredFields value={tool.argumentsStructure} />
                  {visible && tool.argumentsPreview ? (
                    <section>
                      <h3>{t('fields.arguments')}</h3>
                      <StructuredFields value={tool.argumentsPreview} />
                    </section>
                  ) : null}
                </section>
              ))
            )}
          </>
        )}
      </DataView>
    </section>
  )
}

/** 运行列表与授权诊断消费者。 */
export function RunsPage(): ReactNode {
  const t = useTranslations()
  const f = useFormat()
  const [status, setStatus] = useState('')
  const [offset, setOffset] = useState(0)
  const [selected, setSelected] = useState<string | null>(null)
  const query = useAdminData(['runs', status, offset], () => listAdminRuns(status, 20, offset))
  return (
    <>
      <h1>{t('nav.agent-runs')}</h1>
      <QueryToolbar query={query} label={t('fields.status')}>
        <label>
          {t('fields.status')}
          <select
            value={status}
            onChange={(event) => {
              setStatus(event.target.value)
              setOffset(0)
              setSelected(null)
            }}
          >
            <option value="">{t('common.all')}</option>
            {[
              'queued',
              'running',
              'waiting_approval',
              'waiting_budget',
              'waiting_input',
              'succeeded',
              'failed',
              'cancelled',
            ].map((value) => (
              <option key={value} value={value}>
                {t(`status.${value}`)}
              </option>
            ))}
          </select>
        </label>
      </QueryToolbar>
      <DataView showRefresh={false} query={query} empty={query.data?.length === 0}>
        {(data) => (
          <DataTable
            caption={t('nav.agent-runs')}
            rows={data}
            rowKey={(row) => row.id}
            columns={[
              {
                label: t('fields.model'),
                render: (row) => (
                  <span title={row.id}>
                    {row.model}
                    <small className="muted model-key">{row.id.slice(0, 8)}</small>
                  </span>
                ),
              },
              { label: t('fields.status'), render: (row) => <Status value={row.status} /> },
              { label: t('fields.currentStep'), render: (row) => row.currentStep },
              { label: t('fields.errorCode'), render: (row) => row.errorCode ?? t('common.none') },
              { label: t('fields.createdAt'), render: (row) => f.date(row.createdAt) },
              {
                label: t('common.actions'),
                render: (row) => (
                  <Button variant="secondary" size="sm" onClick={() => setSelected(row.id)}>
                    {t('actions.diagnostic')}
                  </Button>
                ),
              },
            ]}
          />
        )}
      </DataView>
      <Pagination
        offset={offset}
        count={query.data?.length ?? 0}
        onChange={(next) => {
          setOffset(next)
          setSelected(null)
        }}
      />
      {selected ? (
        <DiagnosticPanel key={selected} runId={selected} onClose={() => setSelected(null)} />
      ) : null}
    </>
  )
}

/** 队列不可用时保持 null；死信动作均逐项确认。 */
export function QueuesPage(): ReactNode {
  const t = useTranslations()
  const f = useFormat()
  const stats = useAdminData(['queues'], getQueueStats)
  const dlq = useAdminData(['dlq'], listDlq)
  return (
    <>
      <h1>{t('nav.queues-and-dlq')}</h1>
      <DataView query={stats}>
        {(data) => (
          <>
            {!data.available ? (
              <p role="alert" className="error">
                {t('errors.QUEUE_UNAVAILABLE')}
              </p>
            ) : null}
            <div className="metrics">
              {(['depth', 'processing', 'dlqDepth', 'consumedPreviousMinute'] as const).map(
                (field) => (
                  <Metric key={field} label={t(`fields.${field}`)} value={f.number(data[field])} />
                )
              )}
            </div>
            <p>
              {t('fields.oldestEnqueuedAt')}: {f.date(data.oldestEnqueuedAt)}
            </p>
            <section className="panel">
              <h2>{t('health.workers')}</h2>
              {Object.keys(data.workerHeartbeats).length === 0 ? (
                <p>{t('common.empty')}</p>
              ) : (
                <DataTable
                  caption={t('health.workers')}
                  rows={Object.entries(data.workerHeartbeats)}
                  rowKey={([name]) => name}
                  columns={[
                    { label: t('fields.name'), render: ([name]) => name },
                    { label: t('fields.lastSeenAt'), render: ([, timestamp]) => f.date(timestamp) },
                  ]}
                />
              )}
            </section>
          </>
        )}
      </DataView>
      <section className="panel">
        <h2>{t('fields.dlqDepth')}</h2>
        <DataView query={dlq} empty={dlq.data?.items.length === 0}>
          {(data) => (
            <DataTable
              caption={t('fields.dlqDepth')}
              rows={data.items}
              rowKey={(row) => row.id}
              columns={[
                {
                  label: t('fields.errorCode'),
                  render: (row) => row.errorCode ?? t('common.unknown'),
                },
                { label: t('fields.status'), render: (row) => <Status value={row.state} /> },
                { label: t('fields.retryCount'), render: (row) => f.number(row.retryCount) },
                {
                  label: t('common.actions'),
                  render: (row) => (
                    <div className="row-actions">
                      <Action
                        label={t('actions.retryDlq')}
                        target={row.runId ?? row.id}
                        permission="admin.dlq:operate"
                        disabled={[
                          'manual_reconciliation',
                          'retried',
                          'claimed',
                          'invalid',
                        ].includes(row.state)}
                        onConfirm={() => retryDlq(row.id)}
                      />
                      <Action
                        label={t('actions.reconcile')}
                        target={row.runId ?? row.id}
                        permission="admin.dlq:operate"
                        disabled={!row.runId || row.state === 'retried'}
                        onConfirm={(form) => reconcileDlq(row.id, formText(form, 'note'))}
                      >
                        <label>
                          {t('fields.note')}
                          <textarea name="note" required minLength={3} maxLength={1000} />
                        </label>
                      </Action>
                    </div>
                  ),
                },
              ]}
            />
          )}
        </DataView>
      </section>
    </>
  )
}
