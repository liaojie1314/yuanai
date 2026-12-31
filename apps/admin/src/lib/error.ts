/** 从标准 HTTP 错误中读取稳定错误码，不向用户展示原始异常正文。 */
export function errorCode(error: unknown): string {
  if (typeof error !== 'object' || error === null || !('response' in error)) return 'generic'
  const response = error.response
  if (typeof response !== 'object' || response === null || !('data' in response)) return 'generic'
  const data = response.data
  if (typeof data !== 'object' || data === null || !('detail' in data)) return 'generic'
  const detail = data.detail
  if (typeof detail === 'string') return detail
  if (
    typeof detail === 'object' &&
    detail !== null &&
    'code' in detail &&
    typeof detail.code === 'string'
  )
    return detail.code
  return 'generic'
}
