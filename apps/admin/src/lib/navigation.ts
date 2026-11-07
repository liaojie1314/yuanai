/** 导航与真实权限点一一对应；路由与该表由测试双向校验。 */
export const ADMIN_NAV = [
  { slug: 'overview', icon: 'overview', group: 'operations', permission: 'admin.runs:read' },
  { slug: 'users', icon: 'users', group: 'resources', permission: 'admin.users:read' },
  { slug: 'tenants', icon: 'tenants', group: 'resources', permission: 'admin.tenants:read' },
  { slug: 'agent-runs', icon: 'runs', group: 'operations', permission: 'admin.runs:read' },
  { slug: 'approvals', icon: 'approvals', group: 'operations', permission: 'admin.approvals:read' },
  {
    slug: 'tools-and-connectors',
    icon: 'tools',
    group: 'resources',
    permission: 'admin.tools:read',
  },
  { slug: 'execution-nodes', icon: 'nodes', group: 'resources', permission: 'admin.nodes:read' },
  {
    slug: 'models-and-providers',
    icon: 'models',
    group: 'resources',
    permission: 'admin.models:read',
  },
  { slug: 'usage-and-cost', icon: 'cost', group: 'operations', permission: 'admin.costs:read' },
  {
    slug: 'automations',
    icon: 'automations',
    group: 'operations',
    permission: 'admin.automations:read',
  },
  { slug: 'queues-and-dlq', icon: 'queues', group: 'operations', permission: 'admin.queues:read' },
  { slug: 'safety-events', icon: 'safety', group: 'governance', permission: 'admin.safety:read' },
  { slug: 'audit-log', icon: 'audit', group: 'governance', permission: 'admin.audit:read' },
  { slug: 'feature-flags', icon: 'flags', group: 'governance', permission: 'admin.flags:read' },
  { slug: 'system-health', icon: 'health', group: 'governance', permission: 'admin.system:read' },
] as const

/** 已批准的十五个后台页面。 */
export type AdminSection = (typeof ADMIN_NAV)[number]['slug']
