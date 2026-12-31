# 元AI (yuanai) — 项目总文档

## 项目概述

yuanai 是一个多端 AI 聊天应用，功能对标 ChatGPT，支持 Android、iOS、平板、Windows、macOS、Linux、Web 端，微信小程序为二期计划。

产品视角入口见 [README.md](README.md)，AI 代理操作规范见 [AGENTS.md](AGENTS.md)。
**本文件是所有开发会话的总入口，执行任何任务前必须先读本文件。**

## 快速导航

| 入口 / 文档                                                    | 说明                                                 |
| -------------------------------------------------------------- | ---------------------------------------------------- |
| [**文档索引**](docs/README.md)                                 | **⬅ 文档总入口**，全部文档从这里找                   |
| [**交付状态总表**](docs/master-plan.md)                        | **单一真源**：阶段状态、未做清单、验收缺口与运行证据 |
| [**迭代路线图**](docs/ROADMAP.md)                              | 跨阶段依赖与推荐阅读路线                             |
| [**开发运行指南**](docs/dev-guide.md)                          | **⬅ 新人先读** Mock/全栈启动、常驻 worker 与本地服务 |
| [**AI 大模型接入指南**](docs/ai-providers.md)                  | DeepSeek/Agnes/OpenAI/Claude 等 Key 与 Provider 配置 |
| [架构设计](docs/architecture.md)                               | 系统架构、数据流与组件关系                           |
| [API 设计](docs/api-design.md)                                 | 后端接口完整规范                                     |
| [UI 规范](docs/ui-spec.md)                                     | 设计系统、颜色与组件规范                             |
| [页面设计](docs/page-design.md)                                | OpenDesign 原型设计规范                              |
| [开发规范](docs/dev-standards.md)                              | ESLint/Prettier/Husky/Git/提交规范                   |
| [测试规范](docs/testing-standards.md)                          | **必读** 单元/集成/E2E 测试规范与用例                |
| [安全威胁模型](docs/security/threat-model.md)                  | 资产、信任边界、STRIDE 威胁与残余风险                |
| [SecretStore 主密钥轮换](docs/security/secret-key-rotation.md) | 双密钥过渡、原子重加密流程与安全约束                 |
| [SLO 与告警](docs/slo.md)                                      | 服务目标、测量方法与告警映射                         |
| [灾备演练记录](docs/dr-drills.md)                              | 本地隔离恢复演练与 RPO/RTO 边界                      |
| [运维手册](docs/runbooks/)                                     | 告警处置、DLQ 对账、熔断与 kill switch               |
| [部署指南](docs/deployment.md)                                 | 服务器选型、配置推荐、域名与 HTTPS                   |
| [发版与 CI/CD](docs/release.md)                                | release-it、Secrets 与 Actions                       |
| [跨端排障记录](docs/troubleshooting.md)                        | 已解决问题、环境限制与真机调试方法                   |
| [桌面端说明](apps/desktop/README.md)                           | Electron 启动、测试与打包                            |

### 阶段设计文档

阶段状态统一看 [交付状态总表](docs/master-plan.md)；以下文档描述各阶段“应该做成什么”与验收要求，
文中旧状态注记不作为当前口径。

| 阶段     | 文档                                                                  | 主题                                 |
| -------- | --------------------------------------------------------------------- | ------------------------------------ |
| Phase 0  | [脚手架](docs/phases/phase-0-scaffold.md)                             | Monorepo 初始化                      |
| Phase 1  | [后端](docs/phases/phase-1-backend.md)                                | FastAPI 后端核心                     |
| Phase 2  | [Web 端](docs/phases/phase-2-web.md)                                  | Next.js Web 端                       |
| Phase 3  | [移动端](docs/phases/phase-3-mobile.md)                               | Expo React Native 移动端             |
| Phase 4  | [桌面端](docs/phases/phase-4-desktop.md)                              | Electron 桌面端                      |
| Phase 5  | [Agent 运行时](docs/phases/phase-5-agent-runtime.md)                  | Agent 运行时与任务状态机             |
| Phase 6  | [工具与执行](docs/phases/phase-6-tools-execution.md)                  | 工具系统、MCP、沙箱与执行节点        |
| Phase 7  | [记忆与自动化](docs/phases/phase-7-memory-skills-automation.md)       | 记忆、知识库、Skills、自动化、人格   |
| Phase 8  | [治理与可观测](docs/phases/phase-8-governance-admin-observability.md) | 治理、运营后台与可观测性             |
| Phase 9  | [空间与连接器](docs/phases/phase-9-life-work-connectors.md)           | 生活/学习/工作空间与连接器           |
| Phase 10 | [自主与评测](docs/phases/phase-10-autonomy-delegation-evals.md)       | 自主性、委派与评测                   |
| Phase 11 | [数字孪生](docs/phases/phase-11-personal-digital-twin.md)             | 数字孪生、助手形象与实时语音         |
| Phase 12 | [开放生态](docs/phases/phase-12-open-ecosystem.md)                    | 开放生态与跨渠道机器人               |
| Phase 13 | [实时视频](docs/phases/phase-13-realtime-video.md)                    | 视频通话、视觉理解与屏幕共享         |
| Phase 14 | [终端 TUI](docs/phases/phase-14-cli.md)                               | TUI 与本地执行节点                   |
| Phase 15 | [小程序端](docs/phases/phase-15-miniprogram.md)                       | Taro 小程序端                        |
| Phase 16 | [上下文工程](docs/phases/phase-16-context-engineering.md)             | 人格文件、上下文压缩、钩子、外置记忆 |
| Phase 17 | [多 Agent 协作](docs/phases/phase-17-multi-agent-collaboration.md)    | 协作对象模型、协作模式、调度器       |

> Phase 5 另有 [Agent Runtime Handoff](docs/phases/phase-5-agent-runtime-handoff.md) 与
> [Implementation Checklist](docs/phases/phase-5-agent-runtime-implementation-todo.md) 两份配套材料。

## 技术栈

### 前端

| 层               | 技术                     | 版本                     |
| ---------------- | ------------------------ | ------------------------ |
| Monorepo         | Turborepo + pnpm         | turbo 2.10.x / pnpm 10.x |
| Web              | Next.js App Router       | 15.x                     |
| Mobile           | React Native + Expo      | SDK 52+                  |
| Desktop          | Electron                 | 33+                      |
| UI (Web/Desktop) | shadcn/ui + Tailwind CSS | tailwind v4              |
| UI (Mobile)      | NativeWind + 自定义      | v4                       |
| 状态管理         | Zustand                  | 5.x                      |
| 数据请求         | TanStack Query           | v5                       |
| 语言             | TypeScript strict        | 5.x                      |

### 后端

| 层       | 技术                       | 版本   |
| -------- | -------------------------- | ------ |
| 框架     | FastAPI                    | 0.115+ |
| 语言     | Python                     | 3.12+  |
| ORM      | SQLAlchemy async           | 2.0+   |
| 数据库   | PostgreSQL                 | 16     |
| 缓存     | Redis                      | 7      |
| 迁移     | Alembic                    | latest |
| 认证     | JWT (python-jose) + bcrypt | —      |
| 文件存储 | S3 兼容 (boto3)            | —      |
| AI 接入  | openai Python SDK          | 1.x    |
| 规范     | Ruff + mypy                | —      |

## 目录结构

```
yuanai/
├── README.md                    ← 产品入口
├── CLAUDE.md                    ← 开发入口（本文件）
├── AGENTS.md                    ← AI 代理协作指南
├── docs/
│   ├── README.md                ← 文档索引
│   ├── ROADMAP.md               ← 跨阶段依赖与阅读路线
│   ├── master-plan.md           ← 交付状态唯一真源
│   ├── architecture.md / api-design.md / ui-spec.md
│   ├── dev-guide.md / dev-standards.md / testing-standards.md
│   ├── security/                ← 威胁模型
│   ├── runbooks/                ← 告警与处置手册
│   ├── adr/                     ← 架构决策记录
│   ├── guides/                  ← OAuth、移动端与通知专项
│   ├── phases/                  ← Phase 0–17 阶段设计
│   ├── progress/                ← 阶段过程记录
│   └── superpowers/             ← plans/ 与 specs/
├── apps/
│   ├── web/                     ← Next.js 15
│   ├── admin/                   ← 独立运营后台（Next.js 15）
│   ├── mobile/                  ← Expo (React Native)
│   └── desktop/                 ← Electron
├── packages/
│   ├── ui/                      ← @yuanai/ui 共享组件库
│   ├── core/                    ← @yuanai/core API Client / Hooks / Store
│   └── types/                   ← @yuanai/types 前后端共享 TS 类型
└── backend/                     ← FastAPI Python 后端
    ├── app/
    │   ├── api/
    │   ├── models/
    │   ├── services/
    │   └── core/
    ├── alembic/
    ├── tests/
    └── pyproject.toml
```

## 核心原则

1. **类型安全**: 前端 TS strict mode，后端 Pydantic v2 + mypy，禁止 `any` / `object`
2. **单一数据源**: 后端是唯一真相源，前端通过 TanStack Query 管理缓存
3. **流式优先**: AI 响应统一使用 SSE (Server-Sent Events)，前端统一封装 streaming hook
4. **平台隔离**: 共享业务逻辑放 `packages/core`，平台专用 UI 各自在 `apps/` 实现，`packages/` 禁止引入平台 API
5. **主题系统**: CSS 变量驱动双主题，颜色 token 定义在 `packages/ui`

## 核心能力概览

以下与 README 的能力概述保持同一口径；各能力是否完成阶段验收，一律看 [交付状态总表](docs/master-plan.md)。

- **多端对话与账号**：Web / Android / iOS / Windows / macOS / Linux（Android 已实测，iOS 未实测；
  Windows/macOS 安装包、签名、自动更新与 `yuanai://` 系统注册尚未验收）；
  账户与三方登录、会话管理、SSE 流式回复、Markdown/代码高亮、文件/图片上传、语音输入、多模型切换、
  联网搜索、明暗主题与多端 UI 适配。
- **模型与媒体**：DeepSeek / Agnes / OpenAI / Anthropic 等模型；图片、视频与音乐生成独立配置；
  音乐使用本机 MusicGen（纯音乐）或 ACE-Step（歌词歌曲），不计入 Phase 6 Wave。
- **Agent、工具与执行**：多步 Agent Run 与状态机、审批暂停/恢复、预算闸、工具注册表、MCP、云端沙箱、
  桌面执行节点；Wave 2 图片 OCR、DOCX/XLSX/PPTX 与剪贴板工具。
- **记忆、知识与自动化**：记忆抽取与敏感度分级/去重/冲突处理、pgvector + FTS + RRF 混合检索、
  知识入库流水线、Webhook、定时自动化、Skill 生成与静态契约评测、专属助手人格及版本回滚。
- **治理与运营**：独立 `apps/admin`、Web 用户控制中心（权限、用量与预算、数据、设备）、哈希链审计、
  模型策略/预算/熔断、指标采集、SLO 与隔离灾备演练。

## 当前交付状态

**交付状态的唯一真源是 [交付状态总表](docs/master-plan.md)**，最新更新时间以其文首为准。
阶段进度看 [§1 阶段状态总表](docs/master-plan.md#1-阶段状态总表)，未做清单看
[§0 未做清单总览](docs/master-plan.md#0-未做清单总览单一真源)，前序缺口看
[§3.1](docs/master-plan.md#31-2026-09-18-代码审计此前未登记的缺口)，真实运行证据看
[§4](docs/master-plan.md#4-已有的真实运行证据不等于生产放行)。本节只保留结构摘要，不再按日期堆叠历史更新。

- **Phase 0–1**：脚手架与后端核心已交付。
- **Phase 2–7**：已合入 `dev`，但各阶段仍有未关闭验收项；逐项状态与未做清单以 master-plan 为准。
- **Phase 8**：本地验收完成（10 条验收标准、六类安全演练、Admin/Web 真实 E2E 与本地观测探针通过）；
  独立后台、用户控制中心、模型策略/预算、数据权利、灾备与可观测均已收口。
  生产部署、Windows/macOS 签名与发布放行按本轮不做保留；详情见
  [master-plan §2.15](docs/master-plan.md#215-治理与运营后台2026-12-31本地验收完成)。
- **Phase 9–17**：仅有阶段设计文档，尚未开工；跨阶段依赖与阅读顺序见 [迭代路线图](docs/ROADMAP.md)。

开发时特别留意：`pnpm dev:real` 不启动 `agent:worker`、`memory:worker`、`node:sweeper`、
`agent:recovery-worker` 等常驻 worker，未启动时相关能力会静默缺失；启动方式与影响见
[开发运行指南](docs/dev-guide.md)。能力边界（Skill 评测、人格、跨端实测范围、E2E 口径等）见
[README「当前状态与边界」](README.md#当前状态与边界)。

## 开发铁律

- 执行任何 Phase 前，**完整阅读**对应 phase 文档 + `dev-standards.md` + `testing-standards.md`
- `docs/phases/*.md` 的阶段设计由规划会话维护，实现会话**不得擅自改写阶段设计**；
  但**交付状态必须当次回写** [`docs/master-plan.md`](docs/master-plan.md) —— 别的会话不知道本
  会话发现了什么，漏登记等于永久丢失
- **功能上线后必须扫全仓文档**，不止 `docs/`：`README.md`、`CLAUDE.md`、`AGENTS.md` 里的能力
  清单与「未做」表述都要同步，否则读 README 的人会得出「这个功能不存在」的结论（已发生过：
  Phase 7 早已实现，三份文档仍写着「尚未开始」）
- 本机环境问题（PATH、依赖缺失、临时服务不可用）记 `.codex/environment-issues.md`，**不写进 `docs/`**
- **测试通过是进入下一功能的唯一许可证**：写完功能必须先跑测试，全部通过才能继续
- **后端接口必须通过集成测试才能进行前后端联调**
- 提交前必须通过 `pnpm lint && pnpm typecheck && pnpm test:unit`。
  Husky `pre-push` 会强制 `typecheck` → `lint` → `format:check` → `test:unit`，
  并在检测到 `uv` 与 `backend/.venv` 时追加后端 Ruff/mypy/单元测试；
  后端集成测试与覆盖率仍只在 CI 执行
- Commit message 必须符合 Conventional Commits 格式（commitlint 强制校验）
- API 接口新增/变更必须同步更新 `packages/types` 中的类型定义
- 禁止在 `packages/` 中引入任何平台专用 API（`react-native`, `electron`, `next/navigation` 等）
- 所有 AI 调用必须经过 `backend/app/services/ai_service.py`，禁止前端直接调用 AI API
- 禁止 `--no-verify` 跳过 Husky hook（紧急情况需在 PR 中说明原因）
