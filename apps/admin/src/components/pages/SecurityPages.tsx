'use client'

import { listAuditEvents, listSafetyEvents } from '@yuanai/core/api'
import { useTranslations } from 'next-intl'
import { useState } from 'react'
import type { ReactNode } from 'react'

import { PolicyPanel } from './PolicyPanel'
import { BreakGlassPanel } from './BreakGlassPanel'

import { Status } from '../Controls'
import { StructuredFields } from '../StructuredFields'
import { DataTable, DataView, Pagination, useAdminData, useFormat } from '../DataView'

/** 安全事件和策略入口。 */
export function SafetyPage(): ReactNode {
  const t = useTranslations()
  const f = useFormat()
  const [kind, setKind] = useState('')
  const [severity, setSeverity] = useState('')
  const [offset, setOffset] = useState(0)
  const query = useAdminData(['safety', kind, severity, offset], () =>
    listSafetyEvents(kind, severity, 20, offset)
  )
  return (
    <>
      <h1>{t('nav.safety-events')}</h1>
      <div className="toolbar">
        <label>
          {t('fields.kind')}
          <input
            value={kind}
            onChange={(event) => {
              setKind(event.target.value)
              setOffset(0)
            }}
          />
        </label>
        <label>
          {t('fields.severity')}
          <select
            value={severity}
            onChange={(event) => {
              setSeverity(event.target.value)
              setOffset(0)
            }}
          >
            <option value="">{t('common.all')}</option>
            {['info', 'warning', 'critical'].map((value) => (
              <option key={value} value={value}>
                {t(`status.${value}`)}
              </option>
            ))}
          </select>
        </label>
      </div>
      <DataView query={query} empty={query.data?.events.length === 0}>
        {(data) => (
          <DataTable
            caption={t('nav.safety-events')}
            rows={data.events}
            rowKey={(row) => row.id}
            columns={[
              { label: t('fields.kind'), render: (row) => row.kind },
              { label: t('fields.severity'), render: (row) => <Status value={row.severity} /> },
              {
                label: t('fields.subject'),
                render: (row) => row.subjectType ?? t('common.unknown'),
              },
              { label: t('fields.createdAt'), render: (row) => f.date(row.createdAt) },
            ]}
          />
        )}
      </DataView>
      <Pagination offset={offset} count={query.data?.events.length ?? 0} onChange={setOffset} />
      <PolicyPanel />
      <BreakGlassPanel />
    </>
  )
}

/** 审计链完整性与动作筛选。 */
export function AuditPage(): ReactNode {
  const t = useTranslations()
  const f = useFormat()
  const [actorId, setActorId] = useState('')
  const [since, setSince] = useState('')
  const [until, setUntil] = useState('')
  const [action, setAction] = useState('')
  const [offset, setOffset] = useState(0)
  const query = useAdminData(['audit', action, actorId, since, until, offset], () =>
    listAuditEvents(action, 20, offset, {
      ...(actorId ? { actorUserId: actorId } : {}),
      ...(since ? { since: new Date(since).toISOString() } : {}),
      ...(until ? { until: new Date(until).toISOString() } : {}),
    })
  )
  return (
    <>
      <h1>{t('nav.audit-log')}</h1>
      <div className="toolbar">
        <label>
          {t('fields.action')}
          <input
            value={action}
            onChange={(event) => {
              setAction(event.target.value)
              setOffset(0)
            }}
          />
        </label>
        <label>
          {t('fields.actorId')}
          <input
            value={actorId}
            onChange={(event) => {
              setActorId(event.target.value)
              setOffset(0)
            }}
          />
        </label>
        <label>
          {t('fields.since')}
          <input
            type="datetime-local"
            value={since}
            onChange={(event) => {
              setSince(event.target.value)
              setOffset(0)
            }}
          />
        </label>
        <label>
          {t('fields.until')}
          <input
            type="datetime-local"
            value={until}
            onChange={(event) => {
              setUntil(event.target.value)
              setOffset(0)
            }}
          />
        </label>
      </div>
      {query.data ? (
        <p role="status" className={query.data.chainValid ? 'status success' : 'error'}>
          {t(query.data.chainValid ? 'audit.valid' : 'audit.invalid')}
        </p>
      ) : null}
      <DataView query={query} empty={query.data?.events.length === 0}>
        {(data) => (
          <DataTable
            caption={t('nav.audit-log')}
            rows={data.events}
            rowKey={(row) => row.id}
            columns={[
              { label: t('fields.occurredAt'), render: (row) => f.date(row.occurredAt) },
              { label: t('fields.action'), render: (row) => row.action },
              {
                label: t('fields.actorRole'),
                render: (row) =>
                  row.actorRole && t.has(`roles.${row.actorRole}`)
                    ? t(`roles.${row.actorRole}`)
                    : t('common.unknown'),
              },
              { label: t('fields.resourceType'), render: (row) => row.resourceType },
              { label: t('fields.outcome'), render: (row) => <Status value={row.outcome} /> },
              {
                label: t('common.details'),
                render: (row) => (
                  <details className="diagnostic">
                    <summary>{t('common.details')}</summary>
                    <dl className="definition">
                      <dt>{t('fields.actorId')}</dt>
                      <dd>{row.actorUserId ?? t('common.none')}</dd>
                      <dt>{t('fields.resourceId')}</dt>
                      <dd>{row.resourceId ?? t('common.none')}</dd>
                    </dl>
                    <h3>{t('audit.metadata')}</h3>
                    {row.detail && Object.keys(row.detail).length > 0 ? (
                      <StructuredFields value={row.detail} />
                    ) : (
                      <p>{t('common.none')}</p>
                    )}
                  </details>
                ),
              },
            ]}
          />
        )}
      </DataView>
      <Pagination
        offset={offset}
        count={query.data?.events.length ?? 0}
        {...(query.data ? { total: query.data.total } : {})}
        onChange={setOffset}
      />
    </>
  )
}
