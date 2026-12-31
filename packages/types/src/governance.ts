/** 治理与运营后台共享类型（前后端契约）。 */

/** 平台角色；workspace_* 为占位，随共享空间功能启用。 */
export type UserRole =
  | 'user'
  | 'support'
  | 'operator'
  | 'security_admin'
  | 'platform_admin'
  | 'workspace_member'
  | 'workspace_admin'

/** 审计事件（append-only 哈希链上的行）。 */
export interface AuditEvent {
  id: number
  occurredAt: string
  actorUserId?: string
  actorRole?: string
  action: string
  resourceType: string
  resourceId?: string
  outcome: 'success' | 'failure' | 'denied'
  detail?: Record<string, unknown>
}

/** 审计链查询结果；chainValid 为 false 表示链被篡改或损坏。 */
export interface AuditLogPage {
  events: AuditEvent[]
  total: number
  chainValid: boolean
}

/** 安全事件（治理信号流）。 */
export interface SafetyEvent {
  id: number
  kind: string
  severity: 'info' | 'warning' | 'critical'
  userId?: string
  tenantId?: string
  subjectType?: string
  subjectId?: string
  detail?: Record<string, unknown>
  createdAt: string
}

/** 治理开关；作用域条件全部满足才生效（kill switch 语义）。 */
export interface FeatureFlag {
  key: string
  description: string
  enabled: boolean
  rolloutPercent?: number | null
  tenantIds?: string[] | null
  userIds?: string[] | null
  clientVersions?: string[] | null
  updatedBy?: string | null
}

/** 模型治理配置（代码目录之上的覆盖层）。 */
export interface ModelConfig {
  modelKey: string
  displayName?: string | null
  enabled: boolean
  dailyTokenLimit?: number | null
  grayTenantIds?: string[] | null
  grayUserIds?: string[] | null
  fallbackModelKey?: string | null
  dataRegion?: string | null
  circuitState: 'closed' | 'open'
  circuitReason?: string | null
}

/** 模型价格版本（CNY；文本类 per-Mtok，图像音频 per-千次；无价键为 null）。 */
export interface ModelPriceInput {
  input: number
  output: number
  cachedInput?: number | null
  reasoning?: number | null
  embedding?: number | null
  image?: number | null
  audio?: number | null
}

/** 用户预算上限；null 表示不另设此层上限，金额用十进制字符串。 */
export interface UserBudget {
  monthlyTokenLimit: number | null
  monthlyCostCnyLimit: string | null
  dailyCostCnyLimit: string | null
  softWarnPercent: number
}

/** 运营后台一屏聚合。 */
export interface AdminOverview {
  since: string
  runs: { total: number; succeeded: number; failed: number; successRate: number | null }
  activeUsers: number
  tokens: number
  estimatedCostCny: number
  reservedTokens: number
  reservedCostCny: number
  source: 'database'
  latency: {
    p50Seconds: number | null
    p95Seconds: number | null
    averageQueueSeconds: number | null
  }
  failureHotspots: Array<{ code: string; count: number }>
  safetyEvents: Array<{ kind: string; count: number }>
  waitingBudget: number
  toolExecutions: { total: number; succeeded: number }
  approvals: { total: number; avgWaitSeconds: number | null }
  nodes: { total: number; online: number }
}

/** 成本拆分行。 */
export interface UsageCostRow {
  key: string
  label: string | null
  tokens: number
  costCny: number
}

/** 队列与心跳快照。 */
export interface QueueStats {
  available: boolean
  depth: number | null
  processing: number | null
  oldestEnqueuedAt: string | null
  dlqDepth: number | null
  consumedPreviousMinute: number | null
  workerHeartbeats: Record<string, string>
}

/** 死信项；原始载荷不返回，状态来自数据库与可恢复认领记录。 */
export interface DlqEntry {
  id: string
  runId: string | null
  errorCode: string | null
  retryCount: number | null
  state: string
}

/** 运营侧用户行（不含敏感细节）。 */
export interface AdminUser {
  id: string
  email: string
  username: string
  role: UserRole
  isActive: boolean
  mfaEnabled: boolean
  createdAt: string
}

/** 租户行。 */
export interface TenantItem {
  id: string
  name: string
  namespace: string
  kind: string
  members: number
}

/** 执行节点行。 */
export interface NodeItem {
  id: string
  name?: string | null
  status: string
  lastSeenAt?: string | null
  platform: string
  appVersion: string
  protocolVersion: string | null
  requiredProtocolVersion: string
  activeJobCount: number
  currentJobs: Array<{ id: string; toolName: string; status: string }>
}

/** break-glass 窗口；默认路径是用户主动授权（user-grant）。 */
export interface BreakGlassRequest {
  id: string
  targetUserId: string
  requestedBy: string
  targetLabel?: string
  requesterLabel?: string
  ticket: string
  reason: string
  fields: string[]
  durationMinutes: number
  runId: string | null
  expiresAt: string | null
  status: 'pending' | 'approved' | 'denied' | 'expired' | 'revoked'
  approvedBy: string | null
  decidedAt: string | null
  mfaVerified: boolean
  createdAt: string
}

/** 用户针对单个自有运行的主动诊断授权。 */
export interface DiagnosticsGrant {
  id: string
  runId: string | null
  fields: string[]
  durationMinutes: number
  expiresAt: string | null
  status: BreakGlassRequest['status']
  ticket: string
}

/** 运行诊断概要；正文保持结构和哈希，预算预留与消费分别展示。 */
export interface DiagnosticRun {
  id: string
  status: string
  model: string
  requestedModel?: string
  estimatedCostCny: number
  errorCode?: string
  errorMessageHash?: string
  goalHash: string
  goalStructure: string
  modelRouteReason?: string
  policyVersionIds?: Record<string, number>
  reservedTokens: number
  reservedCostCny: number
  queuedAt?: string
  startedAt?: string
  finishedAt?: string
}

/** 步骤诊断；输入输出只有字段类型和哈希。 */
export interface DiagnosticStep {
  sequence: number
  kind: string
  status: string
  errorCode?: string
  errorMessageHash?: string
  inputHash?: string
  inputStructure: Record<string, string>
  outputHash?: string
  outputStructure: Record<string, string>
  startedAt?: string
  finishedAt?: string
}

/** 工具诊断；唯一可授权内容为已强制脱敏的参数预览。 */
export interface DiagnosticTool {
  id: string
  toolName: string
  status: string
  argumentsHash: string
  argumentsStructure: Record<string, string>
  argumentsPreview?: Record<string, unknown>
  errorCode?: string
  errorMessageHash?: string
  resultHash?: string
  resultStructure: Record<string, string>
  nodeId?: string
  sideEffect: string
}

/** 后端完成授权检查与访问审计后返回的诊断包。 */
export interface RunDiagnostic {
  run: DiagnosticRun
  timeline: Array<{ sequence: number; eventType: string; createdAt: string }>
  steps: DiagnosticStep[]
  tools: DiagnosticTool[]
  contentExpiresAt?: string
}

/** 安全重试结果；runId 指新运行，原失败历史保留。 */
export interface DiagnosticRetry {
  runId: string
  status: string
}

/** 与后端预算闸一致的 UTC 结算窗口。 */
export type UsagePeriod = 'today' | 'month'

/** 个人费用可使用的分组维度。 */
export type UsageGroup = 'model' | 'assistant' | 'automation'

/** 已结算模型费用的单个分组，历史资源名称可以为空。 */
export interface UsageBreakdown {
  key: string | null
  label: string | null
  tokens: number
  costCny: string
}

/** 用户自己的账本汇总及当前文件占用，金额保持服务端精度。 */
export interface MeUsage {
  period: UsagePeriod
  groupBy: UsageGroup
  since: string
  timezone: 'UTC'
  reservedTokens: number
  reservedCostCny: string
  runs: number
  tokens: number
  costCny: string
  toolCalls: number
  storageBytes: number
  breakdown: UsageBreakdown[]
  breakdownTotal: number
}

/** 用户权限总览的授权分类。 */
export type MePermissionKind = 'tool' | 'connection' | 'device' | 'memory' | 'automation'

/** 权限总览里的单项授权配置，不包含凭据或资源正文。 */
export interface MePermissionItem {
  id: string
  kind: MePermissionKind
  name: string
  scopes: string[]
  executionLocation: 'cloud' | 'desktop' | 'per_tool'
  grantedAt: string
  expiresAt: string | null
  lastUsedAt: string | null
  lastRunId: string | null
  revocable: boolean
}

/** 权限总览聚合。 */
export interface MePermissions {
  items: MePermissionItem[]
  total: number
  counts: Record<MePermissionKind, number>
  agentPaused: boolean
}

/** 数据删除支持的业务范围；审计与计费历史独立保留。 */
export type DataScope =
  'conversations' | 'runs' | 'memories' | 'knowledge' | 'skills' | 'automations' | 'all_account'

/** 数据权利异步任务；导出正文由独立的所有者下载接口返回。 */
export interface DataJob {
  id: string
  operation: 'export' | 'delete' | 'purge_local'
  scope: DataScope
  status: 'pending' | 'running' | 'completed' | 'failed'
  progress: number
  completedItems: number
  totalItems: number
  nodeId: string | null
  error: string | null
  createdAt: string
  finishedAt: string | null
  expiresAt: string | null
  downloadAvailable: boolean
  receiptToken: string | null
}

/** 本人数据任务的持久历史。 */
export interface DataJobPage {
  jobs: DataJob[]
  total: number
}

/** 数据保留策略；null 清除用户期限，单件 Artifact 的到期时间仍生效。 */
export interface DataRetention {
  conversationsDays: number | null
  screenshotDays: number | null
  toolLogDays: number | null
  artifactDays: number | null
}

/** 策略及实际周期清理结果。 */
export interface DataRetentionState extends DataRetention {
  defaultArtifactDays: number | null
  lastSweptAt: string | null
  lastError: string | null
}

/** 用户已登记的本机数据节点；未报告的字节占用明确为 null。 */
export interface LocalDataNode {
  id: string
  name: string
  platform: string
  appVersion: string
  protocolVersion: string | null
  requiredProtocolVersion: string
  status: 'online' | 'offline' | 'revoked'
  lastSeenAt: string | null
  paired: boolean
  localMemoryCount: number
  localMemoryBytes: number | null
  canPurge: boolean
}

/** 分页设备列表与失去节点关联的历史记忆计数。 */
export interface LocalDataNodePage {
  nodes: LocalDataNode[]
  total: number
  unassignedMemoryCount: number
}

/** 当前认证用户的后台权限快照；权限由后端角色矩阵产生。 */
export interface AdminSession {
  userId: string
  role: UserRole
  permissions: string[]
}

/** 平台工具的公开治理元数据。 */
export interface AdminTool {
  name: string
  version: string
  riskLevel: string
  sideEffect: string
  dataRegion: string | null
  enabled: boolean
}

/** MCP 管理摘要不含连接地址、命令或凭据。 */
export interface AdminMcpServer {
  id: string
  name: string
  transport: string
  status: string
  schemaHash: string | null
  lastVerifiedAt: string | null
  tools: string[]
  enabledTools: string[]
}

/** 运营执行快照仅包含元数据与参数哈希。 */
export interface AdminExecutionSnapshot {
  id: string
  toolName: string
  toolVersion: string
  status: string
  errorCode: string | null
  argumentsHash: string
  sideEffect: string
  executionLocation: string
  startedAt: string | null
  finishedAt: string | null
}

/** 健康探针使用数据库、Redis 与实际磁盘，不等价于各 worker 的进程内指标。 */
export interface AdminSystemHealth {
  status: 'ok' | 'degraded'
  db: 'ok' | 'fail'
  redis: 'ok' | 'fail'
  queues: QueueStats
  workers: Record<string, 'ok' | 'missing'>
  disk: { totalBytes: number; usedBytes: number; freeBytes: number } | null
  source: 'database_and_redis'
}

/** 策略发布的真实主体与规则。 */
export interface AdminPolicyInput {
  scope: 'platform' | 'tenant' | 'user' | 'assistant'
  tenantId?: string | null
  userId?: string | null
  assistantId?: string | null
  rules: Record<string, unknown>
}

/** 不可变策略版本。 */
export interface AdminPolicyVersion extends AdminPolicyInput {
  id: number
  version: number
  createdAt: string
  tenantId: string | null
  userId: string | null
  assistantId: string | null
}

/** 运行列表只返回治理诊断入口所需的摘要。 */
export interface AdminRunSummary {
  id: string
  status: string
  model: string
  createdAt: string
  currentStep: number
  errorCode: string | null
}
