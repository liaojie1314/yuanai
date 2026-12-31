'use client'

import { useEffect, useState } from 'react'
import type { FormEvent, JSX } from 'react'
import Link from 'next/link'
import { useRouter } from 'next/navigation'
import { useLocale, useTranslations } from 'next-intl'
import { useAutomations, useMyBudgets, useMyUsage, useUpdateAutomation } from '@yuanai/core/hooks'
import { useAuthStore } from '@yuanai/core/stores'
import type { AutomationBudget, UsageGroup, UsagePeriod, UserBudget } from '@yuanai/types'

import { resolveApiErrorMessage } from '@/lib/apiError'
import './agent.css'
import './usage.css'

const PERIODS: readonly UsagePeriod[] = ['today', 'month']
const GROUPS: readonly UsageGroup[] = ['model', 'assistant', 'automation']
const USER_AMOUNTS = ['monthlyCostCnyLimit', 'dailyCostCnyLimit'] as const
const AUTOMATION_AMOUNTS = ['budgetPerRunCny', 'budgetDailyCny', 'budgetMonthlyCny'] as const

/** 按十进制字符串展示金额，保留服务端精度，不经过浮点转换。 */
function money(value: string, locale: string): string {
  const [whole = '0', fraction = ''] = value.split('.')
  return `¥${new Intl.NumberFormat(locale).format(BigInt(whole))}.${fraction.replace(/0+$/, '').padEnd(2, '0')}`
}

function AmountInput({
  label,
  value,
  onChange,
}: {
  label: string
  value: string
  onChange: (value: string) => void
}): JSX.Element {
  return (
    <label>
      {label}
      <input
        type="number"
        min="0"
        max="99999999.9999"
        step="0.0001"
        inputMode="decimal"
        value={value}
        onChange={(event) => onChange(event.target.value)}
      />
    </label>
  )
}

function PersonalBudgetForm({
  budget,
  busy,
  onSave,
}: {
  budget: UserBudget
  busy: boolean
  onSave: (budget: UserBudget) => void
}): JSX.Element {
  const t = useTranslations('usage')
  const [draft, setDraft] = useState({
    monthlyTokenLimit: budget.monthlyTokenLimit?.toString() ?? '',
    monthlyCostCnyLimit: budget.monthlyCostCnyLimit ?? '',
    dailyCostCnyLimit: budget.dailyCostCnyLimit ?? '',
    softWarnPercent: budget.softWarnPercent.toString(),
  })
  function submit(event: FormEvent<HTMLFormElement>): void {
    event.preventDefault()
    onSave({
      monthlyTokenLimit: draft.monthlyTokenLimit === '' ? null : Number(draft.monthlyTokenLimit),
      monthlyCostCnyLimit: draft.monthlyCostCnyLimit === '' ? null : draft.monthlyCostCnyLimit,
      dailyCostCnyLimit: draft.dailyCostCnyLimit === '' ? null : draft.dailyCostCnyLimit,
      softWarnPercent: Number(draft.softWarnPercent),
    })
  }
  return (
    <form aria-label={t('personalBudget')} onSubmit={submit}>
      <fieldset className="usage-fields" disabled={busy}>
        <legend className="sr-only">{t('personalBudget')}</legend>
        {USER_AMOUNTS.map((field) => (
          <AmountInput
            key={field}
            label={t(field)}
            value={draft[field]}
            onChange={(value) => setDraft({ ...draft, [field]: value })}
          />
        ))}
        <label>
          {t('monthlyTokenLimit')}
          <input
            type="number"
            min="0"
            max="2147483647"
            step="1"
            value={draft.monthlyTokenLimit}
            onChange={(event) => setDraft({ ...draft, monthlyTokenLimit: event.target.value })}
          />
        </label>
        <label>
          {t('softWarnPercent')}
          <input
            type="number"
            min="1"
            max="100"
            step="1"
            required
            value={draft.softWarnPercent}
            onChange={(event) => setDraft({ ...draft, softWarnPercent: event.target.value })}
          />
        </label>
        <button className="agent-btn usage-save" type="submit">
          {t(busy ? 'saving' : 'saveBudget')}
        </button>
      </fieldset>
    </form>
  )
}

function AutomationBudgetForm({
  budget,
  busy,
  onSave,
}: {
  budget: AutomationBudget
  busy: boolean
  onSave: (budget: AutomationBudget) => void
}): JSX.Element {
  const t = useTranslations('usage')
  const [draft, setDraft] = useState({
    budgetPerRunCny: budget.budgetPerRunCny ?? '',
    budgetDailyCny: budget.budgetDailyCny ?? '',
    budgetMonthlyCny: budget.budgetMonthlyCny ?? '',
  })
  function submit(event: FormEvent<HTMLFormElement>): void {
    event.preventDefault()
    onSave({
      budgetPerRunCny: draft.budgetPerRunCny === '' ? null : draft.budgetPerRunCny,
      budgetDailyCny: draft.budgetDailyCny === '' ? null : draft.budgetDailyCny,
      budgetMonthlyCny: draft.budgetMonthlyCny === '' ? null : draft.budgetMonthlyCny,
    })
  }
  return (
    <form aria-label={t('automationBudget')} onSubmit={submit}>
      <fieldset className="usage-fields" disabled={busy}>
        <legend className="sr-only">{t('automationBudget')}</legend>
        {AUTOMATION_AMOUNTS.map((field) => (
          <AmountInput
            key={field}
            label={t(field)}
            value={draft[field]}
            onChange={(value) => setDraft({ ...draft, [field]: value })}
          />
        ))}
        <button className="agent-btn usage-save" type="submit">
          {t(busy ? 'saving' : 'saveAutomation')}
        </button>
      </fieldset>
    </form>
  )
}

/** 读取本人真实用量，并编辑用户及单个自动化的预算。 */
export default function UsageCenter(): JSX.Element {
  const t = useTranslations()
  const locale = useLocale()
  const router = useRouter()
  const signedIn = useAuthStore((state) => Boolean(state.accessToken && state.user?.id))
  const [period, setPeriod] = useState<UsagePeriod>('month')
  const [group, setGroup] = useState<UsageGroup>('model')
  const [page, setPage] = useState(0)
  const usage = useMyUsage(period, group, page)
  const { query: budget, save } = useMyBudgets()
  const automations = useAutomations()
  const updateAutomation = useUpdateAutomation()
  const [automationId, setAutomationId] = useState('')
  const automation =
    automations.data?.find((item) => item.id === automationId) ?? automations.data?.[0]

  useEffect(() => {
    const auth = useAuthStore.getState()
    if (!auth.accessToken || !auth.user?.id) router.replace('/login?from=/agent/usage')
  }, [router, signedIn])

  const number = (value: number): string => new Intl.NumberFormat(locale).format(value)

  return (
    <main className="agent-shell usage-center">
      <header className="agent-page-header">
        <div>
          <h1>{t('usage.title')}</h1>
          <p>{t('usage.description')}</p>
        </div>
        <Link href="/settings/agent" className="agent-btn usage-button">
          {t('agentSettings.title')}
        </Link>
      </header>
      <div className="usage-body">
        <section className="usage-panel" aria-labelledby="usage-totals-title">
          <div className="usage-heading">
            <div>
              <h2 id="usage-totals-title">{t('usage.summary')}</h2>
              <p>{t('usage.windowNote')}</p>
            </div>
            <div className="usage-actions" role="group" aria-label={t('usage.period')}>
              {PERIODS.map((value) => (
                <button
                  key={value}
                  type="button"
                  className="agent-btn usage-button"
                  aria-pressed={period === value}
                  onClick={() => {
                    setPeriod(value)
                    setPage(0)
                  }}
                >
                  {t(`usage.${value}`)}
                </button>
              ))}
              <button
                type="button"
                className="agent-btn usage-button"
                disabled={usage.isFetching}
                onClick={() => {
                  void usage.refetch()
                }}
              >
                {t('usage.refresh')}
              </button>
            </div>
          </div>
          {usage.isPending ? (
            <p role="status">{t('common.loading')}</p>
          ) : usage.isError ? (
            <p className="usage-error" role="alert">
              {resolveApiErrorMessage(usage.error, t)}
            </p>
          ) : (
            <>
              <dl className="usage-stats">
                <div>
                  <dt>{t('usage.modelCost')}</dt>
                  <dd>{money(usage.data.costCny, locale)}</dd>
                </div>
                <div>
                  <dt>{t('usage.tokens')}</dt>
                  <dd>{number(usage.data.tokens)}</dd>
                </div>
                <div>
                  <dt>{t('usage.runs')}</dt>
                  <dd>{number(usage.data.runs)}</dd>
                </div>
                <div>
                  <dt>{t('usage.toolCalls')}</dt>
                  <dd>{number(usage.data.toolCalls)}</dd>
                </div>
                <div>
                  <dt>{t('usage.storage')}</dt>
                  <dd>{number(usage.data.storageBytes)} B</dd>
                </div>
                <div>
                  <dt>{t('usage.reserved')}</dt>
                  <dd>{money(usage.data.reservedCostCny, locale)}</dd>
                  <small>
                    {t('usage.reservedTokens', { count: number(usage.data.reservedTokens) })}
                  </small>
                </div>
              </dl>
              <p className="usage-note">{t('usage.coverageNote')}</p>
              <div className="usage-heading usage-breakdown-heading">
                <h3>{t('usage.breakdown')}</h3>
                <div className="usage-actions" role="group" aria-label={t('usage.groupBy')}>
                  {GROUPS.map((value) => (
                    <button
                      key={value}
                      type="button"
                      className="agent-btn usage-button"
                      aria-pressed={group === value}
                      onClick={() => {
                        setGroup(value)
                        setPage(0)
                      }}
                    >
                      {t(`usage.groups.${value}`)}
                    </button>
                  ))}
                </div>
              </div>
              {usage.data.breakdown.length === 0 ? (
                <p className="usage-empty">{t('usage.empty')}</p>
              ) : (
                <div className="usage-table-scroll">
                  <table>
                    <caption className="sr-only">{t('usage.breakdown')}</caption>
                    <thead>
                      <tr>
                        <th>{t('usage.name')}</th>
                        <th>{t('usage.tokens')}</th>
                        <th>{t('usage.modelCost')}</th>
                      </tr>
                    </thead>
                    <tbody>
                      {usage.data.breakdown.map((row) => (
                        <tr key={row.key ?? 'unattributed'}>
                          <th scope="row">
                            {row.label ??
                              t(row.key ? 'usage.deletedResource' : 'usage.unattributed')}
                          </th>
                          <td>{number(row.tokens)}</td>
                          <td>{money(row.costCny, locale)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
              <div className="usage-pagination">
                <span>{t('usage.page', { page: page + 1 })}</span>
                <button
                  type="button"
                  className="agent-btn usage-button"
                  disabled={page === 0}
                  onClick={() => setPage(page - 1)}
                >
                  {t('usage.previous')}
                </button>
                <button
                  type="button"
                  className="agent-btn usage-button"
                  disabled={(page + 1) * 20 >= usage.data.breakdownTotal}
                  onClick={() => setPage(page + 1)}
                >
                  {t('usage.next')}
                </button>
              </div>
            </>
          )}
        </section>
        <section className="usage-panel" aria-labelledby="personal-budget-title">
          <div className="usage-heading">
            <div>
              <h2 id="personal-budget-title">{t('usage.personalBudget')}</h2>
              <p>{t('usage.budgetNote')}</p>
            </div>
            {budget.isError ? (
              <button
                type="button"
                className="agent-btn usage-button"
                onClick={() => {
                  void budget.refetch()
                }}
              >
                {t('usage.retry')}
              </button>
            ) : null}
          </div>
          {budget.isPending ? (
            <p role="status">{t('common.loading')}</p>
          ) : budget.isError ? (
            <p className="usage-error" role="alert">
              {resolveApiErrorMessage(budget.error, t)}
            </p>
          ) : (
            <PersonalBudgetForm
              key={JSON.stringify(budget.data)}
              budget={budget.data}
              busy={save.isPending}
              onSave={save.mutate}
            />
          )}
          {save.isError ? (
            <p className="usage-error" role="alert">
              {resolveApiErrorMessage(save.error, t)}
            </p>
          ) : null}
          {save.isSuccess ? (
            <p className="usage-notice" role="status">
              {t('usage.saved')}
            </p>
          ) : null}
        </section>
        <section className="usage-panel" aria-labelledby="automation-budget-title">
          <div className="usage-heading">
            <div>
              <h2 id="automation-budget-title">{t('usage.automationBudget')}</h2>
              <p>{t('usage.automationNote')}</p>
            </div>
            <Link className="usage-link" href="/agent/automations">
              {t('usage.manageAutomations')}
            </Link>
          </div>
          {automations.isPending ? (
            <p role="status">{t('common.loading')}</p>
          ) : automations.isError ? (
            <div>
              <p className="usage-error" role="alert">
                {resolveApiErrorMessage(automations.error, t)}
              </p>
              <button
                type="button"
                className="agent-btn usage-button"
                onClick={() => {
                  void automations.refetch()
                }}
              >
                {t('usage.retry')}
              </button>
            </div>
          ) : !automation ? (
            <p className="usage-empty">{t('usage.noAutomations')}</p>
          ) : (
            <>
              <label className="usage-select">
                {t('usage.selectAutomation')}
                <select
                  value={automation.id}
                  disabled={updateAutomation.isPending}
                  onChange={(event) => {
                    setAutomationId(event.target.value)
                    updateAutomation.reset()
                  }}
                >
                  {automations.data.map((item) => (
                    <option key={item.id} value={item.id}>
                      {item.name}
                    </option>
                  ))}
                </select>
              </label>
              <AutomationBudgetForm
                key={JSON.stringify([
                  automation.id,
                  ...AUTOMATION_AMOUNTS.map((key) => automation[key]),
                ])}
                budget={automation}
                busy={updateAutomation.isPending}
                onSave={(input) => updateAutomation.mutate({ id: automation.id, input })}
              />
            </>
          )}
          {updateAutomation.isError ? (
            <p className="usage-error" role="alert">
              {resolveApiErrorMessage(updateAutomation.error, t)}
            </p>
          ) : null}
          {updateAutomation.isSuccess ? (
            <p className="usage-notice" role="status">
              {t('usage.automationSaved')}
            </p>
          ) : null}
        </section>
      </div>
    </main>
  )
}
