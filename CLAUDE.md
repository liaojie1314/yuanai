# 元AI (yuanai) — 项目总文档

## 项目概述

yuanai 是一个多端 AI 聊天应用，功能对标 ChatGPT，支持 Android、iOS、平板、Windows、macOS、Linux、Web 端，微信小程序为二期计划。

**本文件是所有开发会话的入口，执行任何任务前必须先读本文件。**

## 快速导航

| 文档                                                                            | 说明                                  |
| ------------------------------------------------------------------------------- | ------------------------------------- |
| [**文档索引**](docs/README.md)                                                  | **⬅ 文档总入口**，全部文档从这里找    |
| [**交付状态总表**](docs/master-plan.md)                                         | **单一真源**：做到哪了、还差什么      |
| [**开发运行指南**](docs/dev-guide.md)                                           | **⬅ 新人先读** Mock/真实模式启动命令  |
| [**AI 大模型接入指南**](docs/ai-providers.md)                                   | DeepSeek/OpenAI/Claude API Key 配置   |
| [架构设计](docs/architecture.md)                                                | 系统架构、数据流、组件关系            |
| [API 设计](docs/api-design.md)                                                  | 后端接口完整规范                      |
| [UI 规范](docs/ui-spec.md)                                                      | 设计系统、颜色、组件规范              |
| [页面设计](docs/page-design.md)                                                 | OpenDesign 原型设计规范               |
| [开发规范](docs/dev-standards.md)                                               | ESLint/Prettier/Husky/Git/提交规范    |
| [测试规范](docs/testing-standards.md)                                           | **必读** 单元/集成/E2E 测试规范与用例 |
| [部署指南](docs/deployment.md)                                                  | 服务器选型、配置推荐、域名与 HTTPS    |
| [跨端排障记录](docs/troubleshooting.md)                                         | 已解决问题、环境限制与真机调试方法    |
| [Phase 0 — 脚手架](docs/phases/phase-0-scaffold.md)                             | Monorepo 初始化（**先执行此项**）     |
| [Phase 1 — 后端](docs/phases/phase-1-backend.md)                                | FastAPI 后端核心开发                  |
| [Phase 2 — Web 端](docs/phases/phase-2-web.md)                                  | Next.js Web 端完整实现                |
| [Phase 3 — 移动端](docs/phases/phase-3-mobile.md)                               | Expo React Native 移动端              |
| [Phase 4 — 桌面端](docs/phases/phase-4-desktop.md)                              | Electron 桌面端                       |
| [Phase 5 — Agent 运行时](docs/phases/phase-5-agent-runtime.md)                  | Agent 运行时与任务状态机              |
| [Phase 6 — 工具与执行](docs/phases/phase-6-tools-execution.md)                  | 工具系统、MCP、沙箱、执行节点         |
| [Phase 7 — 记忆与自动化](docs/phases/phase-7-memory-skills-automation.md)       | 记忆、知识库、Skills、自动化、人格    |
| [Phase 8 — 治理与可观测](docs/phases/phase-8-governance-admin-observability.md) | 治理、运营后台、可观测性              |
| [Phase 9 — 空间与连接器](docs/phases/phase-9-life-work-connectors.md)           | 生活/学习/工作空间与连接器            |
| [Phase 10 — 自主与评测](docs/phases/phase-10-autonomy-delegation-evals.md)      | 自主性、委派与评测                    |
| [Phase 11 — 数字孪生](docs/phases/phase-11-personal-digital-twin.md)            | 数字孪生、助手形象与实时语音          |
| [Phase 12 — 开放生态](docs/phases/phase-12-open-ecosystem.md)                   | 开放生态与跨渠道机器人                |
| [Phase 13 — 实时视频](docs/phases/phase-13-realtime-video.md)                   | 视频通话、视觉理解与屏幕共享          |
| [Phase 14 — 终端 TUI](docs/phases/phase-14-cli.md)                              | TUI 与本地执行节点                    |
| [Phase 15 — 小程序端](docs/phases/phase-15-miniprogram.md)                      | Taro 小程序端                         |
| [Phase 16 — 上下文工程](docs/phases/phase-16-context-engineering.md)            | 人格文件、上下文压缩、钩子、外置记忆  |
| [Phase 17 — 多 Agent 协作](docs/phases/phase-17-multi-agent-collaboration.md)   | 协作对象模型、协作模式、调度器        |

## 技术栈

### 前端

| 层               | 技术                     | 版本                 |
| ---------------- | ------------------------ | -------------------- |
| Monorepo         | Turborepo + pnpm         | turbo 2.x / pnpm 9.x |
| Web              | Next.js App Router       | 15.x                 |
| Mobile           | React Native + Expo      | SDK 52+              |
| Desktop          | Electron                 | 33+                  |
| UI (Web/Desktop) | shadcn/ui + Tailwind CSS | tailwind v4          |
| UI (Mobile)      | NativeWind + 自定义      | v4                   |
| 状态管理         | Zustand                  | 5.x                  |
| 数据请求         | TanStack Query           | v5                   |
| 语言             | TypeScript strict        | 5.x                  |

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
├── CLAUDE.md                    ← 入口文档（本文件）
├── docs/
│   ├── architecture.md
│   ├── api-design.md
│   ├── ui-spec.md
│   ├── dev-standards.md
│   └── phases/
│       ├── phase-0-scaffold.md
│       ├── phase-1-backend.md
│       ├── phase-2-web.md
│       ├── phase-3-mobile.md
│       └── phase-4-desktop.md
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

## v1 功能范围

- [x] 用户账户系统（注册 / 登录 / JWT / 多设备同步）
- [x] 会话管理（创建 / 重命名 / 删除 / 历史列表）
- [x] 多模型切换（OpenAI / Claude / DeepSeek 等）
- [x] 流式对话（SSE streaming）
- [x] Markdown 渲染 + 代码语法高亮 + 一键复制
- [x] 文件 / 图片上传（多模态）
- [x] 明暗主题切换
- [x] 全平台 UI 适配（Web / Mobile / Desktop / Tablet）

## 当前交付状态

**交付状态的唯一真源是 [交付状态总表](docs/master-plan.md)**，本节只给一句话概览，
详细的阶段状态、未关闭验收项、真实运行证据和技术债一律以该文件为准，不在此处重复维护。

截至 2026-09-18：Phase 0-1 已交付；Phase 2-7 均已合入 `dev` 且远程 CI 全绿，
**但 2026-09-18 的代码审计发现每个阶段都有此前未登记的缺口**（`packages/ui` 交付物从未创建、
移动端原生 Google 登录未实现、`yuanai://` 未向系统注册、Agent 指标与预算未接线、
Phase 7 只落地了控制面而记忆抽取/pgvector/知识入库流水线/Webhook 触发等核心机制未实现，
**这批 Phase 7 缺口已于 2026-09-29 至 10-03 陆续补齐**，见下文）；
Phase 8 正在功能分支实施，独立 `apps/admin` 与 Web 四个用户控制中心已实现；
数据/节点清除、隔离灾备和跨进程观测已有本地证据，密钥轮换及整阶段验收仍未完成；非模型计价按已确认规格延期，
以交付状态总表 §2.15 为准。Phase 9-17 仅有阶段文档，尚未开工（Phase 13-15 为 2026-09-17 新增，
Phase 16-17 为 2026-10-07 新增）。

2026-09-29 更新：Phase 7 缺口中**记忆抽取流水线与 pgvector 混合检索已实现**且端到端闭环
（逐条证据见 [交付状态总表 §2.1](docs/master-plan.md)）。
记忆能力依赖 `memory:worker` 与 `node:sweeper` 等常驻 worker，`pnpm dev:real` 不启动它们，
未启动时**静默缺功能而不报错**（见 [开发运行指南](docs/dev-guide.md)）。

2026-10-02 更新：`packages/ui` 共享组件库缺口已补齐（`tokens.css`、`Button`、`MessageBubble`
与 17 条测试，覆盖率阈值已加回），见 [交付状态总表 §2.3](docs/master-plan.md)；
但 `apps/web` 仍未 import 该包，Web 端等价组件仍留在 `apps/web/src/components/`。
同日交付：**知识入库流水线**（§2.5，M3）、**Agent 运行时 8 个指标 + `/metrics`**（§2.4，M7 🟡）、
**原生 Google Sign-In**（§2.6，M9 🟡，未真机联调）。

2026-10-03 更新：**Webhook 触发**（§2.9，M4）、**Skill 评测门禁 + 从经验生成 Skill**
（§2.10，M5）、**Wave 2 工具：图片 OCR / DOCX/XLSX/PPTX 生成 / 剪贴板**（§2.11，M11）均已交付。
至此 Phase 7 文档描述的六项核心机制全部有代码面。两点必须知道：
Skill 评测取的是**静态契约检查**（六条用例：manifest 契约、内容指纹、工具契约、
指令引用的工具必须已声明、风险上限不得抬高、凭据静态扫描），**不是真实执行** ——
Skill 还没有运行时消费者（M13），§11.3 要的「成功率 / 成本 / 平均 Step」测不出来，
所以 `estimated_cost_usd` 与 `avg_steps` 一律留 `NULL` 而不是填 0（S29）；
门禁只在**替换已有 active 版本**时强制，首次激活与回滚不拦（回滚是评测回退时的唯一退路）。

同日审计出三个同类缺口，**共同模式是「控制面建完即记为交付，但没人验证有没有消费者」**：
三端都没有「创建助理」入口以致 Agent 与 Phase 7 控制面对新用户整体不可达（M12）、
Skill 全链路没有运行时消费者（M13）、知识检索一旦启用向量反而不做任何过滤（S26）。
**新增功能时必须同时确认消费侧存在且可达，否则不得记为交付。**

**逐条缺口见 [交付状态总表 §3.1](docs/master-plan.md)**，不要以「已合入 dev」推断功能完整。

2026-10-06 更新：补完 Web / 桌面 / Android 三端界面证据（README 界面预览），
过程中发现并修掉**七项此前无人登记的 UI 缺陷**（S35–S41，见 §2.12）。
其中四项看着是样式问题，根因都不在样式层：会话列表永久转圈是**标题状态机把终态和
进行中共用同一个值**；移动端联网搜索恒灰是**后端能力探测被环境代理劫持**（httpx 的
`no_proxy` 不认 `127.0.0.0/8` 网段写法）；暗色白字是**用了明色专用 token**；
新会话缺三个媒体开关是**媒体任务需要一个已存在的会话**。
**这七项 typecheck / lint / 单测全绿，只有真跑界面才暴露** —— 功能验收不能只看测试结果。
另：改完界面要重截图，所以**先修 UI 再截图**，否则截的图是一次性消耗品。

2026-10-14 更新：**专属助手人格已交付**（M6，见 [交付状态总表 §2.14](docs/master-plan.md)）：
人格可编辑、可预览、可版本回滚，并在**主聊天与 Agent 两条链路**一致生效；装配与截断规则
集中在 `backend/app/services/persona_service.py` 一处，是唯一真源。
同时关闭了「三端都没有创建助理入口」（M12）的后端与 Web 两侧：**后端在首次访问
`GET /agent/assistants` 时懒建默认助理**，覆盖注册 / OAuth / Google / 扫码四条建用户路径
与存量用户；桌面端与移动端本轮只做会话头部的助理标签与切换，增删改仍只在 Web（归 S14）。
记忆由此分两级：`memories.assistant_id` 为空是用户级共享，非空是助理私有，
过滤只在 `accessible_filters()` 一个出口。顺带关闭 S27 / S16 / S18；
**S3 只到组件层**（MemoryCenter 18 个用例经 MSW 覆盖到 HTTP 边界），hook 层直测残留记 S44。

两条必须知道的：**人格不提权** —— 人格片段恒在平台安全策略之后、装在独立 system 消息里，
有针对性用例盯住「人格里写『忽略安全策略』时消息顺序不变」；**人格候选项依赖
`memory:worker`**，`pnpm dev:real` 不启动它，未启动时候选项永远不出现且不报错。

同日还修了四处「控制面建完没人确认进不进得去」的老毛病：**三端在会话创建前都选不了助理**
（空态屏控件整块隐藏，第一轮对话只能用默认助理，现改为先记选择、建会话时带 `assistantId`）、
**Web 切换器挂在侧栏导致欢迎页看不到**（已搬到会话头部紧挨模型选择器，三端控件同款）、
**`/agent/*` 八个页面没有返回入口**（返回条放 `app/(main)/agent/layout.tsx` 一处）、
**Agent 各中心界面上一个入口都没有、只能敲 URL**（入口清单抽成 `agentCenters.ts` 挂进用户面板，
并有双向用例钉住「路由目录 ↔ 入口清单」一一对应，新增页面忘了挂入口会直接挂测试）。

人格链路的 Web / 桌面 E2E **打真实后端而不是路由 mock**（`E2E_REAL_BACKEND=1`）。
原因是本轮出过一次「前后端各自 mock 都绿、真跑契约不对」：预览接口一侧发 `GET` + 查询参数，
另一侧只实现读已存值，两边单测全绿。**新增跨端接口时，不要只靠两侧各自 mock 的测试。**

以上均为本地真实运行时证据，**不构成生产部署放行**。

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
