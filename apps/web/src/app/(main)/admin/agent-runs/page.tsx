import { redirect } from 'next/navigation'

/** 部署时的后台站点配置在请求时读取。 */
export const dynamic = 'force-dynamic'

/** 旧后台入口跳转至独立站点，路径固定且不传递认证凭据。 */
export default function AdminAgentRunsPage(): never {
  const configured = new URL(process.env['ADMIN_URL'] ?? 'http://localhost:3004')
  const origin = ['http:', 'https:'].includes(configured.protocol)
    ? configured.origin
    : 'http://localhost:3004'
  redirect(`${origin}/agent-runs`)
}
