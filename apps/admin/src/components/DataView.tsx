'use client'

import { useQuery } from '@tanstack/react-query'
import { useAuthStore } from '@yuanai/core/stores'
import { Button } from '@yuanai/ui'
import { useLocale, useTranslations } from 'next-intl'
import type { ReactNode } from 'react'
import type { UseQueryResult } from '@tanstack/react-query'

import { ErrorNotice } from './Controls'

/** 所有后台数据按账户隔离缓存。 */
export function useAdminData<T>(
  key: readonly unknown[],
  queryFn: () => Promise<T>,
  enabled = true
): UseQueryResult<T, Error> {
  const userId = useAuthStore((state) => state.user?.id)
  const token = useAuthStore((state) => state.accessToken)
  return useQuery({
    queryKey: ['admin', ...key, userId],
    queryFn,
    enabled: Boolean(token) && enabled,
    retry: false,
  })
}

/** 统一加载、失败、空态和手动刷新入口。 */
export function DataView<T>({
  query,
  empty = false,
  showRefresh = true,
  children,
}: {
  query: UseQueryResult<T, Error>
  empty?: boolean
  showRefresh?: boolean
  children: (data: T) => ReactNode
}): ReactNode {
  const t = useTranslations('common')
  if (query.isPending)
    return (
      <p role="status" className="notice">
        {t('loading')}
      </p>
    )
  if (query.isError)
    return (
      <section className="notice">
        <ErrorNotice error={query.error} />
        <Button
          variant="secondary"
          onClick={() => {
            void query.refetch()
          }}
        >
          {t('retry')}
        </Button>
      </section>
    )
  return (
    <>
      {showRefresh ? (
        <div className="refresh">
          <Button
            variant="ghost"
            size="sm"
            onClick={() => {
              void query.refetch()
            }}
            disabled={query.isFetching}
          >
            {t('refresh')}
          </Button>
        </div>
      ) : null}
      {empty ? <p className="notice">{t('empty')}</p> : children(query.data)}
    </>
  )
}

/** 单个筛选与刷新共享一行，不为一个控件绘制整行卡片。 */
export function QueryToolbar<T>({
  query,
  label,
  children,
}: {
  query: UseQueryResult<T, Error>
  label: string
  children: ReactNode
}): ReactNode {
  const t = useTranslations('common')
  return (
    <div className="toolbar toolbar--compact" role="group" aria-label={label}>
      <div className="toolbar-controls">{children}</div>
      <Button
        className="toolbar-refresh"
        variant="ghost"
        size="sm"
        disabled={query.isFetching}
        onClick={() => {
          void query.refetch()
        }}
      >
        {t('refresh')}
      </Button>
    </div>
  )
}

/** 表格列显式定义可显示的字段，避免直接输出任意响应对象。 */
export interface Column<T> {
  label: string
  render: (row: T) => ReactNode
}

/** 使用原生表格和可滚动容器展示运营数据。 */
export function DataTable<T>({
  rows,
  columns,
  rowKey,
  caption,
}: {
  rows: T[]
  columns: Column<T>[]
  rowKey: (row: T) => string | number
  caption: string
}): ReactNode {
  return (
    <div className="table-scroll" tabIndex={0} role="region" aria-label={caption}>
      <table>
        <caption className="sr-only">{caption}</caption>
        <thead>
          <tr>
            {columns.map((column) => (
              <th key={column.label} scope="col">
                {column.label}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={rowKey(row)}>
              {columns.map((column) => (
                <td key={column.label}>{column.render(row)}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

/** 服务端分页；未知总数时仅依据本页长度判断下一页。 */
export function Pagination({
  offset,
  count,
  total,
  onChange,
  size = 20,
}: {
  offset: number
  count: number
  total?: number
  onChange: (offset: number) => void
  size?: number
}): ReactNode {
  const t = useTranslations('common')
  return (
    <nav className="pagination" aria-label={t('pagination')}>
      <Button
        variant="secondary"
        size="sm"
        disabled={offset === 0}
        onClick={() => onChange(Math.max(0, offset - size))}
      >
        {t('previous')}
      </Button>
      <span>{t('page', { page: Math.floor(offset / size) + 1 })}</span>
      <Button
        variant="secondary"
        size="sm"
        disabled={total === undefined ? count < size : offset + size >= total}
        onClick={() => onChange(offset + size)}
      >
        {t('next')}
      </Button>
    </nav>
  )
}

/** 按当前语言格式化数值、时间与人民币。 */
export function useFormat(): {
  number: (value: number | null | undefined) => string
  date: (value: string | null | undefined) => string
  money: (value: number) => string
} {
  const locale = useLocale()
  const t = useTranslations('common')
  return {
    number: (value) =>
      value === null || value === undefined
        ? t('unknown')
        : new Intl.NumberFormat(locale, { maximumFractionDigits: 2 }).format(value),
    date: (value) =>
      value && Number.isFinite(Date.parse(value))
        ? new Intl.DateTimeFormat(locale, { dateStyle: 'medium', timeStyle: 'short' }).format(
            new Date(value)
          )
        : t('unknown'),
    money: (value) =>
      new Intl.NumberFormat(locale, {
        style: 'currency',
        currency: 'CNY',
        maximumFractionDigits: 4,
      }).format(value),
  }
}

/** 用名称和值呈现聚合指标。 */
export function Metric({ label, value }: { label: string; value: ReactNode }): ReactNode {
  return (
    <div className="metric">
      <span className="muted">{label}</span>
      <strong>{value}</strong>
    </div>
  )
}
