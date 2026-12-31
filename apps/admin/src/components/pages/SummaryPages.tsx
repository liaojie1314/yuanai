'use client'

import { getAdminOverview, getSystemHealth, getUsageCost } from '@yuanai/core/api'
import { useTranslations } from 'next-intl'
import { useState } from 'react'
import type { ReactNode } from 'react'

import { RankingChart, RunOutcomeChart } from '../Charts'

import { DataTable, QueryToolbar, DataView, Metric, useAdminData, useFormat } from '../DataView'

/** 数据库聚合的运营总览。 */
export function OverviewPage(): ReactNode {
  const t = useTranslations()
  const f = useFormat()
  const [hours, setHours] = useState(24)
  const query = useAdminData(['overview', hours], () => getAdminOverview(hours))
  return (
    <>
      <h1>{t('nav.overview')}</h1>
      <p className="muted">{t('overview.source')}</p>
      <QueryToolbar query={query} label={t('overview.window')}>
        <label>
          {t('overview.window')}
          <select value={hours} onChange={(event) => setHours(Number(event.target.value))}>
            <option value={24}>{t('overview.day')}</option>
            <option value={168}>{t('overview.week')}</option>
          </select>
        </label>
      </QueryToolbar>
      <DataView showRefresh={false} query={query}>
        {(data) => (
          <>
            <div className="metrics">
              <Metric label={t('overview.totalRuns')} value={f.number(data.runs.total)} />
              <Metric
                label={t('overview.successRate')}
                value={
                  data.runs.successRate === null
                    ? t('common.unknown')
                    : `${f.number(data.runs.successRate * 100)}%`
                }
              />
              <Metric label={t('overview.activeUsers')} value={f.number(data.activeUsers)} />
              <Metric label={t('fields.costCny')} value={f.money(data.estimatedCostCny)} />
              <Metric label={t('overview.p50')} value={f.number(data.latency.p50Seconds)} />
              <Metric label={t('overview.p95')} value={f.number(data.latency.p95Seconds)} />
              <Metric
                label={t('overview.queueTime')}
                value={f.number(data.latency.averageQueueSeconds)}
              />
              <Metric label={t('fields.tokens')} value={f.number(data.tokens)} />
            </div>
            <div className="grid-two chart-grid">
              <section className="panel">
                <RunOutcomeChart
                  total={data.runs.total}
                  succeeded={data.runs.succeeded}
                  failed={data.runs.failed}
                />
              </section>
              <section className="panel">
                <RankingChart
                  title={t('overview.failures')}
                  items={data.failureHotspots.map((row) => ({
                    key: row.code,
                    label: row.code,
                    value: row.count,
                  }))}
                />
              </section>
            </div>
            <div className="grid-two">
              <section className="panel">
                <h2>{t('overview.resources')}</h2>
                <dl className="definition">
                  <dt>{t('overview.reserved')}</dt>
                  <dd>
                    {f.money(data.reservedCostCny)} · {f.number(data.reservedTokens)} tokens
                  </dd>
                  <dt>{t('overview.waitingBudget')}</dt>
                  <dd>{f.number(data.waitingBudget)}</dd>
                  <dt>{t('overview.tools')}</dt>
                  <dd>
                    {data.toolExecutions.succeeded} / {data.toolExecutions.total}
                  </dd>
                  <dt>{t('overview.approvals')}</dt>
                  <dd>{f.number(data.approvals.avgWaitSeconds)}</dd>
                  <dt>{t('overview.nodes')}</dt>
                  <dd>
                    {data.nodes.online} / {data.nodes.total}
                  </dd>
                </dl>
              </section>
              <section className="panel">
                <h2>{t('nav.safety-events')}</h2>
                {data.safetyEvents.length === 0 ? (
                  <p>{t('common.empty')}</p>
                ) : (
                  <DataTable
                    caption={t('nav.safety-events')}
                    rows={data.safetyEvents}
                    rowKey={(row) => row.kind}
                    columns={[
                      { label: t('fields.kind'), render: (row) => row.kind },
                      { label: t('fields.count'), render: (row) => f.number(row.count) },
                    ]}
                  />
                )}
              </section>
            </div>
          </>
        )}
      </DataView>
    </>
  )
}

/** 成本只展示账本已结算消费，窗口与维度均由后端计算。 */
export function CostPage(): ReactNode {
  const t = useTranslations()
  const f = useFormat()
  const [group, setGroup] = useState('model')
  const [days, setDays] = useState(30)
  const query = useAdminData(['cost', group, days], () => getUsageCost(group, days))
  return (
    <>
      <h1>{t('nav.usage-and-cost')}</h1>
      <p className="muted">{t('cost.source')}</p>
      <div className="toolbar">
        <label>
          {t('fields.groupBy')}
          <select value={group} onChange={(event) => setGroup(event.target.value)}>
            {['model', 'user', 'assistant', 'automation'].map((value) => (
              <option key={value} value={value}>
                {t(`cost.${value}`)}
              </option>
            ))}
          </select>
        </label>
        <label>
          {t('cost.days')}
          <select value={days} onChange={(event) => setDays(Number(event.target.value))}>
            {[1, 7, 30, 90].map((value) => (
              <option key={value} value={value}>
                {value}
              </option>
            ))}
          </select>
        </label>
      </div>
      <DataView query={query} empty={query.data?.rows.length === 0}>
        {(data) => (
          <>
            <section className="panel cost-chart-panel">
              <RankingChart
                title={t('charts.costComparison')}
                items={data.rows.map((row) => ({
                  key: row.key,
                  label: row.label ?? t('common.unknown'),
                  value: row.costCny,
                }))}
                formatValue={f.money}
                emptyMessage={t('charts.noCost')}
              />
            </section>
            <DataTable
              caption={t('nav.usage-and-cost')}
              rows={data.rows}
              rowKey={(row) => row.key}
              columns={[
                {
                  label: t('fields.name'),
                  render: (row) => <span title={row.key}>{row.label ?? t('common.unknown')}</span>,
                },
                { label: t('fields.tokens'), render: (row) => f.number(row.tokens) },
                { label: t('fields.costCny'), render: (row) => f.money(row.costCny) },
              ]}
            />
          </>
        )}
      </DataView>
    </>
  )
}

/** 实时健康组件与实际磁盘、worker 心跳。 */
export function HealthPage(): ReactNode {
  const t = useTranslations()
  const f = useFormat()
  const query = useAdminData(['health'], getSystemHealth)
  return (
    <>
      <h1>{t('nav.system-health')}</h1>
      <p className="muted">{t('health.source')}</p>
      <DataView query={query}>
        {(data) => (
          <>
            <div className="metrics">
              <Metric
                label={t('fields.status')}
                value={
                  <span className={`status ${data.status === 'ok' ? 'success' : 'danger'}`}>
                    {t(`health.${data.status}`)}
                  </span>
                }
              />
              <Metric label={t('health.db')} value={t(`health.${data.db}`)} />
              <Metric label={t('health.redis')} value={t(`health.${data.redis}`)} />
              <Metric
                label={t('health.disk')}
                value={
                  data.disk
                    ? `${f.number(data.disk.freeBytes / 2 ** 30)} / ${f.number(data.disk.totalBytes / 2 ** 30)} GiB`
                    : t('common.unknown')
                }
              />
            </div>
            <section className="panel">
              <h2>{t('health.workers')}</h2>
              {Object.keys(data.workers).length === 0 ? (
                <p>{t('common.empty')}</p>
              ) : (
                <DataTable
                  caption={t('health.workers')}
                  rows={Object.entries(data.workers)}
                  rowKey={([name]) => name}
                  columns={[
                    { label: t('fields.name'), render: ([name]) => name },
                    {
                      label: t('fields.status'),
                      render: ([, status]) => (
                        <span className={`status ${status === 'ok' ? 'success' : 'danger'}`}>
                          {t(`health.${status}`)}
                        </span>
                      ),
                    },
                    {
                      label: t('fields.lastSeenAt'),
                      render: ([name]) => f.date(data.queues.workerHeartbeats[name]),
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
