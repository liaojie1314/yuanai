# 元AI

多端 AI 聊天应用，功能对标 ChatGPT。支持 Web、Android、iOS、Windows、macOS、Linux，
接入 DeepSeek、Agnes、OpenAI 与 Anthropic 等模型，并提供文件理解、语音输入、图片/视频/音乐
生成和可配置联网搜索。

## 界面预览

以下截图由本机真实运行的全栈模式实截（FastAPI 后端 + PostgreSQL），不是设计稿。
聊天截图使用真实模型接口；后台统计使用隔离数据库中的合成运行与费用记录，不代表真实模型账单。
聊天链路为：登录 → 新建会话（选助理）→ 流式对话 → 记忆中心 → 工具控制台 → 技能中心 → 助理与人格，
Web 与桌面端由 Playwright 驱动真实界面操作产生，移动端在 Android 模拟器上实截，
图中数据皆为演示用的合成内容。

### Web 端

| 登录                                             | 新建会话                                                      |
| ------------------------------------------------ | ------------------------------------------------------------- |
| ![登录页](docs/assets/screenshots/web-login.png) | ![新会话欢迎页](docs/assets/screenshots/web-chat-welcome.png) |

| 流式对话                                                     | 记忆中心                                                   |
| ------------------------------------------------------------ | ---------------------------------------------------------- |
| ![对话页](docs/assets/screenshots/web-chat-conversation.png) | ![记忆中心](docs/assets/screenshots/web-memory-center.png) |

| 工具控制台                                                         | 技能中心（含评测门禁）                                    |
| ------------------------------------------------------------------ | --------------------------------------------------------- |
| ![工具控制台](docs/assets/screenshots/web-tool-control-center.png) | ![技能中心](docs/assets/screenshots/web-skill-center.png) |

| 助理与人格（编辑与预览）                                         | 候选建议与版本历史                                                 |
| ---------------------------------------------------------------- | ------------------------------------------------------------------ |
| ![助理与人格](docs/assets/screenshots/web-assistant-persona.png) | ![候选与版本历史](docs/assets/screenshots/web-persona-history.png) |

权限总览可查看自己的授权、执行位置和最近使用，并确认暂停 Agent 或撤销连接、设备。

![用户权限总览](docs/assets/screenshots/web-permissions-center.png)

默认助理设置保存到后端，刷新后保持选择；Agent 模式的显示偏好仅影响当前浏览器。

![默认助理设置](docs/assets/screenshots/web-agent-settings.png)

用量与预算显示模型账本及待结算预留，可编辑个人与自动化上限；示例为合成账本。

![用量与预算](docs/assets/screenshots/web-usage-center.png)

数据中心提供异步导出、删除进度和保留期限；设备中心列出本机记忆，清除结果等待指定节点确认。

| 数据导出与删除                                           | 设备与本机数据                                              |
| -------------------------------------------------------- | ----------------------------------------------------------- |
| ![数据中心](docs/assets/screenshots/web-data-center.png) | ![设备中心](docs/assets/screenshots/web-devices-center.png) |

### 桌面端（Electron）

| 登录                                                   | 对话                                                  |
| ------------------------------------------------------ | ----------------------------------------------------- |
| ![桌面登录](docs/assets/screenshots/desktop-login.png) | ![桌面对话](docs/assets/screenshots/desktop-chat.png) |

| 头部切换助理（与模型选择器并排）                                        |
| ----------------------------------------------------------------------- |
| ![桌面端切换助理](docs/assets/screenshots/desktop-assistant-switch.png) |

### 独立管理后台

管理员登录并完成两步验证后，可查看运行结果、失败热点和费用分布，支持明暗主题与中英文。

![后台运行总览](docs/assets/screenshots/admin-overview.png)

### 移动端（Android 模拟器）

| 登录                                                  | 对话                                                 | 新会话也能选助理                                                       |
| ----------------------------------------------------- | ---------------------------------------------------- | ---------------------------------------------------------------------- |
| ![移动登录](docs/assets/screenshots/mobile-login.png) | ![移动对话](docs/assets/screenshots/mobile-chat.png) | ![移动端切换助理](docs/assets/screenshots/mobile-assistant-switch.png) |

> iOS 端未实测：本机只有 Android 模拟器与 Android 真机，无 macOS/iOS 设备。

## 核心能力

以下为当前代码面提供的产品能力；阶段验收状态、未关闭项与技术债一律以
[交付状态总表](docs/master-plan.md) 为准。

- **多端对话与账号**：Web、Android、iOS、Windows、macOS、Linux；账户与三方登录、会话管理、SSE 流式回复、
  Markdown/代码高亮、文件与图片上传、语音输入、多模型切换、联网搜索、明暗主题与多端 UI 适配。
  Android 已实测，iOS 未实测。
- **模型与媒体**：接入 DeepSeek、Agnes、OpenAI、Anthropic 等模型；图片、视频与音乐生成可独立配置。
  音乐生成使用本机 MusicGen（纯音乐）或 ACE-Step（歌词歌曲），属于独立媒体能力，不计入 Phase 6 Wave。
- **Agent、工具与执行**：多步 Agent Run 与状态机、审批暂停/恢复、预算闸、工具注册表、MCP、云端沙箱与桌面执行节点；
  Wave 2 工具覆盖图片 OCR、DOCX/XLSX/PPTX 生成与剪贴板读取。
- **记忆、知识与自动化**：记忆抽取与敏感度分级/去重/冲突处理、pgvector + FTS + RRF 混合检索、
  知识入库流水线、Webhook 触发、定时自动化、Skill 生成与静态契约评测、专属助手人格及版本回滚。
- **治理与运营**：独立运营后台 `apps/admin`、Web 用户控制中心（权限、用量与预算、数据、设备）、
  哈希链审计、模型策略/预算/熔断、指标采集、SLO 与隔离灾备演练。

## 技术栈

| 层          | 技术                                                     |
| ----------- | -------------------------------------------------------- |
| Web         | Next.js 15 + shadcn/ui + Tailwind v4                     |
| Mobile      | Expo (React Native) + NativeWind                         |
| Desktop     | Electron 33 + electron-vite + React 19                   |
| 状态 / 请求 | Zustand 5 + TanStack Query v5                            |
| 后端        | FastAPI 0.115 + SQLAlchemy 2 (async)                     |
| 数据库      | PostgreSQL 16 + Redis 7                                  |
| AI 接入     | OpenAI 兼容接口（DeepSeek / Agnes / OpenAI / Anthropic） |
| Monorepo    | Turborepo + pnpm                                         |

## 快速开始

### 固定开发运行时

本仓库锁定 **Node.js 22.21.1**、**pnpm 10.22.0** 与 **Turborepo 2.10.7**。首次安装
或切换分支后，先执行：

```bash
corepack enable
corepack prepare pnpm@10.22.0 --activate
pnpm check:runtime
pnpm install --frozen-lockfile
```

`.nvmrc` 和 `.node-version` 供 nvm、asdf 等版本管理器读取；已使用 Volta 的开发者可执行：

```bash
volta install node@22.21.1 pnpm@10.22.0
```

若系统没有 `corepack`，请安装 Volta 后执行上面的 Volta 命令。开发、初始化和打包入口会在
版本不一致时停止并给出修复提示，避免不同 pnpm 主版本改写锁文件。

### 方式一：首次克隆后初始化（推荐）

```bash
pnpm setup
```

自动完成：检查工具版本 → 安装全部依赖 → 复制 `.env` 模板 → 可选初始化数据库。  
兼容 macOS / Linux / Windows。

### 方式二：Mock 模式（无需后端，推荐日常 UI 开发）

```bash
pnpm dev:mock
```

打开 [http://localhost:3000](http://localhost:3000)，使用 `demo@yuanai.dev` / `Demo1234!` 登录。  
所有 API 请求由浏览器端 MSW 拦截，无需启动任何后端服务。

### 方式三：全栈模式（真实 AI 接口）

**前提**：已安装 Docker 和 [uv](https://github.com/astral-sh/uv)，并在 `backend/.env` 中填写了至少一个 AI API Key。

```bash
pnpm dev:real
```

自动完成：生成本地 SearXNG 密钥 → 启动 Docker 基础设施（含 SearXNG）→ 等待 PostgreSQL
→ 数据库迁移 → 启动后端 → 启动前端。
首次运行若 `backend/.env` 不存在，会暂停并提示填写 API Key。  
兼容 macOS / Linux / Windows（使用 Node.js 脚本，无需 bash）。

> 详见 [AI 大模型接入指南](docs/ai-providers.md)

### 方式四：分步手动启动

详见 [开发运行指南](docs/dev-guide.md)。

### 桌面端开发与预览

桌面端复用真实后端 API；先按“全栈模式”启动基础设施和 FastAPI，再通过根脚本启动
Electron：

```bash
pnpm dev:desktop
```

生产构建后的本地预览使用：

```bash
pnpm preview:desktop
```

根据当前操作系统交互式选择可用安装包：

```bash
pnpm package:desktop
```

详细的环境变量、测试和平台打包命令见 [桌面端说明](apps/desktop/README.md) 与
[开发运行指南](docs/dev-guide.md#启动桌面端)。发版、签名和 GitHub Actions 说明见
[发版与 CI/CD](docs/release.md)。Android release 在本机运行 `pnpm package:mobile:android`
构建后，通过 `pnpm release:upload:android -- v<version>` 上传到 GitHub Release，不走 EAS
云端构建。

## 配置 AI 大模型

编辑 `backend/.env`，填写需要使用的模型的 API Key（留空的模型不会出现在前端）：

```bash
DEEPSEEK_API_KEY=sk-xxxxxxxx    # DeepSeek V4
AGNES_API_KEY=sk-xxxxxxxx       # Agnes 2.5 Flash / Image 2.1 Flash / Video V2.0
OPENAI_API_KEY=sk-proj-xxxxxxx  # GPT-4o（可选）
ANTHROPIC_API_KEY=sk-ant-xxxxx  # Claude 3.5 Sonnet（可选）
```

详细说明、各平台注册步骤、新增模型方法见 [AI 大模型接入指南](docs/ai-providers.md)。

### 配置 AI 音乐生成

音乐生成默认使用本机 Hugging Face MusicGen，不需要 API Token：

```dotenv
# backend/.env
MEDIA_MUSIC_PROVIDER=local
MEDIA_MUSIC_LOCAL_MODEL=facebook/musicgen-small
MEDIA_MUSIC_LOCAL_DEVICE=auto
```

本机 GPU 会优先用于纯音乐生成；没有 CUDA 时可以改为 `cpu`，但速度会明显变慢。音乐支持
固定 30 秒的纯音乐和歌词歌曲：纯音乐使用本机 MusicGen，歌词歌曲使用独立的本机 ACE-Step
服务。模型安装、三端使用方式、远程失败降级和 provider 注意事项见
[媒体生成与音乐配置](docs/media-generation.md)。未配置 `HF_TOKEN` 或 `ELEVENLABS_API_KEY`
时，图片、视频和普通聊天仍可使用，默认本机 MusicGen 也不依赖第三方 Key；歌词模式需要
ACE-Step 服务运行。Hugging Face 远程 provider 和 ElevenLabs 仅作为显式配置的实验/备用
方案，其中 ElevenLabs 不保证包含免费 Music API 额度。ACE-Step 建议使用至少 6 GB
可用显存；4 GB 显卡不能稳定完成歌词推理，可按媒体配置文档使用 CPU-only 启动回退。

## 联网搜索

聊天输入框的“联网搜索”可以独立于“思考”开关使用。已检索的来源保存在该次回复的
工具调用记录中，三端都在思考块内展示可展开的来源标题、摘要和安全外链；不会拼接到
回答正文。默认 `auto` 使用无密钥的本地 SearXNG，也可显式配置 Brave 或 Tavily Key。

```bash
# 仅在手动启动 SearXNG 前需要；pnpm dev:real 会自动执行
pnpm setup:search
docker compose up -d searxng
```

获取第三方 Key、选择 provider 和可选代理设置见[联网搜索配置](docs/ai-providers.md#联网搜索)。

## 三方登录（可选）

已落地 **GitHub OAuth** 与 **Google OAuth**（Web 回跳 + 移动端 `yuanai://` deep link）。首次启用需：

1. 在 [GitHub OAuth Apps](https://github.com/settings/developers) / [Google Cloud Console](https://console.cloud.google.com/apis/credentials) 创建应用，Callback URL 分别填 `http://localhost:8000/api/v1/auth/github/callback` 与 `http://localhost:8000/api/v1/auth/google/callback`
2. 把 `GITHUB_CLIENT_ID` / `GITHUB_CLIENT_SECRET`、`GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET` 写入 `backend/.env`
3. `cd backend && uv run alembic upgrade head`

完整步骤见 [OAuth 配置指南](docs/guides/oauth-setup.md)。微信登录当前仅规划，未开放可用入口；
Apple 因 $99/年会员费不列入路线。

## 常用命令

| 命令                                        | 说明                               |
| ------------------------------------------- | ---------------------------------- |
| `pnpm setup`                                | 首次初始化（安装依赖 + 复制 .env） |
| `pnpm check:runtime`                        | 验证锁定的 Node.js 与 pnpm 版本    |
| `pnpm dev:mock`                             | 纯前端 Mock 模式（无需后端）       |
| `pnpm dev:real`                             | 一键全栈启动（真实 AI 接口）       |
| `pnpm dev:admin`                            | 启动独立管理后台（端口 3004）      |
| `pnpm build:admin`                          | 单独构建管理后台                   |
| `pnpm dev:desktop`                          | 启动 Electron 开发窗口             |
| `pnpm dev:mobile`                           | 启动 Expo 真机/模拟器开发服务      |
| `pnpm setup:search`                         | 生成本地 SearXNG 必需的随机密钥    |
| `pnpm build`                                | 构建全部应用                       |
| `pnpm package:mobile:android`               | 本机构建签名 Android release APK   |
| `pnpm release:upload:android -- v<version>` | 上传本地 APK 到 GitHub Release     |
| `pnpm lint`                                 | ESLint 检查                        |
| `pnpm typecheck`                            | TypeScript 类型检查                |
| `pnpm test:unit`                            | 运行单元测试                       |
| `pnpm preview:desktop`                      | 预览生产构建的 Electron 应用       |

## 文档

| 文档                                                           | 说明                                                 |
| -------------------------------------------------------------- | ---------------------------------------------------- |
| [**文档索引**](docs/README.md)                                 | **文档总入口**，全部文档从这里找                     |
| [**交付状态总表**](docs/master-plan.md)                        | **单一真源**：阶段状态、未做清单、验收缺口与运行证据 |
| [**迭代路线图**](docs/ROADMAP.md)                              | 跨阶段依赖与推荐阅读路线                             |
| [开发运行指南](docs/dev-guide.md)                              | Mock / 全栈模式、常驻 worker 与本地服务              |
| [AI 大模型接入指南](docs/ai-providers.md)                      | API Key、Provider 与联网搜索配置                     |
| [媒体生成与音乐配置](docs/media-generation.md)                 | 图片、视频、音乐任务与本机 MusicGen 配置             |
| [架构设计](docs/architecture.md)                               | 系统架构、数据流与组件关系                           |
| [API 设计](docs/api-design.md)                                 | 后端接口完整规范                                     |
| [UI 规范](docs/ui-spec.md)                                     | 设计系统与组件规范                                   |
| [安全威胁模型](docs/security/threat-model.md)                  | 资产、信任边界、STRIDE 威胁与残余风险                |
| [SecretStore 主密钥轮换](docs/security/secret-key-rotation.md) | 双密钥过渡、原子重加密流程与安全约束                 |
| [SLO 与告警](docs/slo.md)                                      | 服务目标、测量方法与告警映射                         |
| [灾备演练记录](docs/dr-drills.md)                              | 本地隔离恢复演练与 RPO/RTO 边界                      |
| [运维手册](docs/runbooks/)                                     | 告警处置、DLQ 对账、熔断与 kill switch               |
| [阶段设计文档](docs/phases/)                                   | Phase 0–17 阶段设计；状态统一看 master-plan          |
| [桌面端说明](apps/desktop/README.md)                           | Electron 启动、测试与打包                            |
| [发版与 CI/CD](docs/release.md)                                | release-it、Secrets 与 Actions                       |
| [跨端排障记录](docs/troubleshooting.md)                        | 已解决问题和真机调试方法                             |
| [部署指南](docs/deployment.md)                                 | 服务器选型、配置推荐、域名与 HTTPS                   |

## 目录结构

```
yuanai/
├── docs/           # 文档索引、状态总表、路线图、阶段/安全/运维文档
├── apps/
│   ├── web/        # Next.js 15 Web 端
│   ├── admin/      # 独立运营管理后台
│   ├── mobile/     # Expo React Native 移动端
│   └── desktop/    # Electron 桌面端
├── packages/
│   ├── ui/         # 共享组件库 (@yuanai/ui)
│   ├── core/       # API Client / Hooks / Store (@yuanai/core)
│   └── types/      # 前后端共享 TS 类型 (@yuanai/types)
├── backend/        # FastAPI 后端
└── scripts/
    ├── _utils.mjs  # 跨平台工具函数（内部使用）
    ├── setup.mjs   # 首次项目初始化
    ├── dev.mjs     # 全栈一键启动（跨平台）
    └── dev.sh      # 全栈一键启动（Unix bash 版）
```

## 当前状态与边界

**交付状态的唯一真源是 [交付状态总表](docs/master-plan.md)。** 阶段进度看
[§1 阶段状态总表](docs/master-plan.md#1-阶段状态总表)，未做清单看
[§0 未做清单总览](docs/master-plan.md#0-未做清单总览单一真源)，前序阶段缺口看
[§3.1](docs/master-plan.md#31-2026-09-18-代码审计此前未登记的缺口)，真实运行证据看
[§4](docs/master-plan.md#4-已有的真实运行证据不等于生产放行)。`README.md`、`CLAUDE.md` 与
`docs/phases/*.md` 只做导航、能力概述和设计说明，不维护交付状态。

当前阶段概览（最新更新时间、状态图例与逐条验收项均以 master-plan 为准）：

- **Phase 0–1**：脚手架与后端核心已交付。
- **Phase 2–7**：已合入 `dev`，具备 Web / 移动端 / 桌面端、Agent 运行时、工具/MCP/执行节点、
  记忆/知识库/Skills/自动化/人格等能力，但仍有未关闭验收项。
- **Phase 8**：治理与运营后台在 `feature/phase-8-governance` 实施，独立 `apps/admin`、Web 用户控制中心、
  模型预算与策略、数据权利、隔离灾备和本地可观测探针已有实现或本地证据；当前未关闭项与整阶段验收以
  [master-plan §2.15](docs/master-plan.md#215-治理与运营后台2026-11-07实施中) 为准。
- **Phase 9–17**：仅有阶段设计文档，尚未开工；跨阶段依赖与阅读顺序见 [迭代路线图](docs/ROADMAP.md)。

需要提前知道的能力与验收边界：

- **常驻 worker 不会由 `pnpm dev:real` 自动启动**：`agent:worker`、`memory:worker`、`node:sweeper`、
  `agent:recovery-worker` 未启动时，相关能力会静默缺失而不是报错；启动方式与影响见
  [开发运行指南](docs/dev-guide.md)。
- **Skill 尚无运行时消费者**：当前评测是静态契约检查，拿不到真实执行的成功率、成本和平均 Step，
  指标保留为空而不是填 0；知识库向量检索、`packages/ui` 迁移等已知缺口见 master-plan §0 与 §3.1。
- **人格只影响表达方式**：人格片段恒在平台安全策略之后，不放宽安全与拒绝边界；桌面端与移动端目前只提供
  会话头部的助理标签与切换，助理增删改与人格编辑器仍在 Web。
- **范围与验收边界**：工具/沙箱/存储等第三方费用尚未归集，非模型计价按已确认规格延期（见 master-plan §2.15）；
  移动端原生 Google Sign-In 尚未真机联调，iOS 未实测；除人格链路外的 Web E2E 使用受控路由 mock。
  自动化与本地真实运行证据均**不构成生产部署放行**。
