# ADR-0001：租户隔离采用应用层强制，PostgreSQL RLS 暂不落地

- **状态**：已接受（2026-10-24，Phase 8）
- **背景**：phase-8 §2.2 要求「所有 Agent 核心表增加 tenant_id、repository/service 查询注入
  TenantContext、公开 Beta 前评估 Row Level Security、应用层隔离测试不可省略」
- **决策**：本轮落地应用层隔离（tenant_id 全表 + TenantContext 依赖 + 跨租户隔离测试 +
  对象存储/Redis/trace 命名空间），**不启用 RLS**，仅记录本评估结论

## 为什么不现在启用 RLS

1. **连接池与事务边界冲突**：RLS 要求每事务 `SET LOCAL app.tenant_id`（或 per-role 连接）。
   本仓 SQLAlchemy `get_db` 是池化 session 依赖，`SET LOCAL` 必须与业务事务同生命周期，
   改造涉及所有 session 工厂（API、worker、脚本）三处出口，回归面 = 全部后端集成测试。
2. **双重维护成本**：策略谓词（PGSQL）与 ORM 过滤（Python）要长期保持语义一致，
   任何一方漂移都会制造「测试过、线上锁」或反过来的假象；当前团队规模下收益不抵风险。
3. **迁移风险**：存量表启用 RLS 需要 `FORCE ROW LEVEL SECURITY` + 表 owner 权限调整，
   Alembic 在开发/CI/生产三套库上的 owner 不一致，容易造成锁遗漏。

## 应用层隔离的保障（已落地面）

| 层       | 保障                                                                                    |
| -------- | --------------------------------------------------------------------------------------- |
| 模型     | 核心表 `tenant_id NOT NULL` + 索引；子表经父表 FK 派生边界                              |
| 查询     | service 显式收 `TenantCtx`；用户可见接口按 user/tenant 双重过滤                         |
| 测试     | 跨租户访问矩阵（直查 + 经父表两条路）常驻集成测试                                       |
| 命名空间 | 对象存储 `tenant/{namespace}/` 前缀、Redis `gov:{namespace}:`、trace `tenant.namespace` |

## 重新评估的触发条件

- 出现第二类写入主体（服务账号、后台批处理直接写库）绕过 TenantContext 的路径
- 启用真实多租户（Phase 9 空间/组织）且租户数超过个位数量级
- 出现合规要求「数据库层不可见他租户数据」（如 SOC2 审计项）

届时方案：`SET LOCAL app.tenant_id` + 每租户谓词 + 池化会话改造 + 双层一致性测试。
