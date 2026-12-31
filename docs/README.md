# 元AI 文档索引

本目录是项目文档的唯一入口；`docs-internal/` 已撤销，`.codex/` 仅保留不入 Git 的本机执行与环境记录。
项目入口：[README](../README.md)（产品与快速开始）· [CLAUDE.md](../CLAUDE.md)（开发导航）·
[AGENTS.md](../AGENTS.md)（AI 代理操作规范）。

> **交付状态的唯一真源是 [master-plan.md](master-plan.md)。**
> 阶段进度看 [§1 阶段状态总表](master-plan.md#1-阶段状态总表)，未做清单看
> [§0 未做清单总览](master-plan.md#0-未做清单总览单一真源)。
> 「某功能做完没有」「下一步做什么」一律以它为准，不以 README、CLAUDE.md 或会话记忆为准。

## 新人路线

按顺序阅读即可跑起来并遵守项目门禁；理解全貌后，再按任务查后续分类。

| 顺序 | 文档                                 | 说明                                                 |
| ---- | ------------------------------------ | ---------------------------------------------------- |
| 1    | [开发运行指南](dev-guide.md)         | Mock / 全栈模式启动、常驻 worker 与本地服务          |
| 2    | [AI 大模型接入指南](ai-providers.md) | DeepSeek / Agnes / OpenAI / Claude 等 Key 与搜索配置 |
| 3    | [开发规范](dev-standards.md)         | TypeScript / Python / ESLint / Prettier / Git        |
| 4    | [测试规范](testing-standards.md)     | 单元 / 集成 / E2E 规范与覆盖率门禁                   |

## 核心参考

| 文档                                                         | 说明                                                 |
| ------------------------------------------------------------ | ---------------------------------------------------- |
| [交付状态总表](master-plan.md)                               | **单一真源**：阶段状态、未做清单、验收缺口与运行证据 |
| [迭代路线图](ROADMAP.md)                                     | 跨阶段依赖与推荐阅读路线，不复制状态表               |
| [架构设计](architecture.md)                                  | 系统架构、数据流与组件关系                           |
| [API 设计](api-design.md)                                    | 后端接口完整规范                                     |
| [UI 规范](ui-spec.md)                                        | 设计系统、颜色与组件规范                             |
| [页面设计](page-design.md)                                   | OpenDesign 原型设计规范                              |
| [媒体生成与音乐配置](media-generation.md)                    | 图片、视频、音乐任务与本机模型                       |
| [架构决策记录（adr/）](adr/)                                 | 架构决策与取舍                                       |
| [ADR-0001：租户隔离](adr/0001-tenant-isolation-app-layer.md) | 应用层租户隔离与 PostgreSQL RLS 的取舍               |

## 运维与安全

| 文档                                                      | 说明                                    |
| --------------------------------------------------------- | --------------------------------------- |
| [安全威胁模型](security/threat-model.md)                  | 资产、信任边界、STRIDE 威胁与残余风险   |
| [Phase 8 安全评审](security/phase-8-security-review.md)   | 本地验收安全评审结论与 Phase 9 前提核对 |
| [SecretStore 主密钥轮换](security/secret-key-rotation.md) | 双密钥过渡、原子重加密流程与安全约束    |
| [SLO 与告警](slo.md)                                      | 服务目标、测量方法与告警映射            |
| [灾备演练记录](dr-drills.md)                              | 本地隔离恢复演练与 RPO/RTO 边界         |
| [运维手册](runbooks/)                                     | 告警处置、DLQ 对账、熔断与 kill switch  |
| [部署指南](deployment.md)                                 | 服务器选型、配置推荐、域名与 HTTPS      |
| [发版与 CI/CD](release.md)                                | release-it、Secrets 与 Actions          |
| [跨端排障记录](troubleshooting.md)                        | 已解决问题与真机调试方法                |

### 运维手册

| 手册                                                          | 场景                                     |
| ------------------------------------------------------------- | ---------------------------------------- |
| [审批滞留](runbooks/alert-approval-stall.md)                  | `agent_approval_wait_seconds` P95 > 600s |
| [Run 失败率 / 时长 / 恢复风暴](runbooks/alert-run-failure.md) | Run 失败率 > 20%、P95 > 300s、恢复风暴   |
| [DLQ 与人工对账](runbooks/dlq-reconciliation.md)              | 重投超限、副作用状态未知与人工对账       |
| [kill switch 紧急停止](runbooks/kill-switch.md)               | 工具 / 模型 / 执行节点 / 全局 Agent 暂停 |
| [Provider 熔断与恢复](runbooks/provider-circuit.md)           | Provider 故障切流、灰度与恢复            |

## 开发者专项

| 文档                                                       | 说明                                  |
| ---------------------------------------------------------- | ------------------------------------- |
| [OAuth 配置](guides/oauth-setup.md)                        | 三方登录 Client 配置步骤              |
| [Android 原生 Google 登录](guides/google-android-oauth.md) | Android OAuth 客户端申请与 `aud` 配置 |
| [移动端排障](guides/mobile-troubleshooting.md)             | Expo / Android 真机问题               |
| [通知测试](guides/notifications-testing.md)                | 推送与本地通知验证方法                |

## 阶段文档

阶段状态统一看 [master-plan.md](master-plan.md)；阶段文档中的旧状态注记不作为当前口径。

| 阶段                                                        | 主题                                 |
| ----------------------------------------------------------- | ------------------------------------ |
| [Phase 0](phases/phase-0-scaffold.md)                       | Monorepo 脚手架                      |
| [Phase 1](phases/phase-1-backend.md)                        | FastAPI 后端核心                     |
| [Phase 2](phases/phase-2-web.md)                            | Next.js Web 端                       |
| [Phase 3](phases/phase-3-mobile.md)                         | Expo React Native 移动端             |
| [Phase 4](phases/phase-4-desktop.md)                        | Electron 桌面端                      |
| [Phase 5](phases/phase-5-agent-runtime.md)                  | Agent 运行时与任务状态机             |
| [Phase 6](phases/phase-6-tools-execution.md)                | 工具系统、MCP、沙箱与执行节点        |
| [Phase 7](phases/phase-7-memory-skills-automation.md)       | 记忆、知识库、Skills、自动化、人格   |
| [Phase 8](phases/phase-8-governance-admin-observability.md) | 治理、控制中心、运营后台、可观测性   |
| [Phase 9](phases/phase-9-life-work-connectors.md)           | 生活/学习/工作空间与连接器           |
| [Phase 10](phases/phase-10-autonomy-delegation-evals.md)    | 自主性、委派与评测                   |
| [Phase 11](phases/phase-11-personal-digital-twin.md)        | 数字孪生、助手形象与实时语音         |
| [Phase 12](phases/phase-12-open-ecosystem.md)               | 开放生态与跨渠道机器人               |
| [Phase 13](phases/phase-13-realtime-video.md)               | 视频通话、视觉理解与屏幕共享         |
| [Phase 14](phases/phase-14-cli.md)                          | 终端 TUI 与本地执行节点              |
| [Phase 15](phases/phase-15-miniprogram.md)                  | Taro 小程序端                        |
| [Phase 16](phases/phase-16-context-engineering.md)          | 人格文件、上下文压缩、钩子、外置记忆 |
| [Phase 17](phases/phase-17-multi-agent-collaboration.md)    | 多 Agent 协作对象模型与调度器        |

> Phase 5 另有 [Agent Runtime Handoff](phases/phase-5-agent-runtime-handoff.md) 与
> [Implementation Checklist](phases/phase-5-agent-runtime-implementation-todo.md) 两份配套材料。

## 过程记录

- [specs/](superpowers/specs/) — 功能设计规格（如记忆抽取、助手人格、Phase 8 治理）。
- [plans/](superpowers/plans/) — 各功能的实施计划，按 `YYYY-MM-DD-<slug>.md` 命名。
  计划是**一次性执行脚本**，写完即用于执行，勾选框不回填；状态一律回写 master-plan。
- [progress/](progress/) — 阶段与功能的交付过程记录（Phase 5/6/7 检查点、任务进度）。

> 与本机环境和执行验收相关的记录（运行时 PATH、依赖缺失、临时服务不可用、验收日志与证据）不入库，
> 保存在仓库根目录被 Git 忽略的 `.codex/`，例如 `runtime-toolchain.md`、`environment-issues.md`
> 以及阶段验收结果文件。
> 历史 plan/progress 文件中出现的 `.codex/plans/`、`.codex/*-progress.md` 路径为当时的真实记录，
> 这些文件现已迁入 `docs/superpowers/plans/` 与 `docs/progress/`，历史表述保持原样不改写。

## 文档维护规则

1. 所有项目文档统一放 `docs/`，禁止新建 `docs-internal/` 之类的平行目录。
2. **功能上线后必须扫全仓所有文档**，不止 `docs/`：`README.md`、`CLAUDE.md`、`AGENTS.md`
   里的能力清单与「未做」表述都要同步，否则读 README 的人会得出「这个功能不存在」的结论。
3. `package.json` scripts、环境变量、`docker-compose` 服务、构建配置的任何变更，
   必须同步 [dev-guide.md](dev-guide.md)。
4. 阶段状态与新发现的待办**当次回写** [master-plan.md](master-plan.md)：
   别的会话不知道本会话发现了什么，漏登记等于永久丢失。
5. 本机环境问题记 `.codex/environment-issues.md`，不写进 `docs/`。
