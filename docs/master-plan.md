# 元AI 交付状态总表

> **本文件是「还有什么没做」的唯一真源。**
> `README.md`、`CLAUDE.md`、`AGENTS.md` 只做能力概述，`docs/phases/*.md` 只描述该阶段应该做成
> 什么样，`docs/superpowers/plans/*.md` 是一次性执行脚本 —— **都不是真源**。
> 新发现的待实现项与主动留下的技术债，**当次登记到这里**：别的会话不知道本会话发现了什么，
> 漏登记等于永久丢失。

**图例**：✅ 已交付 · 🟡 已交付但有未关闭的验收项 · ⬜ 未开工（仅有阶段文档）

**最后更新**：2026-12-31

---

## 0. 未做清单总览（单一真源）

新会话从这里挑活：**选一项 M（主要功能）作主线，顺带捎上几项 S（小任务）**。
详情逐条见后续章节。完成后**当次回写本表状态**，新发现的债也当次登记进来。

图例：⬜ 未开工 · 🟡 部分实现 · ⛔ 本轮不做

### 主要功能（M）

| ID  | 阶段 | 条目                                                                                                                   | 状态 | 详情  |
| --- | ---- | ---------------------------------------------------------------------------------------------------------------------- | ---- | ----- |
| M1  | 7    | 记忆写入流水线 MemoryExtractor：从 Run 抽取 → 敏感度分级 → 去重 → 冲突检测 → 自动激活                                  | ✅   | §2.1  |
| M2  | 7    | 混合检索：pgvector 迁移（`embedding` 现为 JSON 列）+ FTS + RRF + rerank                                                | ✅   | §2.1  |
| M3  | 7    | 知识入库流水线：多格式解析、OCR、结构感知分块、`ingestion_jobs`、质量检查                                              | ✅   | §2.5  |
| M4  | 7    | Webhook 触发：`webhook_endpoints`、`/webhooks/{public_id}`、签名/重放/限流                                             | ✅   | §2.9  |
| M5  | 7    | Skill 评测门禁 `skill_evaluations`（不通过不替换 active）+ 从经验生成 Skill                                            | ✅   | §2.10 |
| M6  | 7    | 专属助手人格 Persona（复用 `memories.assistant_id` 隔离，人格不提权）                                                  | ✅   | §2.14 |
| M7  | 5    | 八个运行时指标及真实成本源：API/Worker 经 OTLP 汇总，成本与独立账本对账                                                | ✅   | §2.4  |
| M8  | 4    | `yuanai://` 向系统注册 + `electron-builder.yml` + `resources/` 打包资产                                                | ⬜   | §3.1  |
| M9  | 3    | 原生 Google Sign-In + `POST /auth/google/native`                                                                       | 🟡   | §2.6  |
| M10 | 2    | `packages/ui` 组件库：`tokens.css` + `Button` + `MessageBubble` + 测试                                                 | ✅   | §2.3  |
| M11 | 6    | Wave 2 补齐：图片 OCR、DOCX/XLSX/PPTX 生成、剪贴板工具                                                                 | ✅   | §2.11 |
| M12 | 5/7  | 「创建助理」入口：后端懒建默认助理 + Web 全量增删改与各中心入口已交付；桌面/移动端只有标签与切换                       | 🟡   | §2.14 |
| M13 | 7    | Skill 全链路没有运行时消费者：建了/验了/激活了，Agent 从不加载                                                         | ⬜   | §2.2  |
| M14 | 8    | 多租户治理、用户控制中心、运营后台与可观测性：本地验收完成（10 条验收标准与安全演练通过）；生产部署/签名按本轮不做保留 | ✅   | §2.15 |

### 小任务（S）

| ID  | 阶段  | 条目                                                                                                        | 状态 | 详情  |
| --- | ----- | ----------------------------------------------------------------------------------------------------------- | ---- | ----- |
| S1  | 5     | Worker 预算已接通；真实队列验证零额度等待、解除后恢复且无额外调用                                           | ✅   | §2.15 |
| S2  | 7     | `local_node` 记忆不再静默过滤：路由到在线节点或明确提示不可用                                               | ✅   | §2.1  |
| S3  | 7     | MemoryCenter 三层测试（组件 / hook / api）：组件层已补，hook 层直测见 S44                                   | 🟡   | §2.14 |
| S4  | 7     | Phase 7 列表接口游标分页                                                                                    | 🟡   | §2.1  |
| S5  | 7     | 记忆导出 API                                                                                                | ✅   | §2.1  |
| S6  | 6     | `GET /tool-executions/{id}`；`/mcp-servers` 测试 / 启停 / 删除                                              | ⬜   | §3.1  |
| S7  | 6     | `update_required` 节点状态接线 + 测试（当前是死枚举）                                                       | ⬜   | §3.1  |
| S8  | 3     | `useHydrateAuth` / `ChatInput` 单测                                                                         | ⬜   | §3.1  |
| S9  | 5     | 前端 Agent 测试：组件 + hook + E2E                                                                          | ⬜   | §3.1  |
| S10 | 7     | 自动化「复制」                                                                                              | ⬜   | §3.1  |
| S11 | —     | `packages/ui` 补测试后加回覆盖率阈值                                                                        | ✅   | §2.3  |
| S12 | 7     | 记忆检索评测集（Recall@K / MRR / 引用准确率）                                                               | ✅   | §2.1  |
| S13 | —     | 硬编码文案检测（61 文件 / 458 行，等于一次 i18n 迁移）                                                      | ⬜   | §6    |
| S14 | 7     | Mobile / Desktop 侧 Phase 7 控制界面（本轮已给到助理标签与切换）                                            | 🟡   | §2.14 |
| S15 | 7     | 知识库检索的中文长查询静默退化（声明 10000 字，FTS 实为 2046 字节）                                         | ⬜   | §2.2  |
| S16 | 7     | 检索仍顶 `updated_at`：响应字段对用户撒谎 + 污染新鲜度排序                                                  | ✅   | §2.14 |
| S17 | 7     | 记忆导出不含本机正文，文件永远无法完整还原本地记忆                                                          | ⬜   | §2.2  |
| S18 | 2     | Web 不渲染后端 detail 码，记忆增删改的错误全显示「操作失败」                                                | ✅   | §2.14 |
| S19 | 2     | `ChatInterface.tsx` 2600+ 行无渲染测试（仅纯函数测试）                                                      | ⬜   | §2.2  |
| S20 | 5     | `agent_steps.output_json` 是死列，drop 属独立迁移决策                                                       | ⬜   | §2.2  |
| S21 | —     | `feature/memory-extraction-hybrid-search` 全分支 review 未完成                                              | ✅   | §2.2  |
| S22 | 7     | 向量臂无相关度下限：余弦 −1 的查询照样满分召回全部记忆                                                      | ⬜   | §2.2  |
| S23 | 7     | 执行节点永久丢失后，`local_node` 记忆永远删不掉，无强制通道                                                 | ⬜   | §2.2  |
| S24 | 6     | `run_node_job` 内部 `commit()` 会连带提交调用方的未提交改动                                                 | ⬜   | §2.2  |
| S25 | 1/2   | 微信三方登录后端完全不存在，Web 入口已于 2026-10-02 隐藏                                                    | ⬜   | §2.2  |
| S26 | 7     | 知识检索启用向量后**反而不走任何过滤**，只取最近 400 条 chunk                                               | ⬜   | §2.2  |
| S27 | —     | `conftest` 的 `_TRUNCATE_SQL` 不含知识/记忆/入库表，隔离靠级联                                              | ✅   | §2.14 |
| S28 | 7     | Webhook payload 只有文本围栏，未按工具返回值隔离（依赖 M13）                                                | ⬜   | §2.9  |
| S29 | 7     | Skill 评测拿不到成功率/成本/平均 Step，要等执行面（依赖 M13）                                               | ⬜   | §2.10 |
| S30 | 6     | `complete_success` 两个分支体完全相同，是死分支                                                             | ⬜   | §2.11 |
| S31 | 6     | `ToolRisk.low = "read"` 是枚举别名陷阱，两个名字同一成员                                                    | ⬜   | §2.11 |
| S32 | 6     | 二进制 Artifact 的预览只带 `{"size_bytes": N}`，界面无可展示内容                                            | ⬜   | §2.11 |
| S33 | 6     | `ArtifactKind` 没有 `presentation`，PPTX 被归到 `document`                                                  | ⬜   | §2.11 |
| S34 | 7     | Skill 候选只扫最近 200 条 Run，更早的重复经验归纳不到                                                       | ⬜   | §2.10 |
| S35 | 2     | 工具控制中心的「只读」徽章在工具名较长时被压成竖排单字                                                      | ✅   | §2.12 |
| S36 | 2     | 技能页「建议保存为技能」标题与说明游离在所有卡片之外                                                        | ✅   | §2.12 |
| S37 | 2     | 记忆中心无卡片容器：两排同款 pill 语义不同、空态只有一行裸文字                                              | ✅   | §2.12 |
| S38 | 2/3   | 流结束后会话列表仍在转圈（Web 侧栏与移动端抽屉同时复现）                                                    | ✅   | §2.12 |
| S39 | 3     | 移动端暗色模式模型选择器选中行仍是浅底，标题白字白底不可读                                                  | ✅   | §2.12 |
| S40 | 3     | 移动端「联网搜索」按钮恒为 disabled，无法开启                                                               | ✅   | §2.12 |
| S41 | 3     | 移动端新会话输入栏缺图片/视频/音乐开关（会话内 7 个，新会话只 4 个）                                        | ✅   | §2.12 |
| S42 | 2/3   | 标题生成成功但晚于流结束时，客户端要等下次会话列表刷新才摘掉转圈                                            | ⬜   | §2.12 |
| S43 | 7     | 人格没有 `packages/core` hook 层，Web 手搓 `useQuery`，桌面/移动端会再搓一遍                                | ⬜   | §2.14 |
| S44 | 7     | `useMemories` 没有直接的 hook 层测试，只靠组件测试间接覆盖                                                  | ⬜   | §2.14 |
| S45 | 2     | `KNOWN_API_ERROR_CODES` 手维护，后端新增 detail 码时静默退通用文案                                          | ⬜   | §2.14 |
| S46 | 2/6   | detail 码出口没推广：`ToolControlCenter` 17 处、`SkillCenter` 1 处仍是通用文案                              | ⬜   | §2.14 |
| S47 | 5     | 默认助理保存已接真实 API；创建、切换与懒建共用串行边界，刷新保留选择                                        | ✅   | §2.15 |
| S48 | —     | 前后端各自 mock，没有测试把跨端契约钉在一起（本轮预览 GET/POST 漂移就是这么漏的）                           | ⬜   | §2.14 |
| S49 | 2     | 嵌套 i18n 键无门禁：`locale-parity` 只比键集合，引用不存在的路径不红                                        | ⬜   | §2.14 |
| S50 | 2     | `['assistants']` 查询 5 个调用点 4 份写法，`enabled`/`staleTime` 已不一致                                   | ⬜   | §2.14 |
| S51 | 7     | Run 侧人格候选项不去重（聊天侧去重），同类纠正会在收件箱堆重复项                                            | ⬜   | §2.14 |
| S52 | 7     | 人格候选项搭便车复用记忆抽取提示词，抽取准确率没有独立评估                                                  | ⬜   | §2.14 |
| S53 | 7     | 人格候选项线索词全是中文，非中文用户的表达方式纠正永远不入队                                                | ⬜   | §2.14 |
| S54 | 7     | `AssistantResponse` 不含人格，列表页要展示人格摘要就是 N+1                                                  | ⬜   | §2.14 |
| S55 | 2/7   | 「默认模型」两个真源：Web 取模型目录 `isDefault`，后端取 `DEFAULT_ASSISTANT_MODEL`                          | ⬜   | §2.14 |
| S56 | 2/3/4 | ~~三端助理切换器与模型切换器不是同一种控件~~ 已改掉：桌面/Web 自绘 listbox 面板、移动 `BottomSheetModal`    | ✅   | §2.14 |
| S57 | 3     | ~~ActionSheet 不可滚，选项多了选不到后面的~~ 换 `BottomSheetScrollView`；Web/桌面面板加 `max-height` + 滚动 | ✅   | §2.14 |
| S58 | —     | ~~截图命名两套~~ 14 张全部改成端前缀（`web-` / `desktop-` / `mobile-`），README 引用同步                    | ✅   | §2.14 |
| S59 | 2/8   | Web 认证中间件未被 Next.js 发现，未登录直达用户控制中心会停在加载态                                         | ✅   | §2.15 |
| S60 | 8     | 预算解除后 queued/waiting_approval 暂留旧预算错误码，实际执行已恢复                                         | ✅   | §2.15 |

### 本轮不做（⛔）

| 条目                                                           | 原因                   |
| -------------------------------------------------------------- | ---------------------- |
| 生产部署环境验收、Windows/macOS 安装包签名与目标平台安装验收   | 属部署真实环境遗留问题 |
| Browser Worker 完整安全灰度、真实外部 MCP 经 UI 的完整链路验收 | 同上                   |

---

## 1. 阶段状态总表

| 阶段     | 主题                                 | 状态 | 说明                                                                              |
| -------- | ------------------------------------ | ---- | --------------------------------------------------------------------------------- |
| Phase 0  | Monorepo 脚手架                      | ✅   | Turborepo + pnpm + 三端骨架                                                       |
| Phase 1  | FastAPI 后端核心                     | ✅   | 认证、会话、消息、SSE、文件；审计无缺口                                           |
| Phase 2  | Next.js Web 端                       | 🟡   | 功能验收通过；`packages/ui` 已补齐（§2.3），余 S19                                |
| Phase 3  | Expo React Native 移动端             | 🟡   | 已合入 `dev`；原生 Google 登录未实现（§3.1）                                      |
| Phase 4  | Electron 桌面端                      | 🟡   | `yuanai://` 未向系统注册、打包资产缺失（§3.1）                                    |
| Phase 5  | Agent 运行时与任务状态机             | 🟡   | 预算与指标已有本地闭环，其他前序遗留见 §3.1                                       |
| Phase 6  | 工具系统、MCP、沙箱、执行节点        | 🟡   | Wave 2 已补齐（§2.11），余协议版本门与 S30–S33                                    |
| Phase 7  | 记忆、知识库、Skills、自动化、人格   | 🟡   | 人格已交付（§2.14）；Skill 仍无运行时消费者（M13）                                |
| Phase 8  | 治理、控制中心、运营后台、可观测     | ✅   | 本地验收完成（10 条验收标准与安全演练通过）；生产部署/签名按本轮不做保留（§2.15） |
| Phase 9  | 生活/学习/工作空间与连接器           | ⬜   | 仅有阶段文档                                                                      |
| Phase 10 | 自主性、委派与评测                   | ⬜   | 仅有阶段文档                                                                      |
| Phase 11 | 个人数字孪生（含助手形象、实时语音） | ⬜   | 仅有阶段文档；形象与实时语音为本次新增范围                                        |
| Phase 12 | 开放生态（含跨渠道机器人）           | ⬜   | 仅有阶段文档；机器人章节为本次扩写                                                |
| Phase 13 | 实时视频对话与视觉理解               | ⬜   | **本次新增阶段**，仅有阶段文档                                                    |
| Phase 14 | 终端 TUI 与本地执行节点              | ⬜   | **本次新增阶段**，仅有阶段文档                                                    |
| Phase 15 | 小程序端（Taro）                     | ⬜   | **本次新增阶段**，仅有阶段文档                                                    |
| Phase 16 | 人格文件、上下文压缩、钩子、外置记忆 | ⬜   | **2026-10-07 新增阶段**，仅有阶段文档（§2.13）                                    |
| Phase 17 | 多 Agent 协作与调度                  | ⬜   | **2026-10-07 新增阶段**，仅有阶段文档（§2.13）                                    |

---

## 2. Phase 7 — 已落地的代码面

2026-09-15 核对当前 checkout，Phase 7 的**控制面**（数据模型、CRUD API、共享层、Web UI）
已实现并有自动化测试，不再是「尚未开始」。

> ⚠️ **2026-09-18 代码审计更正**：此前本节写的是「Phase 7 主干能力已实现」，**这个说法过宽**。
> 已实现的是「增删改查 + 界面」的控制面；Phase 7 文档 §4（记忆写入流程）、§5.1（混合检索）、
> §6.1（知识入库流水线）、§7.3（从经验生成 Skill）、§8.2（Webhook 触发）、§11.3（Skill 评测门禁）
> 所描述的**核心机制尚未实现**。逐条见 §3.1。
>
> ✅ **2026-09-29 更正的更正**：上述六项里，**§4（记忆写入流程）与 §5.1（混合检索）已实现**，
> 见 §2.1。**§6.1（知识入库流水线）已于 2026-10-02 实现**，见 §2.5。
> **§7.3（从经验生成 Skill）、§8.2（Webhook 触发）、§11.3（Skill 评测门禁）已于
> 2026-10-03 实现**，见 §2.9 / §2.10 —— 六项核心机制至此全部有代码面。
> 但 §11.3 想要的「成功率 / 成本 / 平均 Step」仍测不出来（Skill 无执行面，见 M13 与 S29），
> 评测取的是静态契约检查。

### 2.1 记忆抽取与混合检索（2026-09-29 交付）

分支 `feature/memory-extraction-hybrid-search`，43 个 commit。**以下每条都核对过文件与行号**，
不以「做了记忆相关的活」整片推断。

| 条目 | 状态 | 证据                                                                                                                                                                                                                                                                                                                                 |
| ---- | ---- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| M1   | ✅   | `services/memory_extraction.py` 的 `extract_from_run` 依次做抽取 → `classify_sensitivity` → `find_duplicate` → `find_conflict` → `decide_status` → 激活时补 embedding。**链路闭环有据**：`workers/agent_worker.py:120` 投 `enqueue_extraction` → Redis `memory:extract` → `workers/memory_worker.py:29` 取出并调用 —— 不是只有控制面 |
| M2   | ✅   | `models/memory.py:103` 的 `embedding` 已是 `Vector(EMBEDDING_DIMENSIONS)`（迁移 `q1a2b3c4d5e6_add_pgvector_columns.py`），不再是 JSON 列；`search_vector` 为 TSVECTOR；`services/memory_retrieval.py` 以 RRF 融合 FTS 臂与 pgvector `cosine_distance` 臂，后接确定性规则 rerank                                                      |
| S2   | ✅   | `services/memory_node.py` 把 `local_node` 记忆路由到用户的桌面执行节点；节点不在线时 `MemoryPage.local_unavailable` 明确置真（按「本页含 `local_node` 行」且 `select_fresh_node(...) is None` 纯 SQL 判定，不发节点 RPC），不再静默过滤                                                                                              |
| S4   | 🟡   | **只有 `/memories` 加了游标分页**（`api/v1/memories.py:72` 的 `cursor` 参数）；`knowledge_bases` / `skills` / `automations` 三个列表接口仍无分页。本行按字面是「Phase 7 列表接口」复数，故只能标部分                                                                                                                                 |
| S5   | ✅   | `GET /memories/export`，路由声明在 `/{memory_id}` 之前以免被吞；伪造游标返回 422 而非静默首页                                                                                                                                                                                                                                        |
| S12  | ✅   | 评测集 + Recall@K / MRR / 引用准确率三条 floor（0.80 / 0.80 / 1.0），三轮重测一致。**floor 正好卡在本语料关键词检索天花板**：20 条标注查询中 4 条与答案无字面重叠，其余 16 条首位命中，16/20 = 0.80                                                                                                                                  |

> ⚠️ **部署前提（不满足则上述能力在生产环境空转）**：`memory:worker` 与 `node:sweeper`
> 必须作为常驻进程部署。前者不跑则 agent run 永不抽取记忆，后者不跑则失联节点永不置
> `offline`。四个 worker 的启动方式见 [开发运行指南](dev-guide.md)。

| 面       | 证据                                                                                                                                                                |
| -------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 数据模型 | `backend/app/models/{memory,knowledge,skill,automation,assistant}.py`                                                                                               |
| 迁移     | `n7a8b9c0d1e2_add_memory_context`、`o8a9b0c1d2e3_add_skill_versions`、`p9a0b1c2d3e4_add_knowledge_base`、`p9b1c2d3e4f_add_automations`                              |
| 服务     | `memory_service.py`、`memory_retrieval.py`、`knowledge_service.py`、`skill_service.py`、`skill_validation.py`、`automation_service.py`                              |
| Worker   | `backend/app/workers/automation_scheduler.py`                                                                                                                       |
| API      | `backend/app/api/v1/{memories,knowledge,skills,automations}.py`                                                                                                     |
| 共享层   | `packages/core/src/api/{memories,knowledge,skills,automations}.ts` + 对应 `hooks/use*.ts`                                                                           |
| Web UI   | `apps/web/src/app/(main)/agent/{memories,knowledge,skills,automations}` + `components/agent/*Center.tsx`                                                            |
| 后端测试 | 集成 `test_memories`、`test_knowledge_bases`、`test_skills_api`、`test_automations`；单元 `test_memory_service`、`test_skill_validation`、`test_automation_service` |
| Web 测试 | `components/__tests__/{KnowledgeCenter,SkillCenter,AutomationCenter}.test.tsx`（**MemoryCenter 无测试**）                                                           |

> 2026-09-16 实测（本地 PostgreSQL）：后端单元测试 **261 passed**，
> Phase 7 集成测试（memories / knowledge_bases / skills_api / automations）**11 passed**。
> 真实栈端到端验收状态见 §4。

### Phase 7 未关闭项

| 状态 | 条目                                                                                                                                           |
| ---- | ---------------------------------------------------------------------------------------------------------------------------------------------- |
| ✅   | 2026-09-17 复跑：前端单元 **673 passed**（web 197 / desktop 304 / core 127 / mobile 45），Web E2E **66 passed**，Desktop 真机 E2E **3 passed** |
| 🟡   | 记忆检索评测（Phase 7 文档 §11.2）未见评测集与指标产出                                                                                         |
| 🟡   | Mobile / Desktop 侧的记忆、知识库、Skills、自动化控制界面未实现（仅 Web）                                                                      |
| ⬜   | **专属助手人格（Persona）** —— 本次新增范围，见 §5                                                                                             |

### 2.2 本轮新登记的债（2026-09-29，S21–S24 于 2026-10-01 全分支 review 时补登）

交付 §2.1 过程中发现、**本轮未修**的问题。逐条都核对过代码，不是推测。

| ID  | 问题                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                   |
| --- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| S15 | **中文长查询静默退化**。实测 `plainto_tsquery('simple', …)` 在 **2046 字节（约 682 汉字）** 处退化成空查询：678 字仍可用、684 字起为空，**无异常、无日志**。记忆检索已把上限统一压到 500 字避开它，但**知识库检索仍声明 10000 字**，中文长查询会无声返回空结果。与中文分词债同根                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                       |
| S16 | **检索会顶 `updated_at`**。`memory_retrieval.py` 在 ORM 实例上写 `last_used_at` 后 flush，触发 `models/memory.py` 的 `onupdate=func.now()`。分页排序键已改为不可变的 `created_at`（见发现 M），**不再丢数据**；但 `MemoryResponse.updated_at` 仍对用户撒谎（只读了一下却显示「刚修改」），并污染检索关键词臂的新鲜度排序 —— 关键词臂的次级排序键正是 `updated_at`，而两字中文查询下 `word_similarity` 对所有行恒为 0（见同文件 ponytail 注释），此时**整个关键词排序退化成 `updated_at DESC`**，于是上一次检索的赢家被钉在队首反复召回，形成赢者通吃的正反馈。最小修法：用 Core `UPDATE` 显式写 `updated_at=Memory.updated_at` 压掉 `onupdate`                                                                                                                                                                                                                         |
| S17 | **导出不含本机正文**。节点在线时 `localUnavailable` 为 `false`，但 `local_node` 条目的 `content` 依旧是 `null` —— 这份文件**永远不足以完整还原本机记忆**。已写进 schema docstring 与 TS JSDoc。真正的修法（导出时向节点批量取回）属新功能                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              |
| S18 | **Web 不渲染后端 detail 码**。记忆的创建/更新/删除错误在前端没有任何出口，新加的 `504 LOCAL_MEMORY_APPROVAL_TIMEOUT` 对网页用户只表现为「操作失败」，用户无从知道是自己审批超时                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                        |
| S19 | **`ChatInterface.tsx` 2600+ 行却只有纯函数测试**，模型目录的加载态与失败态在 web 侧无渲染测试（逻辑覆盖做在 `packages/core`，desktop 有渲染测试）                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                      |
| S20 | **`agent_steps.output_json` 是死列**。API 字段已移除（`28e6a14`），数据库列保留，drop 属独立迁移决策                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                   |
| S21 | ✅ **全分支 review 已完成**（2026-10-01）。前两次派出的审查都被基础设施配额错误（HTTP 402）中断，改由主会话逐面手查，五个面全覆盖：隐私边界（查出并修掉 `source_excerpt`/`structured_data` 绕道上云，`625153e` + `3b9c59a`）、游标健壮性（四类畸形输入均被单个 `except ValueError` 兜住）、异常吞底（新代码无 `except Exception`）、检索融合（查出并修掉节点分数霸榜，`f68ea9c`；另登记 S22）、节点存活与作业路由（`node_is_fresh` 直判 `last_seen_at`，不依赖 sweeper 跑过；无节点立刻 `unavailable` 并如实冒泡成 `localUnavailable`，不伪装成「没有记忆」；另登记 S23/S24）                                                                                                                                                                                                                                                                                          |
| S22 | **向量臂没有相关度下限**。`_cloud_results` 的向量臂只有 `ORDER BY cosine_distance LIMIT recall`，没有任何距离阈值；而 RRF 只消费名次，首名无论距离多远都得 `1/(RRF_K+1)`。实测：存两条记忆后用与它们**正交**（余弦 0）乃至**反向**（余弦 −1）的查询向量检索，关键词臂零命中的情况下仍召回全部 2 条，分数 0.125 / 0.1071 —— 与完美匹配拿到的分数一模一样。两个线上调用点（`api/v1/memories.py:113`、`agent/coordinator.py:541`）都传 embedding，因此**只要库里有记忆，检索就永远不会返回空**，`coordinator` 会把这些无关记忆当成用户事实注入上下文；返回给客户端的 `score` 同样不含匹配质量信息。修法要定一个余弦阈值，需拿真实 embedding 模型在 `tests/integration/test_memory_retrieval_eval.py` 上标定精确率/召回率，拍数字属独立决策，不在本轮瞎猜                                                                                                                  |
| S23 | **节点永久丢失则本地记忆永远删不掉**。`delete_memory` 对 `local_node` 记忆先调 `drop_local_memory`，节点不可用时抛错、整次删除失败（这是刻意的：好过把正文永久留在用户磁盘上）。但机器丢了或重装了的用户，这些记忆连同云端元数据**再也删不掉**，没有强制通道。真正的修法（带明确告知的强制删除，承认正文可能仍留在那台机器上）属新功能                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                 |
| S24 | **`run_node_job` 内部会 `commit()`**。它必须提交执行记录才能让节点网关看见（`tool_runtime_service.py`），于是**连带提交调用方当时所有未提交的改动**。当前三个调用点都安全，但安全性全靠调用顺序：`create_candidate` 刻意把 `push_local_memory` 放在 `db.add` 之前，一次检索里 `_cloud_results` 写的 `last_used_at` 则会被本地臂的这次 commit 顺手提交。下一个在改了一半数据之后调用它的人会拿到静默的部分提交，而且不会有任何报错                                                                                                                                                                                                                                                                                                                                                                                                                                      |
| M12 | **任何端都没有「创建助理」入口**（2026-10-02 登记）。后端有 `POST /agent/assistants`（`backend/app/api/v1/agent.py:78`），`packages/core` 也导出了 `createAssistant`（`packages/core/src/api/agent.ts:50`），但 `apps/web`、`apps/mobile`、`apps/desktop` 三端加起来**零处调用**，注册流程也不自动建默认助理（`is_default` 在 `backend/app/services/` 下只出现在 `ai_service.py` 的模型列表里，与助理无关）。后果是新用户的助理列表恒为空，而五个控制面全部以「取到助理」为前提：`MemoryCenter.tsx:112/136`（记忆类型开关与「添加记忆」按钮恒 `disabled`）、`AgentWorkspace.tsx:438`（`if (!assistant …) return`，**连 Agent Run 都发不出去**）、`AgentSettings.tsx:59`、`SkillCenter.tsx:241`、`AutomationCenter.tsx:35`。也就是说 Phase 5/7 的控制面对真实用户整体不可达，只有直接打 API 建过助理的人才看得见功能——本仓此前所有 Phase 7 界面验证都是在这种前提下做的 |
| S25 | **微信三方登录只有壳**（2026-10-02 登记并隐藏入口）。后端 `auth.py` / `oauth_service.py` / `config.py` 里 `wechat`、`weixin` **零命中**，没有路由、没有服务、没有配置；而 Web 登录页一直渲染着一个 `disabled` 的「微信」按钮（`title="第三方登录即将开放"`），设置页也有一行恒为「未绑定」且点不动的微信绑定。已按用户要求把这两个入口删掉（`login/page.tsx` 的按钮、`SettingsModal.tsx` 的绑定行，连同只为微信存在的 `available` 开关与其死分支），i18n 文案与图标资源保留，等后端落地再放回来。移动端与桌面端本来就没有微信入口，无需改动                                                                                                                                                                                                                                                                                                                            |
| S26 | **知识检索一旦启用向量就不做任何过滤**（2026-10-02 登记，已逐行核对 `knowledge_service.py:275-290`）。`query_embedding is None` 时才会加 `WHERE`（FTS + ilike 关键词，`:275-281`）；**非 None 时整段过滤被跳过**，候选集退化成 `order_by(KnowledgeChunk.created_at.desc()).limit(min(limit*20, 400))`，即「最近 400 条 chunk」，再在 Python 里打分。后果是知识库一旦超过 400 条 chunk，更早的相关内容**永远召回不到**，且**配了 API Key 的生产环境反而比没配 Key 的开发环境更差**（后者走关键词过滤，至少命中全库）。记忆侧 `memory_retrieval.py` 已有正确的 pgvector + FTS + RRF 实现，知识侧应复用。这条直接影响 phase-7「pgvector + FTS 混合检索达到阈值」的验收                                                                                                                                                                                                    |
| S27 | **测试库清理清单不全**（2026-10-02 登记）。`backend/tests/conftest.py` 的 `_TRUNCATE_SQL` 没有列出知识库 / 记忆 / `ingestion_jobs` 等表，用例间隔离完全依赖 `users ... CASCADE` 级联。任何未来不以 `users` 为外键根的新表都会在用例之间静默串状态，且失败现象会出现在别的用例里，很难定位                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              |
| M13 | **Skill 是个没有消费者的控制面**（2026-10-02 登记，已自行核对）。`grep -rln "skill" backend/app --include=*.py -i` 只命中 7 个文件：`models/skill.py`、`schemas/skill.py`、`api/v1/skills.py`、`services/skill_service.py`、`services/skill_validation.py`、`models/__init__.py`，加上只负责注册路由的 `main.py`。`grep -rn "skill" backend/app/services/agent/ backend/app/workers/ -i` **零命中**——Agent 运行时（coordinator、各 worker）从不加载、从不注入、从不执行任何 Skill。也就是说用户可以创建 Skill、通过校验、激活版本，而这些动作对 Agent 的实际行为**没有任何影响**。这同时意味着 §11.3 评测门禁里「成功率 / 成本 / 平均 Step」四项指标在当前仓库里无从测起（M5 因此只能做静态契约评测），phase-7 §7.3「从经验生成 Skill」产出的 Skill 同样无人消费                                                                                                       |

> 另有一条**已在本轮修掉**、值得记住的失效模式：`tests/integration/test_browser_worker.py`
> 断言了 example.com 的线上正文，该站点删掉 `<h1>` 后本仓 CI 会直接变红（CI 跑集成套件且带
> `-x`，一红即停）。已改为只断言正文非空（`8039c8e`）。**测试不要断言外部站点的文案。**
>
> 另一条同样**已修**、同样值得记住的：跨组件比较分数前必须先对齐量纲。桌面节点回传的
> `score` 是 `1/(index+1)`（名次倒数，节点侧注释已写明「云端按名次再做融合排序」），
> 云端分数则是 RRF 融合＋规则重排之后的值，上限 0.383、典型 0.08。两者同表排序的结果是
> 节点命中无条件吃满整个 `limit`（`limit=8` 实测 8/8），云端记忆被静默挤出上下文，
> 且挤出与相关度无关；节点自报一个 `9.0` 就能霸榜，而回包是不可信输入。已改为按名次换算成
> `1/(RRF_K+r)`，与云端单臂同口径（`f68ea9c`）。**两路分数来自不同打分器时，先换算名次再排序。**

---

### 2.3 `packages/ui` 共享组件库（2026-10-02 交付，Phase 2 / M10 + S11）

2026-09-18 审计登记的「交付物从未创建」已关闭。**逐条核对过文件与行号**。

| 条目 | 状态 | 证据                                                                                                                                                                                                                                                                           |
| ---- | ---- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| M10  | ✅   | `packages/ui/src/styles/tokens.css`（79 行）照 `docs/ui-spec.md` 落背景/文字/品牌/边框/功能色/代码块/间距/圆角/字体全部变量，`tokens.css:62` 的 `[data-theme='dark']` 覆盖暗色；`packages/ui/src/styles/globals.css:2` 引入它，使 `@yuanai/ui/styles` 单入口即可拿到全部 token |
| M10  | ✅   | `packages/ui/src/components/Button.tsx:8` 的 `cva` 定义 primary/secondary/ghost/danger 四变体与 sm/md/lg/icon 四尺寸；`Button.tsx:67` 原生分支置 `aria-busy` 并把 `loading` 并入 `disabled`，`Button.tsx:68` 注入 spinner；`Button.tsx:58` 的 `asChild` 分支走 Radix `Slot`    |
| M10  | ✅   | `packages/ui/src/components/MessageBubble.tsx:20` 助手消息无气泡直出正文，`MessageBubble.tsx:25` 用户消息右对齐渐变气泡（`rounded-[18px_18px_4px_18px]`），与 `docs/ui-spec.md`「核心组件规范 / MessageBubble」一致                                                            |
| M10  | ✅   | `packages/ui/src/index.ts:2` 经 `src/components/index.ts` 导出 `Button` / `MessageBubble` 及其 props 类型；全部导出带中文 JSDoc，包内零平台专用 API                                                                                                                            |
| M10  | ✅   | 测试 17 条：`src/components/__tests__/Button.test.tsx`（10 条，含 disabled / loading / asChild / 变体 / `cn` 覆盖）、`MessageBubble.test.tsx`（4 条）、`src/lib/__tests__/cn.test.ts`（3 条）；`packages/ui/tests/setup.ts` 接 `jest-dom` 并在每例后 `cleanup`                 |
| S11  | ✅   | 实测覆盖率 **100 / 100 / 100 / 100**（stmts / branch / funcs / lines），按仓库防退化棘轮约定写回 `packages/ui/vitest.config.ts:14`；同时去掉 `passWithNoTests`，测试集消失即报错                                                                                               |

> ⚠️ **仍未做**：`apps/web` 依旧没有任何文件 import `@yuanai/ui`，Web 端的 Button /
> 消息气泡等价物留在 `apps/web/src/components/`。把 Web 迁到共享包属独立改动（会动 Phase 2
> 已验收的界面），不在 M10 范围内。
>
> `react-dom` 是 `@testing-library/react` 的 peer，本包未显式声明，靠
> `pnpm-workspace.yaml` 的 `publicHoistPattern: '*'` 解析 —— 与 `packages/core` 同一形态。
> 显式声明会连带把 pnpm 重新解析出的无关 peer-id churn 写进 `pnpm-lock.yaml`，故维持现状。

### 2.4 Agent 运行时可观测性（2026-10-02 交付，Phase 5 / M7）

2026-09-18 审计登记的「§14 可观测性指标未实现」已基本关闭。**逐条核对过文件与行号。**
指标注册表与 8 个具名指标集中在 `backend/app/core/metrics.py`（counter + histogram
两种类型自写约 190 行，**未引入 prometheus-client**），`/metrics` 由
`backend/app/main.py:128` 以 Prometheus 文本格式暴露，与 `/health` 同样不要求认证
（标签全是低基数枚举，无用户内容与原始身份）。

| 指标                                  | 状态 | 定义 / 埋点 / 测试                                                                                                                                                                                                         |
| ------------------------------------- | ---- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `agent_runs_total{status,model}`      | ✅   | `core/metrics.py:171` 定义；`services/agent/coordinator.py:216` 在 `_record_run_metrics`（唯一汇合点，`run()` 包住整个 bounded loop）上报；`tests/unit/test_agent_metrics.py:154`                                          |
| `agent_run_duration_seconds`          | ✅   | `core/metrics.py:174`；`coordinator.py:227`，只在终态（`TERMINAL_RUN_STATUSES`）观测，避免把审批暂停片段计成一次完整 Run；`tests/unit/test_agent_metrics.py:154`                                                           |
| `agent_steps_per_run`                 | ✅   | `core/metrics.py:177`（桶 1/2/4/8/12/20/40）；`coordinator.py:228`；`tests/unit/test_agent_metrics.py:154`                                                                                                                 |
| `agent_tool_calls_total{tool,status}` | ✅   | `core/metrics.py:180`；四个埋点覆盖成功与三类失败：`coordinator.py:593`（succeeded）、`:568`（timeout）、`:582`（ToolError 按错误码分 timeout/failed）、`:543`（桌面节点执行失败）；`tests/unit/test_agent_metrics.py:154` |
| `agent_approval_wait_seconds`         | ✅   | `core/metrics.py:183`；`approval_service.py:210` 在 `decide()` 这个 approve/deny 的唯一汇合点调用 `_record_approval_wait`（`:78`）；`tests/unit/test_agent_metrics.py:212`                                                 |
| `agent_recovery_total{reason}`        | ✅   | `core/metrics.py:186`；`workers/recovery_worker.py:83` 记 `reason="inflight"`、`:95` 记 `reason="lease_lost"`；`tests/unit/test_agent_runtime_workers.py:493`                                                              |
| `agent_tokens_total{model,direction}` | ✅   | `core/metrics.py:187`；`coordinator.py:220/222` 按**本次片段增量**上报（审批恢复会在同一 Run 上再调一次 `run()`，上报累计值会重复计数）；`tests/unit/test_agent_metrics.py:154`                                            |
| `agent_estimated_cost_usd{model}`     | ✅   | 按独立 CNY 模型账本与配置汇率折算，经 Worker OTLP 导出；两条真实本地 Run 的 Prometheus 指标与账本除以 7.2 一致，见 §2.15                                                                                                   |

2026-11-07 已补成本数据源与跨进程采集：版本化价格、CNY 独立账本和配置汇率由已批准的
治理实现提供。原有文本指标出口保留，观测栈以 OTLP 汇总 API/Worker 并避免重复抓取。
M7 的成本来源缺口关闭；本地合成账本对账不等于真实供应商账单或生产 SLO 验收。

### 2.5 知识入库流水线（2026-10-02 交付，Phase 7 / M3）

2026-09-18 审计登记的「知识入库流水线未实现」已关闭。流水线为
`取文件 → 解析/OCR → 质量检查 → 结构感知分块 → 向量化`，落在三个新服务里：
`knowledge_parse.py`（多格式结构化解析，347 行）、`knowledge_ocr.py`（RapidOCR 适配 +
降级，53 行）、`knowledge_ingestion.py`（流水线与作业状态机，254 行）。
`ingestion_jobs` 表与 `knowledge_documents.parser` 列由迁移 `u6f7a8b9c0d1` 建立。

| 验收项             | 状态 | 证据                                                                                                                                                                                                                                |
| ------------------ | ---- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 多格式解析         | ✅   | Markdown/HTML 按标题路径、PDF 按 `第 N 页`、xlsx 按 `工作表 X 第 a-b 行`、csv 按行区间、docx 按标题样式、Python 按 AST 顶层符号（`file.py::name`）分块                                                                              |
| OCR                | 🟡   | RapidOCR 作为**可选 extra**（`pyproject.toml` 的 `[project.optional-dependencies] ocr`，不进默认安装）；未安装时降级而非失败。**真实引擎从未跑过**，适配层 `result, _ = engine(image)` 的返回形状未经真引擎验证，首次真装必须先核对 |
| 结构感知分块       | ✅   | `create_document_version(blocks, parser)` 保留 section 与字符偏移；`test_markdown_file_ingests_and_citations_keep_section` 断言发布后引用的 `section == "测试文档1 > 引用定位"`                                                     |
| `ingestion_jobs`   | ✅   | 迁移在真实 Postgres 上验证过：`upgrade head` 走 `t5e6f7a8b9c0 -> u6f7a8b9c0d1`，`alembic heads` 单头，`downgrade -1` 后表与列均归零                                                                                                 |
| 质量检查           | ✅   | `EMPTY_CONTENT`/`GARBLED_CONTENT` 致命；`PARTIALLY_GARBLED`/`SHORT_CONTENT`/`DUPLICATE_CONTENT`/`OCR_UNAVAILABLE` 告警。失败的文档**不建 document**，不会污染检索结果                                                               |
| 降级路径有测试覆盖 | ✅   | `test_scanned_image_without_ocr_is_degraded_not_failed`：作业 `degraded`、`errorCode=OCR_UNAVAILABLE`、不建文档，并捕获到 `WARNING app.services.knowledge_ocr: OCR 不可用…`                                                         |

新增接口两个：`POST /knowledge-bases/{id}/sources/file`（201 返回 `IngestionJobResponse`）、
`GET /knowledge-bases/{id}/ingestion-jobs`。解析/格式/OCR 问题一律返回 201 + 作业状态
（`failed`/`degraded`）与 `errorCode`，不转成 HTTP 错误——作业本身就是审计记录；
404/403 只用于 ACL 与文件不存在。

实测门禁：`pytest` 全量 **648 passed, 1 skipped**（本功能自身 18 条）；
`ruff check` 全通过、`ruff format --check` 239 文件已格式化、`mypy app/` 120 文件无问题
（无新增 `# type: ignore`，无 `Any`/`object` 兜底）。提交 `8fb0412`。

**M3 未做到的部分**（不含在 M3 条目里，但如实记）：

1. 病毒扫描（phase-7 §6.1 的流水线步骤）未实现——本机没有扫描器，且不在 M3 条目内
2. **流水线在请求内同步跑**，没有队列/worker（代码里有 `ponytail:` 标注）。这是刻意的：
   再加一个常驻 worker 会重蹈 `memory:worker` 的覆辙——没启动时静默缺功能。
   大文件与批量导入需要重新考虑
3. 没有作业重试接口；重新入库只能重新上传并带 `sourceId`。phase-7 §10 的顶层
   `/knowledge-sources`（connect/sync/pause/re-ingest）与 `/knowledge-documents` 两个路由族
   仍不存在，只有挂在 knowledge-bases 下的嵌套路由
4. 邮件/聊天线程分块（§6.2）未实现——目前没有这类来源类型。非 Python 的代码文件退化为整文件块
5. 页码以文本形式存在 `section` 里（`第 3 页`），不是数值列
6. 入库作业没有任何前端界面（本任务只做后端）
7. 开发/测试环境下 `maybe_embed_text` 在无 `OPENAI_API_KEY` 时返回 `None`，
   chunk 向量为空、检索退化为关键词——这是既有行为，本次未改变

### 2.6 原生 Google Sign-In（2026-10-02 交付，Phase 3 / M9）

后端新增 `POST /api/v1/auth/google/native`（免认证），请求体只收 `idToken`，
返回与既有回调同口径的 JWT。移动端接 `@react-native-google-signin/google-signin`
（**原本就在 `apps/mobile/package.json` 里**，无幽灵依赖），拿到 id_token 后调该接口。
未改表结构，**没有新增迁移**——`users.google_id` 列早已存在。

**id_token 校验是真的在验签**（已逐行核对 `oauth_service.py:368-387`）：
用 Google JWKS 公钥集 `jwt.decode`，`algorithms=["RS256"]` 写死（堵掉 `alg: none`），
`issuer` 比对、`require_exp: True`；`verify_aud` 关掉**不是跳过校验**，而是因为 jose 只
接受单个 aud，紧接着在 `:381-386` 手工比对允许集合（`GOOGLE_CLIENT_ID` 恒在内

- `GOOGLE_NATIVE_CLIENT_IDS` 逗号分隔，解决 Android 客户端 aud 可能是 Web 或 Android
  client id 的问题）。JWKS 按 1 小时 TTL 缓存。

错误码：401 `OAUTH_ID_TOKEN_INVALID`（验签/iss/exp/aud 任一不过）、
400 `OAUTH_EMAIL_UNAVAILABLE`（无邮箱或 `email_verified` 非 true）、
503 `OAUTH_NOT_CONFIGURED`、503 `OAUTH_NETWORK_ERROR`（拉不到 JWKS）。

实测门禁：后端全量 `648 passed, 1 skipped`（新增 19 例，oauth 相关共 40 passed）；
`ruff check` 全通过、`mypy app/` 120 文件无问题；`pnpm typecheck` 6/6、`pnpm lint` 3/3、
`pnpm test:unit` 全绿（ui 17 / mobile 52 / desktop 327 / core 136 / web 213）。
安全向用例在测试里**自生成 RSA 密钥对签 token 并走真实 jose 验签路径**，只省掉对 Google
的网络请求：`test_wrong_signing_key_rejected`（攻击者自签、claims 全合法但公钥不在 JWKS）、
`test_foreign_audience_rejected`、`test_expired_token_rejected`、`test_wrong_issuer_rejected`、
`test_missing_exp_rejected`、`test_unverified_email_rejected`。
提交 `8aef8fd`（后端）、`3ce1f1b`（移动端）、`64967e3`（文档）。

配套文档 `docs/guides/google-android-oauth.md`（已进 `docs/README.md` 索引）：
包名取法、debug / release SHA-1 的三种取法、Web 与 Android client id 的 `aud` 对应关系、
后端与移动端环境变量、以及「Google OAuth 本身不收费」的说明，全文只用占位符。

> ⚠️ **M9 记 🟡 而不是 ✅ 的原因**：**完整原生链路从未真机/模拟器联调过**
> （SDK 弹账号选择器 → 真 id_token → 后端换 JWT）。这是**用户当次拍板的范围裁剪**
> （先写代码+文档，不申请真实 Android OAuth 客户端），不是实现缺口。
> 另：iOS 全部未实测（无 macOS/iOS 设备），`app.json` 的 `plugins` 里**没有**加该库的
> 配置插件（iOS 的 `iosUrlScheme` 需要真实 iOS client id）；移动端也没跑
> `expo prebuild` 或 Android 构建。

> 另两处有意为之的简化：指标存在**进程内存**里（API 与四个 worker 各自暴露自己的值，
> 由采集端按 instance 聚合，进程重启归零 —— counter 的正常语义）；coordinator 抛异常
> 逃出 `run()` 时不记录终态（`agent_worker.py` 会 `logger.exception` 兜住，这类 Run
> 的状态留在 `running`，由恢复 worker 重投并计入 `agent_recovery_total`）。
>
> `services/agent/metrics.py` 的结构化日志 `AgentMetrics` **保持原样**：它记的是带
> `run_id` / `step_id` / 哈希 `user_id` 的事件日志（Phase 5 §14 后半句的要求），
> 与本节的聚合指标是两件事，没有合并。

### 2.7 M4 / M5 的范围决策（2026-10-02 拍定）

> **两项均已于 2026-10-03 交付**，交付证据见 [§2.9](#29-webhook-触发2026-10-03-交付phase-7--m4)
> 与 [§2.10](#210-skill-评测门禁与从经验生成-skill2026-10-03-交付phase-7--m5)。
> 本节保留当时的范围决策记录，解释实现为什么长这样，**不要据此以为还没做**。

M4（Webhook 触发）与 M5（Skill 评测门禁 + 从经验生成 Skill）的四条范围决策：

1. **评测门禁只在「替换已有 active 版本」时强制**，首次激活放行。依据是 phase-7 §11.3
   「不通过不替换 active」的字面语义；改成全量强制会让 12 条既有 skill 集成测试全红，
   那是用测试迁就实现
2. **评测取静态契约，不做真实执行**。依据见 §2.2 的 M13：Skill 没有运行时消费者，
   没有执行面就没有「成功率 / 成本 / 平均 Step」可测。真执行需要先建 Skill 执行链，
   属独立的大事，不在 M5 范围内
3. **`skill_evaluations.estimated_cost_usd` 与 `avg_steps` 在无执行面时必须留 `NULL`**，
   禁止填 0 或编数字。M7 已经因为同类问题记 🟡（`agent_estimated_cost_usd` 定义了但
   无数据源、序列恒为 0）——一个恒为 0 的指标比 `NULL` 更有害，因为它看起来像真的。
   `validation_result` 里如实标 `"executed": false` 与原因
4. **从经验生成 Skill 用规则聚类，不用 LLM**。归一化 + 关键词 Jaccard 阈值，确定可测零成本；
   评测门禁是安全向机制，引入非确定性没有收益

Webhook 侧已定的设计要点：`webhook_endpoints.public_id` 用 `secrets.token_urlsafe(32)`
（**不可枚举**，不是自增）；密钥走既有 `TenantSecretStore` 的 AES-GCM，不新造加密，明文只在
创建/轮换时返回一次；签名用**原始 body 字节**做 HMAC-SHA256 并以 `hmac.compare_digest`
常量时间比对（重序列化 JSON 会因键序差异让合法请求验签失败）；重放防护以签名摘要为 nonce
写 Redis 且**不可用时 fail closed（503）而不是放行**；限流按 endpoint 的分钟桶计数；
触发时 `occurrence_key = f"webhook:{endpoint.id}:{delivery_id}"` 使重复投递天然幂等。
迁移 id 预留 `v7a8b9c0d1e2`（Webhook）与 `w8b9c0d1e2f3`（`skill_evaluations`），
`down_revision` 依次接 `u6f7a8b9c0d1`。

### 2.8 M11 的范围决策（2026-10-02 拍定）

> **已于 2026-10-03 交付**，证据见 [§2.11](#211-wave-2-工具2026-10-03-交付phase-6--m11)。
> 本节保留当时的范围决策记录。

M11（Wave 2 工具：图片 OCR、DOCX/XLSX/PPTX 生成、剪贴板）已定的要点：
图片 OCR **复用 §2.5 的 `knowledge_ocr.py`**（RapidOCR 可选 extra + 降级），
不写第二份适配；文档生成的文件名来自模型输出，属不可信输入，**必须复用
`knowledge_service` 的基目录约束**挡路径穿越；剪贴板是用户本机资源，走执行节点通道，
节点不在线必须明确报不可用，禁止静默返回空串假装成功。

### 2.9 Webhook 触发（2026-10-03 交付，Phase 7 / M4）

提交 `329e051`。新增迁移 `v7a8b9c0d1e2`、`app/api/v1/webhooks.py`、
`app/services/webhook_service.py`，`automation_triggers.trigger_type` 扩出 `webhook`
并把库里的 `varchar(4)` 对齐到模型声明的 16（`create_all` 的测试库看不到这个差异，
只在迁移链上存在）。

公网未认证入口 `POST /webhooks/{public_id}`，三道校验**全部 fail closed**（已核对代码）：
HMAC-SHA256 用 `hmac.compare_digest` 常量时间比对（`webhook_service.py:403`）且签名覆盖
时间戳；时间戳窗口外拒绝，窗口内以签名摘要为 nonce 登记防重放；按 endpoint 的分钟桶限流。
**重放与限流存储不可用时返回 503 而不是放行**（`WEBHOOK_GUARD_UNAVAILABLE` /
`WEBHOOK_SECRET_UNAVAILABLE`，均为 503）。`public_id` 取 `secrets.token_urlsafe(32)`
不可枚举；签名密钥走既有 `TenantSecretStore` 加密，库里只存引用与辨认前缀，明文仅在
创建与轮换响应各出现一次。触发时 `occurrence_key = webhook:{endpoint.id}:{delivery_id}`
使重复投递天然幂等。

> ⚠️ 第三方 payload 进入 Run 目标时只加了**显式数据围栏并截断**，这是降低 prompt
> injection 成功率的缓解措施，**不是隔离**。彻底的做法是让 payload 以工具返回值进入
> 上下文，取决于 M13 的 Skill / 工具执行面，已登记为 S28。

### 2.10 Skill 评测门禁与从经验生成 Skill（2026-10-03 交付，Phase 7 / M5）

迁移 `w8b9c0d1e2f3` 建 `skill_evaluations`（已在独立 scratch 库上实跑
`upgrade head → downgrade -1 → upgrade head`，`alembic heads` 单头 `w8b9c0d1e2f3`）。
新增 `app/services/skill_evaluation.py`（纯函数用例，不碰库）与
`app/services/skill_experience.py`（规则聚类），接口
`POST /skills/{id}/versions/{vid}/evaluate` 与 `GET /skills/suggestions`。

**门禁语义**：`_set_active_version` 在 `rollback=False` 且**已存在 active 版本**且目标
版本不是它时，要求目标版本**最近一次**评测为 `passed`，否则
409 `SKILL_VERSION_EVALUATION_REQUIRED`（从未评测）/ `SKILL_VERSION_EVALUATION_FAILED`。
只看最近一次，是为了让注册表变化后重测出的失败能推翻此前的通过记录。
**首次激活与回滚不设门禁**：首次激活没有可被弄坏的生产版本；回滚是 phase-7 §7.2 里
「评测回退时」的恢复手段，给它加门禁等于堵掉唯一退路。

六条静态用例（固定六条，manifest 解析失败时依赖用例**判失败而不是跳过**，否则通过率虚高）：

| 用例                         | 判什么                                                 |
| ---------------------------- | ------------------------------------------------------ |
| `manifest_contract`          | manifest 仍能按受限契约解析，且声明版本与版本行一致    |
| `content_integrity`          | 内容指纹与入库时一致（检测落库后被改写）               |
| `tool_contract`              | 声明工具在**评测时点**仍注册、版本可满足、不超风险上限 |
| `declared_tool_coverage`     | 指令里反引号引用的工具必须在 `required_tools` 内       |
| `risk_ceiling_not_escalated` | 新版本不得把风险上限抬高过待替换的 active 版本         |
| `secret_scan`                | manifest 与指令里没有内联凭据字面量                    |

`declared_tool_coverage` **只认反引号包裹的工具名**：散文里的 "calculate the total" 不该
被当成调用 `calculate`，有专门的用例守这条（`test_prose_mention_without_backticks_...`）。
`secret_scan` 的 detail **只回报模式名、不回显命中内容**，同样有用例守。
未声明工具会绕过 manifest 的风险上限，审批与预算就按错的上限算，这是
`declared_tool_coverage` 存在的原因。

**从经验生成 Skill**（phase-7 §7.3）：扫最近 200 条 `succeeded` 的 Run，目标文本切词后按
Jaccard ≥ 0.6 贪心聚类，**≥ 3 次**才出候选。中文切**二元组而不是单字** —— 单字会让
「写周报」和「写邮件」因共享「写」而相似度虚高，有用例守这条。候选给出步骤（成功工具
步骤的工具名按首现顺序）、参数化位置（同一工具跨次取值不同的参数键）、`name@^major`
形式的 `required_tools`、以及所用工具的最高风险作 `risk_ceiling`。候选**在返回前先自检**
（走一遍 `parse_manifest` + `validate_manifest_tools`），自检不过就不递给客户端，免得用户
点「保存为草稿」拿到 422。**不写库**：用户点按钮才走既有 `POST /skills`，落为 `draft`，
仍需验证 → 评测 → 激活，满足 §7.3「必须由用户确认后进入验证流程」。

**消费侧同时落地**（CLAUDE.md 的「新增功能必须确认消费侧可达」）：不加 UI 的话，门禁会
让用户在界面上**永远无法替换 active 版本** —— 有门禁、没有触发评测的入口。
`packages/types` 补 `SkillEvaluation` / `SkillEvaluationCase` / `SkillSuggestion` 与
`SkillVersion.latestEvaluation`；`packages/core` 补 `evaluateSkillVersion` /
`listSkillSuggestions` 与两个 hook；Web `SkillCenter` 在 `validated` 版本上加「评测」按钮、
展示最近一次评测的通过数与失败用例明细，并新增候选区（步骤 / 参数化位置 / 工具 / 风险 +
「保存为草稿」）。中英语言包各补 11 条键，`locale-parity` 通过。

**诚实指标**：`mode` 恒为 `static_contract`，`estimated_cost_usd` 与 `avg_steps`
**留 NULL**，界面显示「静态契约评测，未真实执行，无成本与平均 Step 数据」。
不填 0 的理由是 M7 已因同类问题记 🟡（指标定义了但无数据源、序列恒为 0）——
一个恒为 0 的指标比 `NULL` 更有害，因为它看起来像真的。

实测门禁：后端全量 `pytest` **714 收集 / 713 passed + 1 skipped，退出码 0**
（新增 `tests/unit/test_skill_evaluation.py` 9 例、
`tests/integration/test_skills_api.py` 4 例，其中 2 例新增）；`ruff check app/ tests/` 通过、
`mypy app/` 125 文件无问题；`pnpm typecheck` 6/6、`pnpm lint` 3/3、`pnpm format:check`
（改动文件）通过、`pnpm test:unit` 全绿（ui 17 / mobile 52 / desktop 332 / core 137 / web 215）。

> ⚠️ **评测是静态契约检查，不是真实执行**。phase-7 §11.3 想要的「成功率、成本、平均
> Step、错误恢复」测不出来，因为 Skill 还没有运行时消费者（M13）。真实执行面落地后，
> 本节的 `mode` 需要出现 `executed` 的行，届时才有这四个指标。已登记为 S29。

### 2.11 Wave 2 工具（2026-10-03 交付，Phase 6 / M11）

提交 `b839db5`（OCR + DOCX/XLSX/PPTX 生成）、`493fefa`（二进制产物持久化与 Unicode 文件名）、
`c9350ea`（桌面端经执行节点读系统剪贴板）。注册表新增 `image_ocr`、`docx_write`、
`xlsx_write`、`pptx_write`、`read_clipboard`（已在 `build_agent_registry()` 实列出来核对）。

按 §2.8 的决策执行：OCR 复用知识入库的 RapidOCR 适配层，引擎未安装时返回 `degraded`
而不是把工具执行打成失败，测试注入假后端不下载权重；文档生成的文件名来自模型输出，
路径分隔符与穿越段在工具边界即拒绝；生成的字节必须能被 python-docx / openpyxl /
python-pptx 重新打开读回原文，数值单元格保留原生类型（否则表格求和与排序失效）；
剪贴板走执行节点通道，节点不在线明确报不可用。

`493fefa` 顺手修掉一个自 Phase 6 Wave 1 就存在的缺陷：`_safe_name` 的
`[^A-Za-z0-9._-]` 白名单会把 `测试报告.docx` 压成 `docx`，**所有中文名产物此前只显示
扩展名**。本轮新登记的 M11 相关债见 S30–S33。

---

### 2.12 三端真机/模拟器取证与由此暴露的 UI 缺陷（2026-10-04）

本轮目标是补齐 README 的界面证据，顺带发现了 7 项此前无人登记的 UI 缺陷（S35–S41）。
**它们全是「截图时才看见」的问题：单测、typecheck、CI 都不会报，只有真跑界面才暴露。**

已取得的运行证据：

| 端     | 证据                                                                 |
| ------ | -------------------------------------------------------------------- |
| Web    | 登录 → 新会话 → 真实流式回复 → 记忆中心 → 工具控制台 → 技能中心 6 屏 |
| 桌面端 | Electron 登录与对话 2 屏                                             |
| 移动端 | Android 模拟器登录与真实流式回复 2 屏（经 `adb reverse` 打真实后端） |

移动端能跑起来是本轮先解掉的一个构建阻塞：`android/build/generated/autolinking/` 里
残留的是 8 月另一个 checkout 的绝对路径，而 `package.json.sha` 让 Gradle 跳过重新生成，
于是 13 个模块全部以空目录被 include，报成 "No variants exist"。
**根因在缓存里的路径是旧的，不在用哪套自动链接实现**，排查过程见
[跨端排障记录](troubleshooting.md)。

截图规范（本轮与用户拍定，后续补图照此执行）：Web 端统一 1440×900 视口、**不用
`fullPage`** —— `fullPage` 把滚动区拼成长图，出图像两个界面拼接；内容超一屏时滚到
要展示的区域再截一屏。移动端按设备分辨率整屏截，桌面端整窗口截。

发现的缺陷（均已于 2026-10-06 修复，逐条根因见下）：

| ID  | 端     | 现象                                                | 位置                                     |
| --- | ------ | --------------------------------------------------- | ---------------------------------------- |
| S35 | Web    | 「只读」徽章在工具名较长时被压成竖排单字            | `components/agent/ToolControlCenter.tsx` |
| S36 | Web    | 「建议保存为技能」标题与说明游离在所有卡片之外      | `components/agent/SkillCenter.tsx`       |
| S37 | Web    | 记忆中心无卡片容器，分类/状态两排同款 pill 语义不同 | `components/agent/MemoryCenter.tsx`      |
| S38 | 两端   | 流结束后会话列表仍在转圈                            | Web 侧栏与 `main/ConversationList.tsx`   |
| S39 | Mobile | 暗色模式模型选择器选中行浅底白字，不可读            | 模型切换面板                             |
| S40 | Mobile | 「联网搜索」按钮恒为 disabled                       | 移动端输入栏                             |
| S41 | Mobile | 新会话输入栏只有 4 个开关，会话内有 7 个            | 移动端输入栏                             |

S38 原本被当成移动端问题，比对 Web 截图后确认**侧栏同样在转**，所以修必须落在共享的
流状态判定上，只补移动端等于留一半。同理 S41 是移动端独有：Web 新会话欢迎页的 8 个
开关已核对齐全。

#### 根因与修法

四条「看起来是样式问题」的缺陷，根因其实都不在样式层：

- **S38 转圈不是流状态，是标题状态。** 侧栏那个圈的条件是
  `!isStreaming && titleSource === 'fallback'`，意思是「AI 标题还在生成」。
  但 `generate_and_store_title` 在生成失败时直接 `return None`，把
  `title_source` 永久留在 `fallback` —— **终态和进行中共用同一个值**，
  于是转圈没有退出条件。修法：失败时推进到新的 `fallback_final`，
  并补一条迁移把库里已有的 `fallback` 落定（不补的话代码改好了老数据照旧转）。
  顺带把前端解析白名单从字符串数组换成按来源取键的表：联合类型以后再加值会编译
  失败，而不是静默丢弃 title event。
- **S40 不是前端禁用逻辑，是后端能力探测被代理劫持。** httpx 的 `no_proxy`
  不认 `127.0.0.0/8` 这类网段写法，设了 `HTTP_PROXY` 的机器上 SearXNG 健康检查
  会被发往代理并返回 502，能力接口因此一直回 `enabled:false`，三端的 Globe 全是灰的
  且没有任何报错可查。修法：SearXNG 地址已由 `_safe_loopback_base_url` 限定为环回，
  客户端不读环境代理；Brave/Tavily 是真外部服务，继续尊重用户的代理设置。
- **S39 不是漏写暗色样式，是用错了 token。** `brand.light` 是明色专用的近白色，
  `tokens.ts` 的注释早就写明「暗色下会产生刺眼的白色块，需要分主题」，
  并准备了 `theme.brand.selected / selectedFg`。模型选择器、默认徽章、Markdown 的
  行内 code 与引用块四处都直接用了 `brand.light`，一并改为读主题。
- **S41 不是漏渲染按钮，是媒体任务需要一个已存在的会话。** 入口条件是
  `Boolean(conversationId)`，而空态屏还没建会话。修法不是放开条件，而是补上
  `onCreateMediaTask`：先建会话再建任务，成功后跳到会话页看进度卡。

S35/S36/S37 是同一个模式的两次重复：`max-width + margin:auto` 这类列宽规则是给页面
直接子元素写的，一旦嵌进卡片或 section，auto 边距就把内容收缩居中。修完两处都要重截
图确认 —— 两次都是截图才看出来，typecheck 与单测全绿。

新登记 S42：标题生成成功但晚于流结束 0.25 秒窗口时，客户端要等下一次会话列表刷新才
摘掉转圈。不影响失败路径（已由 `fallback_final` 覆盖），但窗口内界面仍在撒谎。

---

### 2.13 能力覆盖审计与两个新增阶段（2026-10-07）

用户给出 12 项能力清单，要求核对现有计划是否覆盖，未覆盖的补进计划。
逐条核对了 `docs/phases/*.md` 全文，结果如下。

| 能力                    | 审计结论                        | 落点                                             |
| ----------------------- | ------------------------------- | ------------------------------------------------ |
| plugins                 | ✅ 已有计划                     | phase-12 §4 Plugin SDK                           |
| mcp                     | ✅ 已有计划                     | phase-6 主体 + phase-12 外部 MCP                 |
| skills                  | ✅ 控制面已交付                 | phase-7 §7（运行时消费者仍缺，见 M13）           |
| cron 定时任务           | ✅ 已实现                       | phase-7 §8.1 + `automation_scheduler.py`         |
| 长期记忆                | ✅ 已实现                       | phase-7，pgvector + FTS + RRF 已闭环（§2.1）     |
| 连接其他 bot            | ✅ 已有计划                     | phase-12 §7.1 波次 W1 QQ / W2 飞书 / W3 企微钉钉 |
| 消息网关（邮箱）        | 🟡 原文只有一句目标             | **新增 phase-12 §7.12 邮件网关（W5）**           |
| profile（委派子 agent） | 🟡 有委派机制、无角色模板       | **新增 phase-17 §5 委派 Profile**                |
| 外置记忆                | 🟡 只有 `local_node` 特例       | **新增 phase-16 §5 外置记忆**                    |
| soul.md                 | ❌ 全仓零命中                   | **新增 phase-16 §2 `soul.md` 人格文件**          |
| curator 技能维护        | ❌ 全仓零命中                   | **新增 phase-10 §5.5 Skill Curator**             |
| 上下文压缩机制          | ❌ 全仓零命中                   | **新增 phase-16 §3 上下文压缩机制**              |
| 钩子 hook               | ❌ 命中全是 husky/React/webhook | **新增 phase-16 §4 钩子 Hook**                   |
| 多 agent 协作全套       | ❌ 基本零命中                   | **新增 phase-17**（见下）                        |

多 agent 协作逐词核对：`board` / `link` / `commit` 作为协作概念、`fan-in`、`fleet`、
`human-in-the-loop`、`journal` 全仓零命中；`fan-out` 只作为通知推送出现在
phase-4 的 `notification_service`；`调度器` 只命中 `automation_scheduler`（定时触发，
与 Task 调度是两件事）。最接近的既有设计是 phase-10 §3 子 Agent 委派、§8 长时任务
Checkpoint 和 §9 预算调度 —— 有执行机制，没有共享状态、原子提交与人工介入建模。

#### 本次的两个关键取舍

1. **没有改任何既有非目标。** phase-5:69「本阶段不实现…多 Agent 编排」是
   **Phase 5 自身**的范围声明（Phase 10 §3 本来就做委派），不构成项目级禁止。
   phase-10 的「不以更多 Agent 数量作为产品价值」「内部子 Agent 以任务分支展示，
   不模拟多人聊天气泡」是**产品与界面原则**，phase-17 §1.1 原样继承并写进验收标准
   （「界面上不出现任何多 Agent 对话形态」），而不是把它们删掉。
   CLAUDE.md 规定实现会话不得擅自改写阶段设计，因此本次只新增章节与新文档。

2. **soul.md 与 Phase 7 人格的关系是「正文形态 vs 字段投影」，不是两份真相。**
   phase-7 §3.6/§8.5 已有人格模型与编辑器，缺的是可整体读写、可 diff、可携带的正文。
   phase-16 §2 把 `soul.md` 定为权威正文，Phase 7 的人格字段降级为投影，并要求迁移时
   从现有字段生成首个版本，避免存量助理丢人格。

#### 新增阶段的依赖

- **Phase 16** 前置 Phase 7（记忆/人格控制面已交付）
- **Phase 17** 前置 Phase 10（子 Agent 委派与评测已生产验证）

两者都是 ⬜ 仅有阶段文档，未写一行代码。phase-10 §5.5 还额外记了一条依赖：
Curator 的「成功率/平均 Step」判据依赖 M13（Skill 运行时消费者），在 M13 关闭前
Curator 只能做不依赖运行指标的动作，**不得用 0 值冒充未测得的指标**（与 S29 同一原则）。

> **为什么本次没往 §0 加 M 条目**：§0 的 M/S 只登记 Phase 1–7（已交付阶段）里的缺口，
> 整个未开工的阶段一律只在 §1 阶段状态总表里跟踪 —— Phase 8–15 都是这么处理的。
> 本次新增的四处内容分属 Phase 10 / 12 / 16 / 17，全是未开工阶段，因此登记在 §1 与本节，
> 不进 §0。等这些阶段开工后，其未关闭项再按惯例登记进 §0。

---

### 2.14 专属助手人格（2026-10-14 交付，Phase 7 / M6 + M12 后端半边）

设计与计划：[`docs/superpowers/specs/2026-10-07-assistant-persona-design.md`](superpowers/specs/2026-10-07-assistant-persona-design.md)、
[`docs/superpowers/plans/2026-10-07-assistant-persona.md`](superpowers/plans/2026-10-07-assistant-persona.md)。
阶段设计见 [phase-7 §3.6 / §8.5](phases/phase-7-memory-skills-automation.md)。

**为什么 M6 不能单独做**：主聊天链路此前一条 system 消息都没有，人格只进 Agent 链路
等于在产品的主界面上完全不生效；而 M12 让新用户助理列表恒空，人格编辑器对新用户不可达。
两者不一起做就会复现本仓已登记的失效模式「控制面建完即记为交付，但没人验证有没有消费者」。

| 落地项                                                                                     | 位置                                                                                                            |
| ------------------------------------------------------------------------------------------ | --------------------------------------------------------------------------------------------------------------- |
| 3 张新表 + `conversations.assistant_id` + `memories.assistant_id` 改可空                   | 迁移 `y0d1e2f3a4b5`，`backend/app/models/persona.py`                                                            |
| 人格装配与截断的单一真源（全默认人格返回空串，调用方据此不插空 system 消息）               | `backend/app/services/persona_service.py`                                                                       |
| 默认助理懒建（覆盖注册/OAuth/Google/扫码四条建用户路径与存量用户，并发由既有唯一索引兜住） | `backend/app/services/assistant_service.py`                                                                     |
| 人格 API：读写、版本、回滚、预览                                                           | `backend/app/api/v1/personas.py`                                                                                |
| 两条链路注入：`policy.build_system_messages()` 与 `chat_service` 共用同一片段              | `backend/app/services/agent/policy.py`、`chat_service.py`                                                       |
| 用户级记忆（`assistant_id IS NULL` = 共享）只改 `accessible_filters()` 一个出口            | `backend/app/services/memory_retrieval.py`                                                                      |
| 人格候选项：线索词预筛 → 队列 → 抽取 → 待确认，accept 走白名单（不含 `forbidden_topics`）  | `backend/app/services/persona_candidate_service.py`                                                             |
| Web 助理管理 + 人格编辑器 + 版本回滚 + 候选收件箱 + 侧栏切换器                             | `apps/web/src/components/agent/{AssistantCenter,PersonaEditor}.tsx`                                             |
| 桌面 / 移动端会话头部的当前助理标签与切换器                                                | `apps/desktop/src/renderer/main/AssistantSwitcher.tsx`、`apps/mobile/src/components/chat/AssistantSwitcher.tsx` |

顺带关闭 **S27**（`_TRUNCATE_SQL` 补全）、**S16**（检索改 Core `UPDATE` 显式压 `onupdate`）、
**S18**（`apps/web/src/lib/apiError.ts` 统一出口，未知码退通用文案而不是把原始码甩给用户）。
**S3 只到 🟡**：MemoryCenter 组件层补了 18 个用例，经 MSW 打到 HTTP 边界，
因此 hook 与 api 两层是**间接**覆盖（分页、按状态分缓存、失效重取、detail 码映射都断言了），
但 `useMemories` 仍没有独立的 hook 层测试 —— 残留记 S44，别拿组件测试当三层都做了。

**真实运行证据**

| 端      | 方式                                              | 链路                                                                                                                            |
| ------- | ------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------- |
| Web     | Playwright + **真实后端**（`E2E_REAL_BACKEND=1`） | 新用户开箱即有默认助理 → 建第二个 → 改语气与开场白 → 预览随表单变 → 保存为第 2 版 → 回滚到第 1 版；另一条跑通发消息后侧栏切换器 |
| 桌面    | Playwright + 真实 Electron + 真实后端             | 会话头部显示当前助理 → 切换 → 会话真的被绑到新助理                                                                              |
| Android | 模拟器 + adb/uiautomator                          | 登录 → 打开会话 → 头部显示当前助理 → ActionSheet 切换 → 后端确认绑定变更                                                        |

界面截图见 [README 界面预览](../README.md)（`web-assistant-persona.png`、`web-persona-history.png`、`desktop-assistant-switch.png`、`mobile-assistant-switch.png`）。

**过程中发现并修掉的缺陷**（都是单测全绿、只有真跑才暴露的，与 §2.12 同一类）

| 缺陷                                                                                                                           | 根因                                                                                                                                                                              |
| ------------------------------------------------------------------------------------------------------------------------------ | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 人格编辑器换助理后，新人格到达前照常渲染**上一个助理**的表单，用户这期间的输入会被冲掉，此时按保存会把旧助理的人格写到新助理上 | `persona` 查询换 key 后 `data` 变 `undefined`，而 `form` 仍是旧值，渲染前没有校验表单属于哪个助理                                                                                 |
| 版本历史被收窄并居中                                                                                                           | 版本列表复用 `.persona-list`，吃到了页面级 `max-width + margin:auto`（与 §2.12 记过的同一个病根，页面列宽规则必须限定为 shell 的直接子元素）                                      |
| 预览卡片被拉到与左栏等高，底部大片空白                                                                                         | `.persona-editor-body` 没写 `align-items: start`，grid 行默认 stretch                                                                                                             |
| 移动端会话头部挤成三层（标题 / 助理 / 模型各一行）                                                                             | 助理与模型选择器各占一行；改为并排一行并加 `·` 分隔                                                                                                                               |
| 预览接口前后端不一致：客户端发 `GET` + 查询参数，后端只实现读已存值                                                            | 两侧各自 mock，单测全绿。已改为 `POST .../persona/preview` 带草稿体（自由文本进 URL 既可能超长又会把人格内容写进访问日志），**这一处偏离 spec §10.1**                             |
| 计划里 `truncated` 的判定规则本身是错的                                                                                        | 原规则为「greeting 非空且不在片段里」；没写开场白时，拒绝话术加禁止话题也能顶爆预算而被丢掉语气与长度偏好，却一律报 `truncated=false`。改由装配器直接返回 `(fragment, truncated)` |
| 桌面端会话头部断行：分享按钮被挤到第二行                                                                                       | 头部是三列网格（左按钮 / 中 / 右动作），助理切换器被当作**第四个**子元素插入，第四项被推到第二行第一列。改为助理与模型共占中间一格                                                |
| `pnpm check:runtime` 在 fnm / asdf 环境下恒报「pnpm 版本不对」，拦住所有 `dev:*` 入口                                          | `getPnpmVersion()` 把 `npm_execpath` 当 JS 文件交给 node 执行，垫片脚本必然抛错，而 `catch` 直接返回 `null`。已改为抛错后继续走 PATH 兜底，并补 `test:scripts` 用例               |
| 三端在**会话创建前**都选不了助理：空态屏的切换器被整块隐藏，第一轮对话只能用默认助理                                           | 切换器只接受「改已有会话」一种落库方式（`PATCH`），没有会话就没有出口。改为空态屏先把选择记在本地，`POST /chat/conversations` 带 `assistantId` 落库（后端早已支持该字段）         |
| Web 助理切换器挂在侧栏搜索框下面，欢迎页看不到；展开的面板压在会话列表上                                                       | 位置是照侧栏布局就手写的，没有对齐另两端 —— 桌面/移动都放在会话头部紧挨模型选择器。已搬进头部中间格，与模型控件同款、同间距                                                       |
| `/agent/*` 八个页面全都没有返回入口，进去只能按浏览器后退键（桌面壳里连后退键都没有）                                          | 八个页面各是独立路由、自带 shell，公共导航从来没人写。返回条放在 `app/(main)/agent/layout.tsx` 一处，八页同时生效                                                                 |
| Agent 各中心（记忆 / 技能 / 工具 / 知识 / 自动化 / 任务 / 审批）在界面上**一个入口都没有**，只能直接敲 URL                     | 又一次「控制面建完即记为交付，没人确认进不进得去」。入口清单抽成 `agentCenters.ts` 挂进用户面板，并补双向用例：路由目录与清单必须一一对应，新增页面忘了挂入口就挂测试             |

**本轮已知取舍**（spec §13）

| 取舍                                                          | 升级路径                          |
| ------------------------------------------------------------- | --------------------------------- |
| 桌面 / 移动端只做助理标签与切换，增删改与人格编辑器未做       | 并入 S14                          |
| 主聊天侧候选项靠中文线索词预筛，词表外的说法抓不到            | 见 S53；要全量需每轮一次模型调用  |
| 人格片段按**字符**计预算（1200），不是 token                  | 需要精确 token 预算时接 tokenizer |
| 预览是静态装配结果，不展示模型实际回答                        | 用户 2026-10-07 已拍定            |
| 候选项只在 Run 成功后与聊天预筛命中时产生，不回溯历史会话     | 回溯需要批量重跑抽取              |
| 真实后端 E2E 默认跳过（CI 的 `web-e2e` job 没有后端与数据库） | 见 S48                            |

**控件一致性现状**（S56 关闭后的事实，别凭印象推断）

| 端   | 模型切换                                       | 助理切换                                     | 选项过多时                   |
| ---- | ---------------------------------------------- | -------------------------------------------- | ---------------------------- |
| 桌面 | 自绘 `role="listbox"` 面板，按 provider 分组   | 同款自绘 listbox，与模型同占头部中间格       | 面板 `max-height: 60vh` 可滚 |
| Web  | 自绘 `aria-haspopup="menu"` 面板（头部中间格） | 同款自绘面板，紧挨模型选择器（`gap: 10px`）  | 列表 `max-height: 40vh` 可滚 |
| 移动 | `BottomSheetModal`（`ModelSelectorSheet.tsx`） | `AssistantSelectorSheet`（同款 BottomSheet） | `BottomSheetScrollView` 可滚 |

---

### 2.15 治理与运营后台（2026-12-31，本地验收完成）

分支 `feature/phase-8-governance`（已合并到 `dev`）；本轮继续已批准的完整治理范围，验收目标是本地真实栈。
用户于 2026-11-05 明确后台应为 `apps/admin` 独立应用，单独启动和构建，复用共享包及认证
后端；独立应用的 15 个页面、登录/MFA、主题、语言和统计图表已实现并完成本地冒烟。
四个用户控制中心均落在 `apps/web`，权限总览、紧急控制、模型用量/预算、数据与设备已接通。
数据权利已有本地浏览器、对象存储和指定节点磁盘证据；非模型计价按已确认规格延期。
已提交租户与角色、权限矩阵、哈希链审计、功能开关、模型配置与价格、预算与策略、TOTP、
OTel 和共享 API 客户端。在 `68578e7` 开发检查点之后，已继续修复运行时治理边界、
break-glass/诊断授权与安全重试，以及队列、死信和部分运营 API；独立复审发现的 R1–R4 已全部关闭。
用户中心、隔离灾备及本地观测探针已完成验证，SecretStore 双密钥轮换、浏览器异常采集、Desktop/Android
轻量冒烟、最终本地回归/覆盖率、本地 Grafana webhook 告警投递及六类安全演练已完成；本地安全验收
无未处理高危问题，Phase 9 本地启动前提已满足（见下方验收结论）。生产部署与发布放行仍另行审批；
本轮已合并到 `dev`，本地 CI 全绿，远端 CI 由 GitHub Actions 验证。

审查中发现的阻断项按完整功能追踪，修复与验证结束后逐项回写：

| 功能边界           | 缺口与验收要求                                                                                                                              | 当前状态                                                                                                                                                                 |
| ------------------ | ------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| 身份与租户         | 注册/OAuth 在首次写入前绑定稳定用户身份的个人租户，ORM 与迁移的非空约束一致；已有租户缺失时拒绝继续，改名/删除后重注册不复用旧租户          | 本地提交 `2a76294`；128 项聚焦回归、最终身份/helper/MCP 33 项、MFA 6 项与精确提交候选 18 项通过，独立复审通过                                                            |
| MFA 与登录         | 统一绑定、登录、刷新与受限凭据边界；防重放与限流故障关闭；恢复码可靠交付；Web 消费者与桌面扫码失败提示                                      | 四项独立审查问题已关闭；`8b9743c`、`65aa61f` 定向回归与复审通过，真实 Web/设备联调通过；外部 OAuth 真实回调属部署环境验收                                                |
| 策略、预算与熔断   | 冻结策略、预算预留/结算、暂停与熔断已有消费者；完整审查新增账本随业务删除、旧 Run 策略复用、逐动作预算/时间、版本熔断、区域和数值边界等缺口 | 七项 Important 修复均已提交；278 项不重复回归通过；R1–R4 独立复审关闭；本地真实栈预算等待/恢复探针通过；生产 Provider 实测不在本轮                                       |
| break-glass 与诊断 | 数据库回读后撤销失败；恢复码可代替 TOTP 批准；诊断错误文本泄漏及逐次访问审计缺失，安全重试需核对副作用状态                                  | 修复已通过独立复核及真实 HTTP 授权、撤销、自然到期和逐次审计；后台安全/审计页真实浏览器加载通过；完整后台 UI 交互为非阻塞增强                                            |
| 运营 API 与指标    | 队列、自动化、节点撤销、DLQ、限流持久证据、心跳、指标和完整路由方法权限矩阵必须有真实消费者                                                 | 运营与工具授权已有定向回归，Worker 指标和账本已实测对账；最终全量回归通过；R1–R4 独立复审关闭                                                                            |
| 用户中心与后台     | 四个用户中心与数据导出/删除/保留须有真实消费者；后台关键写操作须完成真实用户流程验证                                                        | 四个中心已接通；数据/设备浏览器、对象版本清除及指定节点磁盘验证通过；Admin kill switch/审计与用户权限/预算真实浏览器链路通过；Windows/macOS 与生产部署不在本地验收范围   |
| 可观测性与演练     | 仪表盘必须有真实指标来源，灾备必须有恢复断言和 RPO/RTO 记录                                                                                 | 隔离灾备和本地全栈探针通过；Web/Admin 异常已到 GlitchTip，Desktop/Android 轻量冒烟通过；本地 webhook 告警投递与六类安全演练通过；生产 SLO 与生产告警网关不在本地验收范围 |

本次已重新运行 11 项审查复现，全部复现原问题；前端基线 `typecheck`、`lint`、`test:unit`
通过。后端全量首轮 956 项为 953 通过、2 失败、1 跳过；两处失败分别是测试建号漏绑定和
MFA 测试初始状态冲突，已定向修复并通过回归，未据此宣称最终全量通过。跳过项需要显式
授权的付费 Provider 演练，不计入通过。身份定向测试使用真实 PostgreSQL，OAuth 外部身份
来源为模拟数据；这些证据不等同于真实第三方登录验收。该轮结束时最终全量、覆盖率、真实 Web E2E、
桌面/Android 冒烟和整阶段放行均未完成；后续收口见本节末尾。

MFA 最近一批相关后端回归 132 项、core 13 项、Web 14 项通过；用户已批准的桌面扫码最小
适配有 9 项相关测试与 3 项语言包检查通过，桌面类型/lint 通过。独立复审确认四项问题均已
整改；这些自动化结果不代替真实 Web、Electron、Android 或外部 OAuth 验收。

运行时治理已分批修复独立计费账本、当前请求策略、版本熔断、逐工具预算/活动时限、
恢复准入、默认地区和数值边界，以及 HTTP 回滚后的持久拒绝证据。最新完整运行时回归
为 26 文件 269 项，加上两个不重叠文件 9 项，合计 278 项通过；Ruff/mypy 通过。
这些是合成模型、真实 PostgreSQL/Redis 和协议测试证据；独立复审 R1–R4 已关闭，真实 Provider、
硬件与生产部署不在本地验收范围。模型和工具默认仅允许 `local`，未知目的地区拒绝；外部 Provider、
S3、联网/浏览器/MCP 工具必须先有可信地区声明，不能把本地进程当作外部地区证明。

2026-11-07 的跨层复现发现：Coordinator 生成的工具执行仍关联模型步骤且缺少幂等标识，
因此实际失败的只读工具无法从诊断接口重试。现已在工具开始执行前关联实际工具步骤并保存
稳定执行标识；新增 `test_coordinator_diagnostics.py` 经真实数据库与 HTTP 接口验证只重试
该工具、原失败历史保留、重复请求返回同一重试 Run。诊断、预算、策略、熔断与节点协议
14 文件共 137 项回归通过，Ruff/mypy 通过；旧诊断用例改用显式本地合成模型，生产地区
拒绝规则未放宽。包含 Admin 应用的根级类型、lint、单测通过；后台最新进展见下文，整阶段真实
验收仍未完成，以上结果不与此前重叠回归累加。

运营修复包括 `e6ff13c` 的真实队列/自动化统计与完整节点撤销，`af4c90d` 的分面限流持久
拒绝证据和唯一指标注册，`492e0af` 的数据库恢复计数、可恢复 DLQ 认领及安全新 Run 重试，
以及 `b6cd45b` 的配置显式空值语义。DLQ 新迁移已通过隔离 PostgreSQL schema 的升级、
回退、重升与历史回填断言。队列数据不可用时返回明确空值；未知副作用/未结算计费不自动重放，
原失败历史不改为成功。诊断/运营 API 的完整用户流程、用户中心、可观测配置和灾备脚本继续验证，
**检查点提交与定向测试通过不是阶段验收通过或发布放行**。

独立 `apps/admin` 现已覆盖 15 个后台页面，按后端权限控制导航与深链；密码登录、首次 MFA
绑定和恢复码交付复用共享认证接口。总览使用聚合响应绘制运行结果环图和失败热点条形图，
费用页支持模型、用户、助理、自动化分组并保留数值表格；零记录、零费用与接口错误有明确状态，
不生成虚构趋势。界面复用共享主题 token，使用细滚动条、主题/语言菜单和窄屏布局，审计事件
可展开资源、操作人及元数据。补充合同包括节点登记协议与当前任务、自动化实际触发/费用、
审计操作人/时间过滤，以及按申请人和批准权限隔离的紧急诊断工单列表。

本地验证：后台 79 项测试通过，行覆盖率 95.98%、分支 88.27%，图表组件各项覆盖率 100%；
后台补充合同、路由权限矩阵及工具接口的 18 项数据库集成测试通过，后端全量 Ruff/mypy 通过。
独立生产构建和真实后端 Chrome E2E 通过：管理员密码/TOTP、15 页导航、图表入口、主题和
中英文切换/刷新持久化、退出、未登录跳转，未发现页面或控制台错误。另用真实界面完成首次
MFA 绑定、10 个恢复码保存和退出；普通用户无管理导航，直接访问功能开关页被拒绝。
1440×900 与 390×844 视口完成视觉检查，状态文字在浅色/深色下达到正文对比度要求。
图表数据来自隔离 PostgreSQL 中的合成运行与账本，**不是付费 Provider 账单或生产运营数据**。
上述证据与后续本地验收共同构成 Phase 8 本地验收；生产部署放行仍另行审批。

权限中心联调时发现原 Web 中间件放在应用根目录，与 `src/app` 不同级，实际构建清单没有
注册它。现移至 `src/middleware.ts`，保护 Agent、设置和已有会话页面，保留访客聊天首页、
公开页面与独立 Admin 的跳转；登录返回地址保留查询参数。真实本地 HTTP 回归先复现
未登录返回 200，修复后 3 项通过，验证私有页面跳转、公开页面与会话标记放行；
后端继续独立验证身份和资源权限，页面 cookie 标记不作为 API 授权依据。

用户权限中心 `/agent/permissions` 已连接真实后端，按本人及租户分页聚合工具授权、连接/MCP、
设备、有效记忆与自动化，显示配置范围、执行位置、有效期和已记录的最近运行，不返回凭据、路径
或资源正文。暂停和恢复由已有运行时消费；批量撤销复用连接/MCP/节点服务及逐项审计，节点
令牌和配对失效，排队任务取消。权限中心从 Web 账号菜单可达，提供确认、失败重试与结果反馈，
缺少本地认证信息时返回登录页；分类和历史数据为空时保留真实空值，不制造使用记录。

验证：包含 6 项新权限合同的 40 项数据库回归通过，最终 6 项复跑通过（重叠用例不累加）；
共享 API/hook 8 项、Web 权限/导航/语言资源 13 项通过，Ruff/mypy 通过。
真实 Chrome 的 5 项路由与权限用例通过，包含登录返回、仅有 cookie 的过期页面、暂停后刷新、
恢复、撤销、焦点恢复、英文文档语言与 390px 表格；最终无页面或控制台错误。另以隔离库
实测 UI 暂停后计算接口返回 `422 AGENT_PAUSED`，恢复后成功返回 42，撤销连接和设备后
实际接口均回读为 `revoked`。桌面截图为 1440×900，窄屏截图为 390×844 视口的整页。
这里的设备是合成配对记录；真实桌面节点与整阶段安全、灾备演练仍待完成。

模型治理复审另发现临时聊天与自动标题可绕过模型禁用/熔断，且聊天未消费平台、租户、用户
及会话绑定助理的地区策略。现两条聊天入口共用开流前模型解析；持久会话先确定真实助理，
主模型与标题共用同一有效策略。标题被拒绝或改道时采用本地标题并结束加载状态，合法聊天与
合法 fallback 仍可执行。68 项真实 PostgreSQL/HTTP 合成模型回归通过，覆盖四层地区策略、
非默认助理、标题实际调用目标和原有聊天行为；Ruff/mypy 通过。旧测试使用独立合成模型
及可信地区声明，未放宽实际 Provider 的默认拒绝规则。工具连接授权已按下述边界修复。

工具的共享创建、执行与审批恢复现统一校验实际授权来源：六个内置文件/文档工具按本人和
租户的文件或托管工作区权限准入，精确匹配注册契约与处理函数；自报 scope 或 metadata
不能冒充外部权限。显式连接每次回读当前状态，撤销、文件归属变化或失效身份会被拒绝。
全链路正向回归同时修复 XLSX 联合类型校验和 Office 文档输出额度；文档落为 Artifact 后
只把引用交给后续模型。66 项主回归与 76 项兼容回归均通过，包含六工具、同名替换拒绝、
超限拒绝、MCP/节点/审批及注销后的本机清除；本地存储下的 OCR 仅验证无引擎降级路径。
Ruff/mypy、core 180 项和 Web 298 项通过；这些集合与其他功能回归有重叠，不累计。

默认助理设置 `/settings/agent` 已修复（S47）：保存调用既有更新接口，只提交默认标记，
刷新后按服务端默认项恢复；本机 Agent 显示偏好在保存成功后写入，失败保留原值并反馈错误。
真实联调进一步复现了切换默认时的唯一索引冲突，现将创建与更新逻辑收敛到助理服务，
与懒建共用用户行锁，先清除旧默认、再写入新默认；不重置模型、人格或其他未提交字段。
26 项数据库/人格回归通过，覆盖创建即默认、来回切换、并发选择、空值拒绝及其他用户隔离。
Web 新增 3 项组件回归，真实 Chrome 完成登录、修改默认助理、服务端回读、刷新持久化与
1440×900 整页截图，无页面或控制台错误；不涉及真实模型调用。

扩大回归时曾有 `test_chat.py` 的 12 项既有流式用例被模型地区规则拒绝，未到达原行为断言。
该批 31 通过、12 失败的结果已由上面的 68 项模型治理回归覆盖；旧夹具改为显式本地合成
模型，原 SSE、历史、编辑、重新生成与取消断言保留，真实地区拒绝用例仍通过。

用户用量与预算 `/agent/usage` 已连通独立账本，支持今日/本月及模型、助理、自动化分组，
保留业务对象删除后的历史费用、未结算预留和精确十进制金额。可设置个人每日/月度费用、
月度 Token、软提醒阈值及自动化单次/每日/月度限额；`null` 清空与 `0` 零额度均参与真实
接口与既有预算闸，保存只修改指定配置并记录审计。该页面从 Web 账号菜单可达。

验证：21 项数据库、预算硬限及工具步骤回归通过；6 项新增 Web 组件用例加导航与语言
资源检查共 12 项通过，根级 lint/typecheck/unit 通过（Web 290 项，其他包含缓存）。
Web 覆盖率为行/语句 52.81%、函数 59.76%、分支 76.73%，对应防退化阈值提升为
52/59/76/52；用量中心组件行覆盖率 92.78%。
真实 Chrome 完成个人/自动化预算保存、清空、回读与刷新持久化，以及中英文、明暗主题和
1440×900/390×844 整页检查，无页面或控制台错误；用例结束恢复原预算并删除合成自动化。
截图金额来自已有的隔离库合成账本，不是供应商账单；浏览器用例未发起模型调用。
**工具、沙箱、存储及其他第三方费用尚未归集**，页面已明确说明。按已确认设计 §6.2/§14，
本阶段只汇总工具/沙箱调用次数，第三方单价表作为后续技术债，不是本阶段新增范围。
任务队列上的实际等待/恢复及跨端演练仍须在整阶段本地验收中完成。

数据与设备中心已完成七类异步导出、按类型/整账户删除、保留期限与周期清理、任务重试及
注销回执。API 生命周期自动消费持久任务；注销保留独立账本与不可变审计，旧导出随删除失效。
真实上传/注销竞态曾留下孤儿对象，现五个存储写入口持有用户键共享锁到提交，注销受理使用
互斥锁并回读有效身份；分片中途提交后重新取锁。数据域 68 项回归、8 项竞态回归及 27 项
既有上传/认证回归均通过，各集合分别留证；Ruff/mypy 通过。

真实 Chrome 四项最终用例覆盖导出下载、保留消费、删除与回执刷新、指定节点清除、双语主题
及桌面/窄屏整页。真实 MinIO 两版本与删除标记清除后，邻接对象和其他用户前缀保留。
节点验证复用既有 Desktop 服务/执行器，通过真实 WebSocket/Ed25519 完成两项独立写入/删除
及 ACK；目标磁盘正文与云端索引清空，另一节点哨兵保留。该驱动使用合成 AES-GCM 适配器，
**不构成 Electron UI 或系统 safeStorage 验收**。入口与接口见开发指南和 API 文档。

隔离灾备已完成本地真实 PostgreSQL PITR、Redis 全丢后的 Run/队列恢复、MinIO 版本恢复、
审计归档新库恢复。审计额外验证恢复后继续追加、UPDATE/DELETE 拒绝与完整链重算；
11 项脚本护栏测试覆盖目标与资源归属。全部本轮容器/卷已清理，精确 RPO/RTO 和
小规模合成数据的测量边界见[灾备演练记录](dr-drills.md)。这不替代生产恢复容量验证，
也不代替仍在收口的工具授权、聊天有效策略、可观测栈与整阶段门禁。

---

本地可观测栈已通过真实 API 与两个独立 Worker 的端到端探针。零预算时模型调用数为 0，
本人 API 清空上限后由 Recovery 恢复，经审批真正执行工具；两条 Run 完成，共 6 次模型调用、
480 tokens、CNY `0.000480000`，预留归零。Langfuse 两条 trace 均串联 Run、模型、工具、审批
和 Worker，回读内容未包含测试敏感标记。Prometheus 四个采集目标正常，成本与账本/7.2
一致；Grafana 五个仪表盘、五条告警及 Runbook 已加载；GlitchTip 实际新增一条脱敏后端异常。
探针进程、临时数据库、专属 Redis 数据与凭据已清理；本轮观测容器结束时停止，六个观测数据卷保留。

可观测端口已支持配置（`8d58df4`）：因宿主 3001 被其他项目占用，本轮使用 Langfuse `3101`、
Grafana `3002`、GlitchTip `3003`、Prometheus `9090`，未触碰其他项目容器。GlitchTip 初始化
将项目 public key 规范化为 Sentry SDK 要求的 32 位十六进制（`7879fa5`）。当前配置下重新运行
`pnpm observability:probe` 通过：两条 Run 均为 `succeeded`，预算等待阶段 Provider 调用数为 0，
6 次模型调用/480 tokens/CNY `0.000480000` 与账本一致，Langfuse 两条 trace 均包含 `agent.run`、
`model.call`、`tool.execute` 等观察且 canary 不存在，Prometheus 四个目标正常，Grafana 5 个仪表盘、
5 条告警、默认 webhook 接收器与路由策略已加载，GlitchTip 新增 1 条脱敏异常；探针进程、隔离数据库与
Redis 数据均已清理。

本地 Grafana 告警投递已完成验证（2026-12-31）：`contact-points.yml` 配置 `yuanai-local-webhook`
（`host.docker.internal:19100/yuanai-alerts`），`policies.yml` 将默认路由指向该接收器。探针校验
接收器类型、URL、方法与策略接收器后，调用 Grafana 的接收器测试接口；接口返回 200、接收器状态
`ok`，本地接收端收到 `status=firing` 且 `alertname=YuanAIProbeAlert` 的 webhook。该证据验证的是
Grafana 接收器配置与本地网络投递，**不等于真实告警规则触发、外部通知网关或生产告警送达**。

Web 与 Admin 的异常 SDK 已接入并完成真实浏览器链路：Chrome/Playwright 在两端触发未捕获异常，
向 GlitchTip `/api/1/envelope/` 发送均返回 HTTP 200，回读 2 条事件，`BROWSER_GLITCHTIP_CANARY` /
`ADMIN_GLITCHTIP_CANARY` 均未出现，事件只保留脱敏字段且 release 为 `0.2.0`。该证据的
`frame_count=0`（未保留 `/_next/static/` 栈帧），不宣称栈帧验收；生产告警网关与生产 SLO 不在本地验收范围。
Web/Admin 遥测测试与全仓覆盖率门禁通过；另有 52 个真实 HTTP 安全检查通过，包含 MFA、
角色/资源隔离、诊断授权与撤销、60 秒自然到期、逐次审计及真实数据库不可变触发器。

SecretStore 双密钥轮换已完成（`78d2d0e`）：双钥读取、主钥写入、原子重加密、表锁串行化与失败
审计，管理入口为 `pnpm secrets:rotate`，约束见 `docs/security/secret-key-rotation.md`。真实
PostgreSQL 定向回归 20 项与独立复核 4 项通过，隔离演练 `cleanup_verified=true`；仅使用合成密钥
与合成 Secret，未轮换真实业务密钥。

Desktop 轻量冒烟通过：`pnpm --filter @yuanai/desktop build` 成功；真实 Electron、真实后端和可用
safeStorage 环境运行 `tests/e2e/execution-node.spec.ts -g "会话头部"`，`1 passed (2.7s)`，覆盖真实
登录、多助理切换与后端持久化回读；不代表 Windows/macOS 打包、签名、自动更新或安装验收。
Android 冒烟通过：`pnpm --filter @yuanai/mobile android` 构建并安装 debug APK（Android 15 /
Medium_Phone），真实登录后打开已有会话，头部显示当前助理，通过 BottomSheet 切换到第二助理，
后端 `PATCH /api/v1/chat/conversations/{id}` 返回 200 且回读绑定一致；全程 0 次模型调用，无 JS
错误或崩溃（仅开发模式 Reanimated reduced-motion 提示）。证据见
`.codex/phase8-android-smoke-result.json`。

S60 已修复（`6e0e457`）：恢复队列/审批时清空旧预算等待错误，审批入队后诊断状态不再残留
`AGENT_COST_BUDGET_EXCEEDED`；预算/治理等待语义与账本未改变。最终本地回归：后端全量
**1364 passed、1 skipped、0 failed**（跳过项为未授权的付费 Provider 演练），Ruff check、mypy app/
与 Ruff format check（app/tests）通过；前端运行时检查、lint、typecheck、串行单测 998 项、Prettier、
37 项脚本测试与全仓覆盖率门禁通过（Web 54.54/76.21/59.7/54.54，Core 51.71/82.64/70.64/51.71，
Admin 96.08/88.44/89.13/96.08）；本地 Grafana webhook 告警投递、六类安全演练、Admin/Web 真实 E2E 与
2026-12-31 四项 DR 复跑通过。
Phase 8 本地验收完成（状态 ✅）；README 界面预览已按 1440×900 单屏规范刷新，覆盖用户控制中心与
独立管理后台的运行总览、工具 kill switch、哈希链审计截图，数据来自本机真实栈和隔离库合成账户。
生产部署、Windows/macOS 打包签名与发布放行仍按 §0 ⛔ 与 §3.1 保留；本轮已合并到 `dev` 并推送远端验证。

#### Phase 8 本地验收结论（2026-12-31）

**§14 十条验收标准**

| #   | 验收标准                                                  | 本地证据                                                                                                                                                                                     |
| --- | --------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 1   | 用户能查看并撤销工具、设备、记忆和自动化权限              | `apps/web/tests/e2e/permissions-real.spec.ts` 真实 Chrome 通过；`backend/tests/integration/test_me_permissions.py` 与权限中心后端回归通过                                                    |
| 2   | 用户能设置预算硬上限，超限后无额外消费                    | `test_budget_enforcement.py`、`test_tool_step_budget_gate.py`、`test_runtime_budget_recovery.py`；观测探针零预算等待、Provider 调用 0、解除后恢复完成；`usage-real.spec.ts` 真实 Chrome 通过 |
| 3   | 运营后台能定位失败 Run、队列拥堵和成本异常                | `test_admin_observability_views.py`；`apps/admin` 15 页；`admin.spec.ts` 与 `governance.spec.ts` 真实 Chrome 通过                                                                            |
| 4   | support/operator 默认无法查看用户原始内容和 Secret        | `test_admin_api_matrix.py`、`test_admin_read_views.py`、`test_run_diagnostics.py`、`test_security_drills.py` 管理员凭据泄漏演练                                                              |
| 5   | 高风险策略、管理员操作和 break-glass 全部可审计           | `test_audit_events.py`、`test_run_diagnostics.py`、`test_break_glass_service.py` 与 Admin 写操作审计回归；哈希链与数据库不可变触发器通过                                                     |
| 6   | Prompt injection、SSRF、跨租户和重复副作用演练通过        | `test_security_drills.py` 六类演练、`test_web_security.py`、`test_tenant_isolation.py`、`test_agent_runtime_drills.py` 通过                                                                  |
| 7   | OpenTelemetry trace 能串联 Run、模型、工具、审批和 Worker | 观测探针两条 Langfuse trace 均含 `agent.run`、`model.call`、`tool.execute`、`approval.wait`、`worker.execute`；`test_tracing_spans.py` 通过                                                  |
| 8   | kill switch 能在规定时间内停止新高风险执行                | `test_kill_switch.py`、`test_versioned_kill_switch.py`、`test_runtime_tool_governance.py`、`test_runtime_governance_boundaries.py`；Admin 真实 E2E 停用工具并审计可见                        |
| 9   | 数据导出/删除和本地节点清除流程可验证                     | `test_data_rights.py`、`test_data_retention.py`、`test_data_job_recovery.py`、`test_data_node_routing.py`；`data-rights-real.spec.ts`、`data-node-real.spec.ts` 真实浏览器通过               |
| 10  | 生产 SLO 仪表盘、告警和 Runbook 已就绪                    | `observability/grafana/` 5 仪表盘/5 告警/Runbook、`docs/slo.md`、`docs/runbooks/`；观测探针接收器测试投递成功；生产数据不在本地验收范围                                                      |

**进入 Phase 9 的本地前提**

| 前提                     | 状态 | 证据                                                                                                                   |
| ------------------------ | ---- | ---------------------------------------------------------------------------------------------------------------------- |
| 安全评审无未处理高危问题 | ✅   | [Phase 8 安全评审记录](security/phase-8-security-review.md)；R1–R4 关闭；六类安全演练通过                              |
| 租户隔离                 | ✅   | `test_tenant_isolation.py`、`test_identity_tenant.py`、`test_security_drills.py`、管理端跨租户回归                     |
| 预算硬限                 | ✅   | `test_budget_enforcement.py`、`test_tool_step_budget_gate.py`、`test_runtime_budget_recovery.py`、真实栈零预算等待探针 |
| break-glass              | ✅   | `test_break_glass_service.py`、`test_run_diagnostics.py`、真实 HTTP 授权/撤销/自然到期/逐次审计                        |
| kill switch              | ✅   | `test_kill_switch.py`、`test_versioned_kill_switch.py`、`test_runtime_tool_governance.py`、Admin 真实 E2E              |
| 恢复演练                 | ✅   | [灾备演练记录](dr-drills.md)、`pnpm test:dr`、`test_agent_runtime_drills.py`                                           |

**边界**：本结论是本地验收，不是生产部署放行。生产环境、生产 SLO 数据、生产告警网关、
Windows/macOS 安装包签名/自动更新、WORM/Merkle、RLS 落地、离线依赖漏洞扫描、真实外部
OAuth/MCP/付费 Provider 与 Browser Worker 完整安全灰度仍按 §0 ⛔ 与 §3.1 跟踪。

---

## 3. 前序阶段仍未关闭的验收项

这些来自 Phase 4/5/6，属于「代码已合并但不构成生产放行」的部分：

| 状态 | 阶段    | 条目                                                               |
| ---- | ------- | ------------------------------------------------------------------ |
| 🟡   | Phase 4 | Windows / macOS 安装包、代码签名、自动更新源与目标平台安装验收     |
| 🟡   | Phase 5 | 生产部署环境验收（本地真实栈演练通过不等于放行）                   |
| 🟡   | Phase 6 | 系统性安全测试：Prompt injection、审批后参数替换的系统性执行       |
| 🟡   | Phase 6 | Browser Worker 完整安全灰度                                        |
| 🟡   | Phase 6 | 真实外部 MCP 经 Web 控制中心 UI 的完整链路验收（后端链路已有证据） |
| 🟡   | 全局    | 生产部署环境验收                                                   |

### 3.1 2026-09-18 代码审计：此前未登记的缺口

对 Phase 1-7 的验收标准逐条比对源码（不信任文档自述状态）后新发现的缺口。
**这些此前没有任何记录**，`docs/phases/*.md` 与本文件都默认它们已完成。

图例：⬜ 未实现 · 🟡 部分实现

#### Phase 1 — FastAPI 后端

无缺口。7 条验收项全部可追溯到代码与测试。

#### Phase 2 — Web 端

| 状态 | 条目                                                                                                                                                                                                                                                                                   |
| ---- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| ✅   | ~~`packages/ui` 的 Phase 2 交付物从未创建~~ 2026-10-02 补齐 `styles/tokens.css`、`components/Button.tsx`、`components/MessageBubble.tsx` 与三份测试，覆盖率阈值同时加回，逐条证据见 §2.3。**`apps/web` 仍未 import 该包** —— 功能等价物留在 `apps/web/src/components/`，迁移属独立决策 |

#### Phase 3 — 移动端

| 状态 | 条目                                                                                                                                                                                                                                      |
| ---- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| ⬜   | 原生 Google Sign-In（§5.2）与 `POST /auth/google/native`（§17）未实现。`@react-native-google-signin/google-signin` 在 `package.json` 里但**从未被 import**，`login.tsx` 把 google 和 github 一样走浏览器流程。验收项「Google 原生」未达成 |
| ⬜   | §15.3 要求的 `useHydrateAuth`、`ChatInput` 单测不存在（三项只有一项）                                                                                                                                                                     |

#### Phase 4 — 桌面端

§3 此前只记了「安装包/签名/自动更新**未验收**」，以下是**功能与资产本身缺失**，性质不同：

| 状态 | 条目                                                                                                                                                                                                                                                                                                     |
| ---- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| ⬜   | `yuanai://` 从未向操作系统注册：`apps/desktop/src` 无任何 `setAsDefaultProtocolClient`，`package.json` 的 build 段无 `protocols`。URL 解析器与 `second-instance`/`open-url` 处理都在，但没人认领这个 scheme，因此「深链接从浏览器唤起」「Linux `.desktop` 注册」「OAuth 回跳拉起应用」三条验收项无法通过 |
| ⬜   | `apps/desktop/electron-builder.yml`（§5.1）不存在；内联配置缺 icon、NSIS 安装器图标、mac `hardenedRuntime`/`entitlements`/麦克风与摄像头用途声明、deb/rpm 依赖（libsecret 等）、linux `MimeType`                                                                                                         |
| ⬜   | `apps/desktop/resources/`（§5.3）不存在：无应用/托盘/安装器图标与 `entitlements.mac.plist`；托盘图标目前借用 `apps/mobile/assets/icon.png`                                                                                                                                                               |

#### Phase 5 — Agent 运行时

| 状态 | 条目                                                                                                                                     |
| ---- | ---------------------------------------------------------------------------------------------------------------------------------------- |
| ✅   | 八个运行时指标及成本源已接通；本地跨进程探针核对真实 Worker 指标、独立账本与汇率，见 §2.4 / §2.15                                        |
| ✅   | Worker 预算参数与数据库闸已接通；本地真实队列在零额度下进入 waiting_budget 且模型调用为零，本人 API 解除后由 Recovery 恢复完成，见 §2.15 |
| ⬜   | §13.3 前端集成/E2E 测试**一个都没有**：无 AgentWorkspace 组件测试、无 `useAgentRun` hook 测试、无 agent E2E spec                         |

#### Phase 6 — 工具与执行

| 状态 | 条目                                                                                                                      |
| ---- | ------------------------------------------------------------------------------------------------------------------------- |
| ✅   | §10 Wave 2「图片 OCR 统一解析入口」**已实现**（2026-10-03，见 §2.11）：`image_ocr` 工具复用知识入库的 RapidOCR 适配层     |
| ✅   | §10 Wave 2「工作区文件生成 DOCX/XLSX/PPTX」**已实现**（2026-10-03，见 §2.11）：`docx_write` / `xlsx_write` / `pptx_write` |
| ✅   | §9.4「获取剪贴板内容」**已实现**（2026-10-03，见 §2.11）：`read_clipboard` 经执行节点通道，节点离线明确报不可用           |
| 🟡   | §12.1 缺 `GET /tool-executions/{id}` 快照；`/mcp-servers` 缺测试/启停/删除                                                |
| ⬜   | §13.3「Desktop 低于最小协议版本进入 `update_required`」未实现：该枚举值是死代码，从未被赋值，只做精确字符串拒绝，无测试   |

#### Phase 7 — 记忆/知识库/Skills/自动化

**这是最大的一簇。**2026-09-18 审计时控制面（CRUD + UI）完成而核心机制基本没做；
下表的状态列已按后续交付逐条更新，**条目文字保留当时的审计结论**便于回溯。

| 状态 | 条目                                                                                                                                                                                                                                         |
| ---- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| ✅   | §4 记忆写入流程 / MemoryExtractor **已实现**（2026-09-29，见 §2.1）。原审计结论：`create_candidate` 的唯一调用点是用户手动 POST，没有从成功 Run 中抽取、没有 PII/敏感度分级、没有去重、没有冲突检测、没有自动激活策略                        |
| ✅   | pgvector 与 §5.1 RRF 混合检索**已实现**（2026-09-29，见 §2.1）。原审计结论：两处 embedding 都是 `JSON` 列，检索是 Python 内存里的 `(关键词重合 + 余弦)/2` 全量打分，RRF 与 rerank 不存在。**知识库侧仍有 S26**（启用向量后反而不过滤）       |
| ✅   | §6.1 知识入库流水线**已实现**（2026-10-02，见 §2.5）。原审计结论：只有文本规范化 + 固定长度分块，无 OCR、无 PDF/Office/表格/代码解析、无结构感知分块、无质量检查                                                                             |
| ✅   | §8.2 Webhook 触发**已实现**（2026-10-03，见 §2.9）。原审计结论：触发类型只有 `once                                                                                                                                                           | cron`，全仓 `webhook`**0 命中**，无`/webhooks/{public_id}` 路由 |
| 🟡   | §3.3-3.6 的表：`ingestion_jobs`（§2.5）、`webhook_endpoints`（§2.9）、`skill_evaluations`（§2.10）**已建**；`skill_tool_requirements` 仍未建（声明工具目前存在 `skill_versions.required_tools` 的 JSON 列里），`assistant_personas` 见 §5 N1 |
| 🟡   | §7.3「从经验生成 Skill」与 §11.3「评测不通过不得替换 active 版本」**已实现**（2026-10-03，见 §2.10）。评测取静态契约检查，§11.3 的「成功率 / 成本 / 平均 Step」仍测不出来（M13 / S29）                                                       |
| ✅   | §5.3 本地记忆**已不再静默过滤**（2026-09-29，见 §2.1 / S2）：路由到在线桌面节点，节点离线时明确提示不可用。节点永久丢失后的强制删除通道仍缺（S23）                                                                                           |
| 🟡   | §10 API 缺口：记忆导出已实现（S5）、knowledge-sources/documents 生命周期端点已实现（§2.5）；游标分页仍只覆盖部分接口（S4）、自动化「复制」仍缺（S10）                                                                                        |
| ⬜   | MemoryCenter 三层全无测试（组件 / hook / api），而另外三个 Center 都有                                                                                                                                                                       |

> 以上条目均为 2026-09-18 的**代码审计结论**，已逐条核对文件与行号；其中 pgvector、
> budget 未接线、`setAsDefaultProtocolClient` 缺失、`packages/ui` 空壳、webhook 0 命中
> 五项由当时会话二次复核确认。**状态列随后续交付更新**（✅ 的行附了交付章节号），
> 只有仍为 ⬜ / 🟡 的行才是待办。

---

## 4. 已有的真实运行证据（不等于生产放行）

- 本地自动化门禁全绿：根级运行时/类型/单元/集成/lint/格式/脚本/构建，后端串行 pytest + mypy + Ruff。
- 全量 Web E2E 66/66（Chromium + Mobile Safari）—— 使用受控路由 mock，**只能证明 UI 回归**。
- 真实 Linux Desktop E2E `3 passed (3.0m)`：配对、WSS challenge、本地审批、签名回调、ACK、
  取消确认、节点撤销、强制重启后任务重投与恰好一次完成、系统选择器文件授权→真实读取→未授权拒绝。
  2026-09-17 在真实后端栈上复跑通过（`3 passed (3.0m)`，0 skipped / 0 flaky）。
- 真实 provider 四步云链（搜索→提取→分析→报告）跑通并产出真实 Artifact。
- 本地真实栈演练：Worker 强制退出恢复、五分钟断线 SSE 重连重放、审批恢复/取消/幂等/租户隔离、
  执行节点重连风暴（3 节点 36 次并发重连）、结果级 spool 重放。
- 远程 CI 三项 job（Frontend / Web E2E smoke / Backend）全部通过。

---

## 5. 本次新增范围（2026-09-16 登记，2026-09-17 扩充）

用户确认的新能力。N1-N3 扩写进现有阶段，N4-N7 新开阶段编号：

| 编号 | 能力                                  | 落位                                                              | 设计文档 | 代码 |
| ---- | ------------------------------------- | ----------------------------------------------------------------- | -------- | ---- |
| N1   | 专属助手人格（Persona）               | [Phase 7 §3.6 / §8.5](phases/phase-7-memory-skills-automation.md) | ✅       | ⬜   |
| N2   | 助手形象（静态 + 音色 + 2D 动画表情） | [Phase 11 §6.5](phases/phase-11-personal-digital-twin.md)         | ✅       | ⬜   |
| N3   | 跨渠道机器人接入                      | [Phase 12 §7](phases/phase-12-open-ecosystem.md)                  | ✅       | ⬜   |
| N4   | 实时语音对话（全双工 + 打断）         | [Phase 11 §6.6](phases/phase-11-personal-digital-twin.md)         | ✅       | ⬜   |
| N5   | 实时视频对话与视觉理解                | [Phase 13](phases/phase-13-realtime-video.md)                     | ✅       | ⬜   |
| N6   | 终端 TUI 与本地执行节点               | [Phase 14](phases/phase-14-cli.md)                                | ✅       | ⬜   |
| N7   | 小程序端（Taro）                      | [Phase 15](phases/phase-15-miniprogram.md)                        | ✅       | ⬜   |

> **七项均只有设计文档，未开始编码。**

### N4 实时语音对话

用户选定：**自组 STT + LLM + TTS 流水线**（不用厂商端到端 Realtime 单体接口），
**后端签发短期凭证、媒体直连供应商**。该直连例外**只覆盖 STT/TTS 两条媒体腿**；
LLM 推理仍必须经 `ai_service.py`，否则模型路由、配额与审批全部失效。

### N5 实时视频对话

用户选定四项全做：用户摄像头视觉理解、屏幕共享视觉理解、助手侧画面复用 Phase 11 2D 形象、
通话录制与回放。**视频帧不适用 N4 的直连例外** —— 视觉理解属于模型推理，必须经
`ai_service.py`，因此帧走后端而非直连。

### N6 终端 TUI

用户选定：**客户端 + 本地执行节点**，Node/TypeScript 实现，**做成 TUI**（Ink）。
Hermes Agent 只作参考形态，按 Phase 5 D7 不 fork；命令名为 `yuanai` 而非 `hermes`。
不做 CI / 非交互模式，因此无 TTY 时高风险动作一律拒绝。

### N7 小程序端

用户选定 **Taro（React）**，能力范围是「**能在小程序上实现的都迁移过去**」，
因此阶段文档以能力矩阵形式列出可迁移 / 受限 / 不可迁移三类及其平台原因。

### N1 专属助手人格

**2026-10-14 已交付，详见 §2.14。** 原始范围：在已有 `assistants` 表之上扩展人格
（口吻、边界、开场白、称呼、拒绝风格），并与 Phase 7 记忆按 `assistant_id` 绑定。
实际落地还包含主聊天链路注入、默认助理懒建（M12 后端半边）、用户级记忆与人格候选项。

### N2 助手形象

用户选定范围：**静态形象（上传或 AI 生成）+ TTS 音色 + 2D 动画表情（Live2D / 序列帧）**。
不做 3D 数字人与声音克隆。渲染只在 Web / Desktop，Mobile 首版降级为静态立绘。

### N3 跨渠道机器人

用户选定四个交付波次：

| 波次 | 渠道                       | 说明                          |
| ---- | -------------------------- | ----------------------------- |
| W1   | QQ（官方机器人 / OneBot）  | 先打通 adapter 抽象           |
| W2   | 飞书 / Lark                | 互动卡片天然适合做审批 UI     |
| W3   | 企业微信 + 钉钉            | 与飞书同类，复用 adapter 结构 |
| W4   | Telegram + Discord + Slack | 海外渠道，Bot API 成熟        |

---

## 6. 长期技术债

| 状态 | 条目                                                                                                                                                                                                                                                                 |
| ---- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| ✅   | ~~`RUNNING.md` 与 `dev-guide.md`/`README.md` 重叠~~ 2026-09-17 收敛：`RUNNING.md` 630 行→索引存根，环境变量与移动端启动并入 `dev-guide.md`（顺带修正端口 5432→5433 的失同步）                                                                                        |
| ✅   | ~~`AGENTS.md` 与 `dev-standards.md` 规范重叠~~ 2026-09-17 收敛：630→417 行，五/六/七/八/九/十三 六节改为指针；顺带修正「Husky 在 commit 跑单测、push 跑集成测试」的错误描述                                                                                          |
| ✅   | ~~i18n 语言包无一致性门禁~~ 2026-09-17 补齐：Web/Desktop 共用的 `zh-CN.json` / `en.json` 由 `apps/web/src/i18n/__tests__/locale-parity.test.ts` 守键集一致与空值；Mobile 的 `enUS: MobileMessages = DeepStringify<typeof zhCN>` 本就由 TS 保证。随 `test:unit` 进 CI |
| ✅   | ~~无覆盖率门禁~~ 2026-09-17 补齐：CI 新增 `pnpm test:coverage` 与 `pnpm test:scripts`；web/desktop/core 的阈值改为**取当前实测值的防退化棘轮**（web 44/50/70/44、desktop 81/64/75/81、core 42/68/75/42），原先 70-80 的阈值从未被执行过，属纸面数字                  |
| ✅   | ~~Husky `pre-push` 只跑 `typecheck` + `test:unit`~~ 2026-09-17 补齐：扩为 `typecheck` → `lint` → `format:check` → `test:unit` → 后端 Ruff/mypy/单测（检测到 `uv` 与 `backend/.venv` 才跑，否则跳过并提示）。后端集成测试仍留给 CI（需 docker compose）               |
| 🟡   | **硬编码文案仍无检测**：上一条只保证两份语言包结构一致，不阻止组件里直接写中文。实测 `apps/web/src` 有 61 个文件、458 行含中文字面量，加 `no-literal-string` 类规则等于一次 i18n 迁移工程，未在本次范围内                                                            |
| ✅   | ~~`packages/ui` 无任何单元测试（0 测试文件），覆盖率恒为 0%，已移除其纸面阈值~~ 2026-10-02 补齐 17 条用例，阈值按实测值（100/100/100/100）写回，见 §2.3                                                                                                              |
| 🟡   | 覆盖率棘轮阈值远低于目标（web/core 行覆盖仅 4x%），只防退化不代表覆盖充分                                                                                                                                                                                            |
| 🟡   | `apps/mobile` 未纳入覆盖率门禁：其 vitest 按设计只跑平台无关的纯 TS 模块，RN 组件需 Detox/RTL-native 另行覆盖，百分比不可比                                                                                                                                          |
| ⚪   | Mobile / Desktop 未接 Phase 7 控制界面（见 §2）                                                                                                                                                                                                                      |
