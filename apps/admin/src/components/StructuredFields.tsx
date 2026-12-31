import type { ReactNode } from 'react'

/** 将已授权值呈现为逐字段定义列表，不输出对象序列化文本。 */
export function StructuredFields({ value }: { value: Record<string, unknown> }): ReactNode {
  return (
    <dl className="definition">
      {Object.entries(value).map(([key, item]) => (
        <div key={key}>
          <dt>{key}</dt>
          <dd>
            {typeof item === 'string' || typeof item === 'number' || typeof item === 'boolean'
              ? String(item)
              : item === null
                ? 'null'
                : Array.isArray(item)
                  ? `[${item.length}]`
                  : '…'}
          </dd>
        </div>
      ))}
    </dl>
  )
}
