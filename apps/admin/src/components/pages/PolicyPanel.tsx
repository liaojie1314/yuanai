'use client'

import { listAdminPolicies, publishAdminPolicy } from '@yuanai/core/api'
import type { AdminPolicyInput } from '@yuanai/types'
import { useTranslations } from 'next-intl'
import { useState } from 'react'
import type { ReactNode } from 'react'

import { Action, formList, formNumber, formText, usePermission } from '../Action'
import { DataTable, DataView, Pagination, useAdminData, useFormat } from '../DataView'

const LIST_FIELDS = [
  { name: 'allowedTools', key: 'allowed_tools' },
  { name: 'deniedTools', key: 'denied_tools' },
  { name: 'allowedRegions', key: 'allowed_data_regions' },
  { name: 'allowedDomains', key: 'allowed_domains' },
] as const
const NUMBER_FIELDS = [
  { name: 'maxSteps', group: 'limits', key: 'max_steps', max: 32767, step: '1' },
  {
    name: 'maxDuration',
    group: 'limits',
    key: 'max_duration_seconds',
    max: 2147483647,
    step: 'any',
  },
  { name: 'maxConcurrency', group: 'limits', key: 'max_concurrency', max: 2147483647, step: '1' },
  { name: 'maxTokens', group: 'budgets', key: 'max_tokens_per_run', max: 2147483647, step: '1' },
  {
    name: 'maxCost',
    group: 'budgets',
    key: 'max_cost_cny_per_run',
    max: 999999.999999,
    step: 'any',
  },
  {
    name: 'conversationsDays',
    group: 'retention',
    key: 'conversations_days',
    max: 2147483647,
    step: '1',
  },
  { name: 'toolLogDays', group: 'retention', key: 'tool_log_days', max: 2147483647, step: '1' },
  { name: 'artifactDays', group: 'retention', key: 'artifact_days', max: 2147483647, step: '1' },
] as const
const ENUM_FIELDS = [
  {
    name: 'risk',
    key: 'max_risk_without_approval',
    values: [
      'read',
      'local_write',
      'reversible_write',
      'external_side_effect',
      'destructive',
      'financial',
      'privileged',
    ],
  },
  {
    name: 'classification',
    key: 'data_classification_ceiling',
    values: ['public', 'personal', 'sensitive', 'restricted'],
  },
  { name: 'traceLevel', key: 'trace_content_level', values: ['none', 'metadata', 'full'] },
] as const

function record(value: unknown): Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
    ? Object.fromEntries(Object.entries(value))
    : {}
}
function listText(value: unknown): string {
  return Array.isArray(value)
    ? value.filter((item): item is string => typeof item === 'string').join(',')
    : ''
}

function parseRules(form: FormData): Record<string, unknown> {
  const rules: Record<string, unknown> = {}
  for (const field of LIST_FIELDS) {
    const value = formList(form, field.name)
    if (form.has(`${field.name}Empty`)) rules[field.key] = []
    else if (value) rules[field.key] = value
  }
  for (const field of NUMBER_FIELDS) {
    const value = formNumber(form, field.name)
    if (value !== null) rules[field.group] = { ...record(rules[field.group]), [field.key]: value }
  }
  for (const field of ENUM_FIELDS) {
    const value = formText(form, field.name)
    if (value) rules[field.key] = value
  }
  return rules
}

function PolicyFields({ rules = {} }: { rules?: Record<string, unknown> }): ReactNode {
  const t = useTranslations()
  return (
    <>
      {LIST_FIELDS.map((field) => (
        <fieldset key={field.key}>
          <label>
            {t(`fields.${field.name}`)}
            <input name={field.name} defaultValue={listText(rules[field.key])} />
          </label>
          <label className="check">
            <input
              name={`${field.name}Empty`}
              type="checkbox"
              defaultChecked={Array.isArray(rules[field.key]) && listText(rules[field.key]) === ''}
            />
            {t('policy.emptyList')}
          </label>
        </fieldset>
      ))}
      {NUMBER_FIELDS.map((field) => {
        const value = record(rules[field.group])[field.key]
        return (
          <label key={field.key}>
            {t(`fields.${field.name}`)}
            <input
              name={field.name}
              type="number"
              min={0}
              max={field.max}
              step={field.step}
              defaultValue={typeof value === 'number' ? value : ''}
            />
          </label>
        )
      })}
      {ENUM_FIELDS.map((field) => {
        const value = rules[field.key]
        return (
          <label key={field.key}>
            {t(`fields.${field.name}`)}
            <select name={field.name} defaultValue={typeof value === 'string' ? value : ''}>
              <option value="">{t('policy.inherit')}</option>
              {field.values.map((option) => (
                <option key={option} value={option}>
                  {t(`policyValues.${option}`)}
                </option>
              ))}
            </select>
          </label>
        )
      })}
    </>
  )
}

function RuleValues({ value }: { value: unknown }): ReactNode {
  const t = useTranslations()
  if (Array.isArray(value)) return <span>{listText(value) || t('policy.emptyList')}</span>
  if (value !== null && typeof value === 'object')
    return (
      <dl className="definition">
        {Object.entries(value).map(([key, child]) => (
          <div key={key}>
            <dt>{t.has(`ruleNames.${key}`) ? t(`ruleNames.${key}`) : key}</dt>
            <dd>
              <RuleValues value={child} />
            </dd>
          </div>
        ))}
      </dl>
    )
  return <span>{value === null ? t('policy.inherit') : String(value)}</span>
}

/** 全部已支持策略字段都有表单消费者，历史版本只读；编辑生成新版本。 */
export function PolicyPanel(): ReactNode {
  const t = useTranslations()
  const f = useFormat()
  const allowed = usePermission('admin.policies:read')
  const [scope, setScope] = useState('')
  const [offset, setOffset] = useState(0)
  const query = useAdminData(
    ['policies', scope, offset],
    () => listAdminPolicies(scope, 20, offset),
    allowed
  )
  if (!allowed) return null
  function input(form: FormData): AdminPolicyInput {
    const raw = formText(form, 'scope')
    const selected = raw === 'tenant' || raw === 'user' || raw === 'assistant' ? raw : 'platform'
    return {
      scope: selected,
      tenantId: selected === 'platform' ? null : formText(form, 'tenantId') || null,
      userId:
        selected === 'user' || selected === 'assistant' ? formText(form, 'userId') || null : null,
      assistantId: selected === 'assistant' ? formText(form, 'assistantId') || null : null,
      rules: parseRules(form),
    }
  }
  return (
    <section className="panel">
      <h2>{t('policy.title')}</h2>
      <p className="muted">{t('policy.help')}</p>
      <div className="toolbar">
        <label>
          {t('fields.scope')}
          <select
            value={scope}
            onChange={(event) => {
              setScope(event.target.value)
              setOffset(0)
            }}
          >
            <option value="">{t('common.all')}</option>
            {['platform', 'tenant', 'user', 'assistant'].map((value) => (
              <option key={value} value={value}>
                {t(`policy.${value}`)}
              </option>
            ))}
          </select>
        </label>
        <Action
          label={t('actions.publishPolicy')}
          target={t('policy.title')}
          permission="admin.policies:write"
          onConfirm={(form) => publishAdminPolicy(input(form))}
        >
          <p>{t('policy.replaceHelp')}</p>
          <label>
            {t('fields.scope')}
            <select name="scope">
              {['platform', 'tenant', 'user', 'assistant'].map((value) => (
                <option key={value} value={value}>
                  {t(`policy.${value}`)}
                </option>
              ))}
            </select>
          </label>
          <p>{t('policy.subjects')}</p>
          {['tenantId', 'userId', 'assistantId'].map((field) => (
            <label key={field}>
              {t(`fields.${field}`)}
              <input name={field} />
            </label>
          ))}
          <PolicyFields />
        </Action>
      </div>
      <DataView query={query} empty={query.data?.versions.length === 0}>
        {(data) => (
          <DataTable
            caption={t('policy.title')}
            rows={data.versions}
            rowKey={(row) => row.id}
            columns={[
              { label: t('fields.scope'), render: (row) => t(`policy.${row.scope}`) },
              { label: t('fields.version'), render: (row) => row.version },
              {
                label: t('fields.subject'),
                render: (row) =>
                  row.assistantId ?? row.userId ?? row.tenantId ?? t('policy.platform'),
              },
              {
                label: t('fields.rules'),
                render: (row) => (
                  <details>
                    <summary>{t('common.details')}</summary>
                    <RuleValues value={row.rules} />
                  </details>
                ),
              },
              { label: t('fields.createdAt'), render: (row) => f.date(row.createdAt) },
              {
                label: t('common.actions'),
                render: (row) => (
                  <Action
                    label={t('policy.revise')}
                    target={`${t(`policy.${row.scope}`)} · ${row.version}`}
                    permission="admin.policies:write"
                    onConfirm={(form) =>
                      publishAdminPolicy({
                        scope: row.scope,
                        tenantId: row.tenantId,
                        userId: row.userId,
                        assistantId: row.assistantId,
                        rules: parseRules(form),
                      })
                    }
                  >
                    <PolicyFields rules={row.rules} />
                  </Action>
                ),
              },
            ]}
          />
        )}
      </DataView>
      <Pagination
        offset={offset}
        count={query.data?.versions.length ?? 0}
        {...(query.data ? { total: query.data.total } : {})}
        onChange={setOffset}
      />
    </section>
  )
}
