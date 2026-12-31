'use client'

import {
  listAdminApprovals,
  listAdminAutomations,
  listAdminUsers,
  listNodes,
  listTenants,
  patchAdminUser,
  revokeNode,
} from '@yuanai/core/api'
import { useTranslations } from 'next-intl'
import { useState } from 'react'
import type { ReactNode } from 'react'

import { Action, formText } from '../Action'
import { Status } from '../Controls'
import { DataTable, QueryToolbar, DataView, Pagination, useAdminData, useFormat } from '../DataView'

/** 用户搜索、角色与停用管理。 */
export function UsersPage(): ReactNode {
  const t = useTranslations()
  const f = useFormat()
  const [search, setSearch] = useState('')
  const [offset, setOffset] = useState(0)
  const query = useAdminData(['users', search, offset], () => listAdminUsers(search, 20, offset))
  return (
    <>
      <h1>{t('nav.users')}</h1>
      <QueryToolbar query={query} label={t('common.search')}>
        <label>
          {t('common.search')}
          <input
            type="search"
            value={search}
            onChange={(event) => {
              setSearch(event.target.value)
              setOffset(0)
            }}
          />
        </label>
      </QueryToolbar>
      <DataView showRefresh={false} query={query} empty={query.data?.users.length === 0}>
        {(data) => (
          <DataTable
            caption={t('nav.users')}
            rows={data.users}
            rowKey={(row) => row.id}
            columns={[
              { label: t('fields.username'), render: (row) => row.username },
              { label: t('fields.email'), render: (row) => row.email },
              { label: t('fields.role'), render: (row) => t(`roles.${row.role}`) },
              {
                label: t('fields.isActive'),
                render: (row) => t(row.isActive ? 'common.yes' : 'common.no'),
              },
              {
                label: t('fields.mfaEnabled'),
                render: (row) => t(row.mfaEnabled ? 'common.yes' : 'common.no'),
              },
              { label: t('fields.createdAt'), render: (row) => f.date(row.createdAt) },
              {
                label: t('common.actions'),
                render: (row) => (
                  <Action
                    label={t('actions.edit')}
                    target={row.email}
                    permission="admin.users:write"
                    onConfirm={(form) =>
                      patchAdminUser(row.id, {
                        role: formText(form, 'role'),
                        isActive: form.has('active'),
                      })
                    }
                  >
                    <label>
                      {t('fields.role')}
                      <select name="role" defaultValue={row.role}>
                        {[
                          'user',
                          'workspace_member',
                          'workspace_admin',
                          'support',
                          'operator',
                          'security_admin',
                          'platform_admin',
                        ].map((role) => (
                          <option key={role} value={role}>
                            {t(`roles.${role}`)}
                          </option>
                        ))}
                      </select>
                    </label>
                    <label className="check">
                      <input type="checkbox" name="active" defaultChecked={row.isActive} />
                      {t('fields.isActive')}
                    </label>
                  </Action>
                ),
              },
            ]}
          />
        )}
      </DataView>
      <Pagination
        offset={offset}
        count={query.data?.users.length ?? 0}
        {...(query.data ? { total: query.data.total } : {})}
        onChange={setOffset}
      />
    </>
  )
}

/** 个人与团队租户成员数。 */
export function TenantsPage(): ReactNode {
  const t = useTranslations()
  const [offset, setOffset] = useState(0)
  const query = useAdminData(['tenants', offset], () => listTenants(20, offset))
  return (
    <>
      <h1>{t('nav.tenants')}</h1>
      <DataView query={query} empty={query.data?.tenants.length === 0}>
        {(data) => (
          <DataTable
            caption={t('nav.tenants')}
            rows={data.tenants}
            rowKey={(row) => row.id}
            columns={[
              { label: t('fields.name'), render: (row) => <span title={row.id}>{row.name}</span> },
              {
                label: t('fields.kind'),
                render: (row) => (t.has(`kinds.${row.kind}`) ? t(`kinds.${row.kind}`) : row.kind),
              },
              { label: t('fields.members'), render: (row) => row.members },
            ]}
          />
        )}
      </DataView>
      <Pagination offset={offset} count={query.data?.tenants.length ?? 0} onChange={setOffset} />
    </>
  )
}

/** 跨用户审批仅展示脱敏元数据，不代用户批准工具执行。 */
export function ApprovalsPage(): ReactNode {
  const t = useTranslations()
  const f = useFormat()
  const [status, setStatus] = useState('')
  const [offset, setOffset] = useState(0)
  const query = useAdminData(['approvals', status, offset], () =>
    listAdminApprovals(status, 20, offset)
  )
  return (
    <>
      <h1>{t('nav.approvals')}</h1>
      <QueryToolbar query={query} label={t('fields.status')}>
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
            {['pending', 'approved', 'denied', 'expired'].map((value) => (
              <option key={value} value={value}>
                {t(`status.${value}`)}
              </option>
            ))}
          </select>
        </label>
      </QueryToolbar>
      <DataView showRefresh={false} query={query} empty={query.data?.approvals.length === 0}>
        {(data) => (
          <DataTable
            caption={t('nav.approvals')}
            rows={data.approvals}
            rowKey={(row) => row.id}
            columns={[
              { label: t('fields.toolName'), render: (row) => row.toolName },
              { label: t('fields.riskLevel'), render: (row) => row.riskLevel },
              { label: t('fields.status'), render: (row) => <Status value={row.status} /> },
              { label: t('fields.createdAt'), render: (row) => f.date(row.createdAt) },
              { label: t('fields.decidedAt'), render: (row) => f.date(row.decidedAt) },
            ]}
          />
        )}
      </DataView>
      <Pagination
        offset={offset}
        count={query.data?.approvals.length ?? 0}
        {...(query.data ? { total: query.data.total } : {})}
        onChange={setOffset}
      />
    </>
  )
}

/** 自动化执行成功率来自真实运行聚合。 */
export function AutomationsPage(): ReactNode {
  const t = useTranslations()
  const f = useFormat()
  const [offset, setOffset] = useState(0)
  const query = useAdminData(['automations', offset], () => listAdminAutomations(20, offset))
  return (
    <>
      <h1>{t('nav.automations')}</h1>
      <DataView query={query} empty={query.data?.automations.length === 0}>
        {(data) => (
          <DataTable
            caption={t('nav.automations')}
            rows={data.automations}
            rowKey={(row) => row.id}
            columns={[
              { label: t('fields.name'), render: (row) => row.name },
              { label: t('fields.status'), render: (row) => <Status value={row.status} /> },
              { label: t('fields.runs'), render: (row) => row.runs },
              { label: t('fields.succeeded'), render: (row) => row.succeeded },
              { label: t('fields.lastTriggeredAt'), render: (row) => f.date(row.lastTriggeredAt) },
              { label: t('fields.costCny'), render: (row) => f.money(row.costCny) },
            ]}
          />
        )}
      </DataView>
      <Pagination
        offset={offset}
        count={query.data?.automations.length ?? 0}
        onChange={setOffset}
      />
    </>
  )
}

/** 节点撤销调用正式授权服务。 */
export function NodesPage(): ReactNode {
  const t = useTranslations()
  const f = useFormat()
  const [offset, setOffset] = useState(0)
  const query = useAdminData(['nodes', offset], () => listNodes(20, offset))
  return (
    <>
      <h1>{t('nav.execution-nodes')}</h1>
      <DataView query={query} empty={query.data?.nodes.length === 0}>
        {(data) => (
          <DataTable
            caption={t('nav.execution-nodes')}
            rows={data.nodes}
            rowKey={(row) => row.id}
            columns={[
              {
                label: t('fields.name'),
                render: (row) => <span title={row.id}>{row.name ?? t('common.unknown')}</span>,
              },
              { label: t('fields.status'), render: (row) => <Status value={row.status} /> },
              { label: t('fields.lastSeenAt'), render: (row) => f.date(row.lastSeenAt) },
              { label: t('fields.appVersion'), render: (row) => row.appVersion },
              {
                label: t('fields.protocolVersion'),
                render: (row) => row.protocolVersion ?? t('common.unknown'),
              },
              {
                label: t('fields.requiredProtocolVersion'),
                render: (row) => row.requiredProtocolVersion,
              },
              {
                label: t('fields.currentJobs'),
                render: (row) => (
                  <span title={t('fields.jobLimit')}>
                    {row.activeJobCount ?? 0} ·{' '}
                    {(row.currentJobs ?? []).map((job) => job.toolName).join(', ') ||
                      t('common.none')}
                  </span>
                ),
              },
              {
                label: t('common.actions'),
                render: (row) => (
                  <Action
                    label={t('actions.revoke')}
                    target={row.name ?? row.id}
                    permission="admin.nodes:write"
                    disabled={row.status === 'revoked'}
                    danger
                    onConfirm={() => revokeNode(row.id)}
                  />
                ),
              },
            ]}
          />
        )}
      </DataView>
      <Pagination offset={offset} count={query.data?.nodes.length ?? 0} onChange={setOffset} />
    </>
  )
}
