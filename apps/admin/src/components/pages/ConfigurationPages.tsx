'use client'

import {
  deleteAdminMcp,
  enableAdminMcp,
  getAdminTools,
  listFeatureFlags,
  listModelConfigs,
  manageAdminMcp,
  putModelPrice,
  setAdminToolEnabled,
  setModelCircuit,
  updateFeatureFlag,
  updateModelConfig,
} from '@yuanai/core/api'
import type { ModelConfig } from '@yuanai/types'
import { useTranslations } from 'next-intl'
import type { ReactNode } from 'react'

import { Action, formList, formNumber, formText } from '../Action'
import { Status } from '../Controls'
import { DataTable, QueryToolbar, DataView, useAdminData, useFormat } from '../DataView'

/** 从代码目录和覆盖层合成可编辑模型；目录只读取明确字段。 */
function modelRows(configs: ModelConfig[], catalog: unknown[]): ModelConfig[] {
  const rows = new Map(configs.map((config) => [config.modelKey, config]))
  for (const item of catalog) {
    if (typeof item !== 'object' || item === null || !('id' in item) || typeof item.id !== 'string')
      continue
    if (!rows.has(item.id))
      rows.set(item.id, {
        modelKey: item.id,
        displayName: 'name' in item && typeof item.name === 'string' ? item.name : item.id,
        enabled: true,
        circuitState: 'closed',
      })
  }
  return [...rows.values()].sort((a, b) => a.modelKey.localeCompare(b.modelKey))
}

/** 模型启停、限额、区域、灰度、价格版本与熔断。 */
export function ModelsPage(): ReactNode {
  const t = useTranslations()
  const f = useFormat()
  const query = useAdminData(['models'], listModelConfigs)
  const rows = query.data ? modelRows(query.data.configs, query.data.catalog) : []
  return (
    <>
      <h1>{t('nav.models-and-providers')}</h1>
      <DataView query={query} empty={rows.length === 0}>
        {() => (
          <DataTable
            caption={t('nav.models-and-providers')}
            rows={rows}
            rowKey={(row) => row.modelKey}
            columns={[
              {
                label: t('fields.model'),
                render: (row) => (
                  <span title={row.modelKey}>
                    {row.displayName ?? row.modelKey}
                    <small className="muted model-key">{row.modelKey}</small>
                  </span>
                ),
              },
              {
                label: t('fields.enabled'),
                render: (row) => t(row.enabled ? 'common.enabled' : 'common.disabled'),
              },
              {
                label: t('fields.dataRegion'),
                render: (row) => row.dataRegion ?? t('common.unknown'),
              },
              {
                label: t('fields.dailyTokenLimit'),
                render: (row) =>
                  row.dailyTokenLimit === null || row.dailyTokenLimit === undefined
                    ? t('common.none')
                    : f.number(row.dailyTokenLimit),
              },
              {
                label: t('fields.circuitState'),
                render: (row) => <Status value={row.circuitState} />,
              },
              {
                label: t('common.actions'),
                render: (row) => (
                  <div className="row-actions">
                    <Action
                      label={t('actions.edit')}
                      target={row.modelKey}
                      permission="admin.models:write"
                      onConfirm={(form) =>
                        updateModelConfig(row.modelKey, {
                          displayName: formText(form, 'displayName') || null,
                          enabled: form.has('enabled'),
                          dailyTokenLimit: formNumber(form, 'dailyTokenLimit'),
                          fallbackModelKey: formText(form, 'fallbackModelKey') || null,
                          dataRegion: formText(form, 'dataRegion') || null,
                          grayTenantIds: formList(form, 'grayTenantIds'),
                          grayUserIds: formList(form, 'grayUserIds'),
                        })
                      }
                    >
                      <label>
                        {t('fields.displayName')}
                        <input name="displayName" defaultValue={row.displayName ?? ''} />
                      </label>
                      <label className="check">
                        <input name="enabled" type="checkbox" defaultChecked={row.enabled} />
                        {t('fields.enabled')}
                      </label>
                      <label>
                        {t('fields.dailyTokenLimit')}
                        <input
                          name="dailyTokenLimit"
                          type="number"
                          min={0}
                          max={2147483647}
                          step={1}
                          defaultValue={row.dailyTokenLimit ?? ''}
                        />
                      </label>
                      <label>
                        {t('fields.fallbackModelKey')}
                        <select name="fallbackModelKey" defaultValue={row.fallbackModelKey ?? ''}>
                          <option value="">{t('common.none')}</option>
                          {rows
                            .filter((item) => item.modelKey !== row.modelKey)
                            .map((item) => (
                              <option key={item.modelKey}>{item.modelKey}</option>
                            ))}
                        </select>
                      </label>
                      <label>
                        {t('fields.dataRegion')}
                        <input name="dataRegion" defaultValue={row.dataRegion ?? ''} />
                      </label>
                      <label>
                        {t('fields.tenantIds')}
                        <input
                          name="grayTenantIds"
                          defaultValue={row.grayTenantIds?.join(',') ?? ''}
                        />
                      </label>
                      <label>
                        {t('fields.userIds')}
                        <input name="grayUserIds" defaultValue={row.grayUserIds?.join(',') ?? ''} />
                      </label>
                    </Action>
                    <Action
                      label={t('actions.prices')}
                      target={row.modelKey}
                      permission="admin.models:write"
                      onConfirm={(form) =>
                        putModelPrice(row.modelKey, {
                          input: Number(formText(form, 'input')),
                          output: Number(formText(form, 'output')),
                          cachedInput: formNumber(form, 'cachedInput'),
                          reasoning: formNumber(form, 'reasoning'),
                          embedding: formNumber(form, 'embedding'),
                          image: formNumber(form, 'image'),
                          audio: formNumber(form, 'audio'),
                        })
                      }
                    >
                      {[
                        'input',
                        'output',
                        'cachedInput',
                        'reasoning',
                        'embedding',
                        'image',
                        'audio',
                      ].map((field) => (
                        <label key={field}>
                          {t(`fields.${field}`)}
                          <input
                            name={field}
                            type="number"
                            min={0}
                            step="any"
                            required={field === 'input' || field === 'output'}
                          />
                        </label>
                      ))}
                    </Action>
                    <Action
                      label={t(
                        row.circuitState === 'open' ? 'actions.circuitClose' : 'actions.circuitOpen'
                      )}
                      target={row.modelKey}
                      permission="admin.models:write"
                      danger={row.circuitState !== 'open'}
                      onConfirm={(form) =>
                        setModelCircuit(
                          row.modelKey,
                          row.circuitState === 'open' ? 'closed' : 'open',
                          formText(form, 'reason')
                        )
                      }
                    >
                      <label>
                        {t('fields.reason')}
                        <textarea name="reason" required={row.circuitState !== 'open'} />
                      </label>
                    </Action>
                  </div>
                ),
              },
            ]}
          />
        )}
      </DataView>
    </>
  )
}

/** 功能开关的灰度条件支持显式清空。 */
export function FlagsPage(): ReactNode {
  const t = useTranslations()
  const query = useAdminData(['flags'], listFeatureFlags)
  return (
    <>
      <h1>{t('nav.feature-flags')}</h1>
      <p className="muted">{t('flags.help')}</p>
      <QueryToolbar query={query} label={t('nav.feature-flags')}>
        <Action
          label={t(
            query.data?.flags.some((flag) => flag.key === 'agent.paused' && flag.enabled)
              ? 'flags.resume'
              : 'flags.pause'
          )}
          target={t('flags.platform')}
          permission="admin.flags:write"
          danger
          disabled={!query.isSuccess}
          onConfirm={() =>
            updateFeatureFlag('agent.paused', {
              enabled: !query.data?.flags.some(
                (flag) => flag.key === 'agent.paused' && flag.enabled
              ),
            })
          }
        />
      </QueryToolbar>
      <DataView showRefresh={false} query={query} empty={query.data?.flags.length === 0}>
        {(data) => (
          <DataTable
            caption={t('nav.feature-flags')}
            rows={data.flags}
            rowKey={(row) => row.key}
            columns={[
              { label: t('fields.key'), render: (row) => row.key },
              {
                label: t('fields.description'),
                render: (row) => row.description || t('common.none'),
              },
              {
                label: t('fields.enabled'),
                render: (row) => t(row.enabled ? 'common.enabled' : 'common.disabled'),
              },
              {
                label: t('fields.rolloutPercent'),
                render: (row) =>
                  row.rolloutPercent === null || row.rolloutPercent === undefined
                    ? t('common.none')
                    : `${row.rolloutPercent}%`,
              },
              {
                label: t('common.actions'),
                render: (row) => (
                  <Action
                    label={t('actions.edit')}
                    target={row.key}
                    permission="admin.flags:write"
                    onConfirm={(form) =>
                      updateFeatureFlag(row.key, {
                        description: formText(form, 'description'),
                        enabled: form.has('enabled'),
                        rolloutPercent: formNumber(form, 'rolloutPercent'),
                        tenantIds: formList(form, 'tenantIds'),
                        userIds: formList(form, 'userIds'),
                        clientVersions: formList(form, 'clientVersions'),
                      })
                    }
                  >
                    <label>
                      {t('fields.description')}
                      <input name="description" defaultValue={row.description} />
                    </label>
                    <label className="check">
                      <input name="enabled" type="checkbox" defaultChecked={row.enabled} />
                      {t('fields.enabled')}
                    </label>
                    <label>
                      {t('fields.rolloutPercent')}
                      <input
                        name="rolloutPercent"
                        type="number"
                        min={0}
                        max={100}
                        step={1}
                        defaultValue={row.rolloutPercent ?? ''}
                      />
                    </label>
                    {(['tenantIds', 'userIds', 'clientVersions'] as const).map((field) => (
                      <label key={field}>
                        {t(`fields.${field}`)}
                        <input name={field} defaultValue={row[field]?.join(',') ?? ''} />
                      </label>
                    ))}
                  </Action>
                ),
              },
            ]}
          />
        )}
      </DataView>
    </>
  )
}

/** 平台工具和 MCP 管理不返回地址、凭证或参数正文。 */
export function ToolsPage(): ReactNode {
  const t = useTranslations()
  const f = useFormat()
  const query = useAdminData(['tools'], getAdminTools)
  return (
    <>
      <h1>{t('nav.tools-and-connectors')}</h1>
      <DataView
        query={query}
        empty={query.data?.tools.length === 0 && query.data.servers.length === 0}
      >
        {(data) => (
          <>
            <section className="panel">
              <h2>{t('diagnostic.tools')}</h2>
              {data.tools.length === 0 ? (
                <p>{t('common.empty')}</p>
              ) : (
                <DataTable
                  caption={t('diagnostic.tools')}
                  rows={data.tools}
                  rowKey={(row) => row.name}
                  columns={[
                    { label: t('fields.toolName'), render: (row) => row.name },
                    { label: t('fields.version'), render: (row) => row.version },
                    { label: t('fields.riskLevel'), render: (row) => row.riskLevel },
                    { label: t('fields.sideEffect'), render: (row) => row.sideEffect },
                    {
                      label: t('fields.dataRegion'),
                      render: (row) => row.dataRegion ?? t('common.unknown'),
                    },
                    {
                      label: t('fields.enabled'),
                      render: (row) => t(row.enabled ? 'common.enabled' : 'common.disabled'),
                    },
                    {
                      label: t('common.actions'),
                      render: (row) => (
                        <Action
                          label={t(row.enabled ? 'actions.disable' : 'actions.enable')}
                          target={row.name}
                          permission="admin.tools:write"
                          danger={row.enabled}
                          onConfirm={() => setAdminToolEnabled(row.name, !row.enabled)}
                        />
                      ),
                    },
                  ]}
                />
              )}
            </section>
            <section className="panel">
              <h2>{t('fields.connectors')}</h2>
              {data.servers.length === 0 ? (
                <p>{t('common.empty')}</p>
              ) : (
                <DataTable
                  caption={t('fields.connectors')}
                  rows={data.servers}
                  rowKey={(row) => row.id}
                  columns={[
                    { label: t('fields.name'), render: (row) => row.name },
                    { label: t('fields.transport'), render: (row) => row.transport },
                    { label: t('fields.status'), render: (row) => <Status value={row.status} /> },
                    {
                      label: t('fields.lastVerifiedAt'),
                      render: (row) => f.date(row.lastVerifiedAt),
                    },
                    {
                      label: t('common.actions'),
                      render: (row) => (
                        <div className="row-actions">
                          <Action
                            label={t('actions.testMcp')}
                            target={row.name}
                            permission="admin.tools:write"
                            onConfirm={() => manageAdminMcp(row.id, 'test')}
                          />
                          <Action
                            label={t('actions.enableMcp')}
                            target={row.name}
                            permission="admin.tools:write"
                            disabled={row.tools.length === 0}
                            onConfirm={(form) =>
                              enableAdminMcp(
                                row.id,
                                row.tools.filter((tool) => form.has(tool))
                              )
                            }
                          >
                            {row.tools.map((tool) => (
                              <label key={tool} className="check">
                                <input
                                  name={tool}
                                  type="checkbox"
                                  defaultChecked={row.enabledTools.includes(tool)}
                                />
                                {tool}
                              </label>
                            ))}
                          </Action>
                          <Action
                            label={t('actions.disable')}
                            target={row.name}
                            permission="admin.tools:write"
                            danger
                            onConfirm={() => manageAdminMcp(row.id, 'disable')}
                          />
                          <Action
                            label={t('actions.deleteMcp')}
                            target={row.name}
                            permission="admin.tools:write"
                            danger
                            onConfirm={() => deleteAdminMcp(row.id)}
                          />
                        </div>
                      ),
                    },
                  ]}
                />
              )}
            </section>
          </>
        )}
      </DataView>
    </>
  )
}
