'use client'

import { useTranslations } from 'next-intl'
import type { ReactNode } from 'react'

import { useFormat } from './DataView'

/** 排序图只使用响应中的真实数量或费用。 */
export interface RankingItem {
  key: string
  label: string
  value: number
}

/** 当前统计窗口内的运行结果分布；其他状态不推断成成功或失败。 */
export function RunOutcomeChart({
  total,
  succeeded,
  failed,
}: {
  total: number
  succeeded: number
  failed: number
}): ReactNode {
  const t = useTranslations()
  const f = useFormat()
  const rows = [
    { key: 'succeeded', label: t('status.succeeded'), value: succeeded },
    { key: 'failed', label: t('status.failed'), value: failed },
    { key: 'other', label: t('charts.other'), value: Math.max(0, total - succeeded - failed) },
  ]
  let offset = 0
  return (
    <figure className="chart" aria-label={t('charts.runOutcomes')}>
      <figcaption>{t('charts.runOutcomes')}</figcaption>
      {total <= 0 ? (
        <p className="chart-empty">{t('charts.noRuns')}</p>
      ) : (
        <div className="outcome-chart">
          <svg
            className="outcome-ring"
            viewBox="0 0 120 120"
            role="img"
            aria-label={t('charts.runSummary', { total })}
          >
            <circle className="chart-track" cx={60} cy={60} r={43} fill="none" strokeWidth={12} />
            {rows.map((row) => {
              const share = (row.value / total) * 100
              const start = offset
              offset += share
              return (
                <circle
                  key={row.key}
                  className={`chart-segment chart-${row.key}`}
                  cx={60}
                  cy={60}
                  r={43}
                  fill="none"
                  strokeWidth={12}
                  pathLength={100}
                  strokeDasharray={`${share} ${100 - share}`}
                  strokeDashoffset={-start}
                  transform="rotate(-90 60 60)"
                  aria-label={`${row.label}: ${row.value}`}
                />
              )
            })}
            <text x={60} y={61} textAnchor="middle" className="chart-total">
              {f.number(total)}
            </text>
            <text x={60} y={77} textAnchor="middle" className="chart-total-label">
              {t('fields.runs')}
            </text>
          </svg>
          <ul className="chart-legend">
            {rows.map((row) => (
              <li key={row.key}>
                <span className={`chart-swatch chart-${row.key}`} aria-hidden="true" />
                <span>{row.label}</span>
                <strong>{f.number(row.value)}</strong>
                <small>{f.number((row.value / total) * 100)}%</small>
              </li>
            ))}
          </ul>
        </div>
      )}
    </figure>
  )
}

/** 水平条形按当前最大值定比例，标签与精确数值保持可读。 */
export function RankingChart({
  title,
  items,
  formatValue,
  emptyMessage,
}: {
  title: string
  items: RankingItem[]
  formatValue?: (value: number) => string
  emptyMessage?: string
}): ReactNode {
  const t = useTranslations()
  const f = useFormat()
  const rows = [...items].sort((a, b) => b.value - a.value).slice(0, 8)
  const maximum = Math.max(0, ...rows.map((row) => row.value))
  const format = formatValue ?? f.number
  return (
    <figure className="chart" aria-label={title}>
      <figcaption>{title}</figcaption>
      {maximum <= 0 ? (
        <p className="chart-empty">{emptyMessage ?? t('common.empty')}</p>
      ) : (
        <>
          <ol className="ranking-chart">
            {rows.map((row) => (
              <li key={row.key}>
                <div className="chart-row-label">
                  <span title={row.label}>{row.label}</span>
                  <strong>{format(row.value)}</strong>
                </div>
                <div
                  className="chart-bar-track"
                  role="meter"
                  aria-label={row.label}
                  aria-valuemin={0}
                  aria-valuemax={maximum}
                  aria-valuenow={row.value}
                  aria-valuetext={format(row.value)}
                >
                  <span
                    className="chart-bar-fill"
                    style={{ width: `${(row.value / maximum) * 100}%` }}
                  />
                </div>
              </li>
            ))}
          </ol>
          <p className="chart-note">{t('charts.rankingNote')}</p>
        </>
      )}
    </figure>
  )
}
