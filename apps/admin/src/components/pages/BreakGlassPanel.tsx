'use client'

import {
  approveBreakGlass,
  denyBreakGlass,
  listAdminUsers,
  listBreakGlass,
  requestBreakGlass,
  revokeBreakGlass,
} from '@yuanai/core/api'
import { useAuthStore } from '@yuanai/core/stores'
import { useTranslations } from 'next-intl'
import { useState } from 'react'
import type { ReactNode } from 'react'

import { Action, formText, usePermission } from '../Action'
import { Status } from '../Controls'
import { DataTable, DataView, Pagination, useAdminData, useFormat } from '../DataView'

/** 工单目标通过真实用户搜索选择。 */
function TargetUser(): ReactNode {
  const t = useTranslations()
  const [search, setSearch] = useState('')
  const users = useAdminData(['break-glass-users', search], () => listAdminUsers(search, 50))
  return (
    <>
      <label>
        {t('common.search')}
        <input type="search" value={search} onChange={(event) => setSearch(event.target.value)} />
      </label>
      <DataView query={users} empty={users.data?.users.length === 0}>
        {(data) => (
          <label>
            {t('breakGlass.target')}
            <select name="targetUserId" required defaultValue="">
              <option value="">{t('breakGlass.chooseUser')}</option>
              {data.users.map((user) => (
                <option key={user.id} value={user.id}>
                  {user.username} · {user.email}
                </option>
              ))}
            </select>
          </label>
        )}
      </DataView>
    </>
  )
}

/** 工单提交、独立批准/拒绝与撤销都消费既有 MFA 授权服务。 */
export function BreakGlassPanel(): ReactNode {
  const t = useTranslations()
  const f = useFormat()
  const allowed = usePermission('admin.break_glass:request')
  const actorId = useAuthStore((state) => state.user?.id)
  const [status, setStatus] = useState('')
  const [offset, setOffset] = useState(0)
  const query = useAdminData(
    ['break-glass', status, offset],
    () => listBreakGlass(status, 20, offset),
    allowed
  )
  if (!allowed) return null
  return (
    <section className="panel">
      <h2>{t('breakGlass.title')}</h2>
      <p className="muted">{t('breakGlass.help')}</p>
      <div className="toolbar">
        <label>
          {t('fields.status')}
          <select
            value={status}
            onChange={(event) => {
              setStatus(event.target.value)
              setOffset(0)
            }}
          >
            <option value="">{t('common.all')}</option>
            {['pending', 'approved', 'denied', 'expired', 'revoked'].map((value) => (
              <option key={value} value={value}>
                {t(`status.${value}`)}
              </option>
            ))}
          </select>
        </label>
        <Action
          label={t('breakGlass.request')}
          target={t('breakGlass.title')}
          permission="admin.break_glass:request"
          onConfirm={(form) =>
            requestBreakGlass({
              targetUserId: formText(form, 'targetUserId'),
              ticket: formText(form, 'ticket'),
              reason: formText(form, 'reason'),
              durationMinutes: Number(formText(form, 'duration')),
              fields: ['arguments'],
            })
          }
        >
          <TargetUser />
          <label>
            {t('breakGlass.ticket')}
            <input name="ticket" required maxLength={64} />
          </label>
          <label>
            {t('fields.reason')}
            <textarea name="reason" required maxLength={1000} />
          </label>
          <label>
            {t('breakGlass.duration')}
            <input name="duration" type="number" required min={1} max={60} defaultValue={15} />
          </label>
          <p>{t('breakGlass.fields')}</p>
        </Action>
      </div>
      <DataView query={query} empty={query.data?.requests.length === 0}>
        {(data) => (
          <DataTable
            caption={t('breakGlass.title')}
            rows={data.requests}
            rowKey={(row) => row.id}
            columns={[
              {
                label: t('breakGlass.ticket'),
                render: (row) => (
                  <details>
                    <summary>{row.ticket}</summary>
                    <p className="diagnostic">{row.reason}</p>
                    <p>{t('breakGlass.fields')}</p>
                  </details>
                ),
              },
              {
                label: t('breakGlass.target'),
                render: (row) => (
                  <span title={row.targetUserId}>{row.targetLabel ?? row.targetUserId}</span>
                ),
              },
              {
                label: t('breakGlass.requester'),
                render: (row) => (
                  <span title={row.requestedBy}>{row.requesterLabel ?? row.requestedBy}</span>
                ),
              },
              { label: t('fields.status'), render: (row) => <Status value={row.status} /> },
              {
                label: t('breakGlass.expires'),
                render: (row) =>
                  row.expiresAt
                    ? f.date(row.expiresAt)
                    : `${row.durationMinutes} ${t('breakGlass.minutes')}`,
              },
              {
                label: t('common.actions'),
                render: (row) => (
                  <div className="row-actions">
                    <Action
                      label={t('breakGlass.approve')}
                      target={row.ticket}
                      permission="admin.break_glass:approve"
                      disabled={row.status !== 'pending' || row.requestedBy === actorId}
                      onConfirm={(form) => approveBreakGlass(row.id, formText(form, 'totp'))}
                    >
                      <label>
                        {t('breakGlass.totp')}
                        <input
                          name="totp"
                          autoComplete="one-time-code"
                          inputMode="numeric"
                          pattern="[0-9]{6}"
                          required
                        />
                      </label>
                    </Action>
                    <Action
                      label={t('breakGlass.deny')}
                      target={row.ticket}
                      permission="admin.break_glass:approve"
                      disabled={row.status !== 'pending'}
                      onConfirm={() => denyBreakGlass(row.id)}
                    />
                    <Action
                      label={t('breakGlass.revoke')}
                      target={row.ticket}
                      permission="admin.break_glass:approve"
                      disabled={row.status !== 'pending' && row.status !== 'approved'}
                      danger
                      onConfirm={() => revokeBreakGlass(row.id)}
                    />
                  </div>
                ),
              },
            ]}
          />
        )}
      </DataView>
      <Pagination
        offset={offset}
        count={query.data?.requests.length ?? 0}
        {...(query.data ? { total: query.data.total } : {})}
        onChange={setOffset}
      />
    </section>
  )
}
