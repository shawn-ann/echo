# 整体架构设计文档（00-Architecture）

**产品**：地道英语纠错 · 智能笔记本
**版本**：V2.1 | **状态**：草稿 | **日期**：2026年12月
**对应 PRD**：`PRD/Overview.md`（总纲）、`PRD/pages/01-Login.md`、`PRD/pages/02-Correction.md`、`PRD/pages/03-Review.md`

> 本文档为技术设计总纲，回答「系统如何搭建」，定义**顶层契约**（技术选型、项目结构、数据契约、接口约定、AI 接入契约、部署）。功能级详细设计（页面组件、业务流程、场景矩阵）见各功能设计文档：
>
> - `01-Login.md` —— 登录功能详细设计
> - `02-Correction.md` —— 纠错功能详细设计
> - `03-Review.md` —— 周/月复盘功能详细设计
>
> **契约约定**：本文件定义的内容为顶层契约，各功能文档**引用不重复**；契约变更需联动更新引用方并记录变更记录。

## 〇、文档说明

- **范围**：全栈系统（前端、后端、数据存储、AI 集成、部署、认证）
- **读者**：前后端工程师、运维、产品（理解技术可行性）
- **与 PRD 的关系**：PRD 定义 what（功能与验收），本文档定义 how（实现与契约）
- **版本约定**：技术设计文档独立版本号，不纳入 PRD 版本约束；各文档末尾维护变更记录

## 一、技术选型

| 层 | 选型 | 版本 | 决策理由 |
|----|------|------|----------|
| 前端框架 | React SPA | 19 | 登录后交互型应用，无 SEO 需求，SPA 足够 |
| 前端构建 | Vite + TypeScript | — | 启动/构建快，TS 类型保障 |
| 样式 | TailwindCSS + shadcn/ui | — | Tailwind 主题 token 直接映射 `Visual-Style.md` 色板/圆角/间距/阴影；shadcn/ui 提供 Button/Input/Card 等基础组件 |
| 后端 | Python FastAPI + SQLAlchemy(async) + Pydantic | — | AI 生态成熟（openai sdk）、异步高性能、Pydantic 天然契合结构化输出校验 |
| 数据库 | PostgreSQL | 16 | 关系型建模会话/消息/纠错报告清晰，支持 JSONB 存报告结构 |
| LLM | OpenAI 兼容 API | — | `base_url`/`api_key`/`model` 可配置，未来可无缝切国内模型（通义/DeepSeek）或 BYOK |
| 部署 | Docker Compose | — | 本地/单机一键部署，db/api/web 三服务编排 |
| 反向代理 | nginx | — | 宿主 nginx 终结 TLS，容器内 nginx 托管 SPA 构建产物 + 反代 `/api` |

## 二、总体架构

### 2.1 系统组件图

```
                ┌─────────────┐
 Browser ──────▶│  nginx      │
 (桌面/手机)      │  (web 服务)  │
                └──────┬──────┘
                       │  /api 反代
                ┌──────▼──────┐         ┌──────────────┐
                │  FastAPI    │────────▶│  PostgreSQL  │
                │  (api 服务)  │         └──────────────┘
                └──────┬──────┘
                       │  OpenAI 兼容 HTTP
                ┌──────▼──────┐
                │  LLM API    │
                │(base_url 可配)│
                └─────────────┘
```

### 2.2 模块划分

| 模块 | 位置 | 职责 |
|------|------|------|
| `web` 前端 | `web/` | 登录页、单条纠错页（`/correction/stream`）、Coach 页（`/coach`）、复盘页（`/review`）；侧边栏导航 + 退出；SSE 增量渲染 |
| `api` 后端 | `backend/` | 认证、单条纠错流式输出与入库、纠错历史分页、周/月复盘与知识点/错题沉淀（遗留日复盘接口保留）、Coach 流式端点 |
| `db` 数据库 | PostgreSQL | `users` / `sessions` / `corrections` / `daily_reviews`（遗留）/ `weekly_reviews` / `monthly_reviews` / `knowledge_points` / `mistakes` |
| `llm` 外部服务 | OpenAI 兼容 | 纠错报告、Coach 问答、复盘总结与知识点归类 |

### 2.3 请求链路

**登录**：浏览器 → 宿主 nginx → web 容器 nginx → FastAPI `POST /api/v1/auth/login` → 校验种子账号 → 签发 opaque token（DB 存哈希，见 `01-Login.md`）→ 前端写入 localStorage → 跳转 `/correction/stream`

**纠错**：浏览器 `POST /api/v1/correction/stream`（SSE）→ 后端以 Coach 提示词调用 LLM 流式输出 → 增量 JSON 解析并映射为领域事件 → 前端逐条渲染 → 流结束且校验通过后写入 `corrections` → 发送 `done`（含 `correction_id`）。失败/中断不落库。

**历史**：`GET /api/v1/corrections?limit=10&before=<cursor>`（keyset 分页，可选 `from` / `to`）→ 返回倒序记录 + `next_cursor` / `has_more`

**复盘**：`GET /api/v1/reviews/periods/{week|month}?period_start&timezone` 读取周期统计与缓存（含每天统计与 `stale`）；无缓存或已过期时由用户手动触发 `POST /api/v1/reviews/periods/{week|month}/generate` → LLM 生成汇总 → 写入 `weekly_reviews` / `monthly_reviews`；候选操作走 `POST /api/v1/reviews/periods/{week|month}/candidate`；历史列表走 `GET /api/v1/reviews/periods/{week|month}/history`。遗留 `GET /api/v1/reviews/daily` 等日复盘接口保留但新 UI 不再调用

**Coach**：`POST /api/v1/coach/stream`（SSE，受 `COACH_MVP_ENABLED` 控制，默认关闭）

## 三、项目结构

```
echo/
├── backend/                 FastAPI 工程
│   ├── app/
│   │   ├── main.py          应用入口
│   │   ├── core/            配置、错误、种子账号
│   │   ├── models/          SQLAlchemy 模型（user/session/correction/review）
│   │   ├── schemas/         Pydantic 模型（coach/correction_stream/review/auth）
│   │   ├── routers/         API 路由（auth / health / correction / coach / reviews）
│   │   ├── prompts/         提示词（coach / review / golden_cases.json）
│   │   ├── scripts/         提示词评测脚本
│   │   └── services/        业务逻辑（流式纠错、增量 JSON 解析、事件映射、复盘、LLM 客户端）
│   ├── alembic/             DB 迁移
│   ├── docs/prompts/        提示词评测报告
│   ├── Dockerfile
│   └── requirements.txt
├── web/                     React SPA 工程
│   ├── src/
│   │   ├── components/      组件（Button/Input 等 + AppLayout / Sidebar）
│   │   ├── pages/           Login / CorrectionStreamPage / CoachPage / ReviewPage
│   │   ├── api/             API 客户端（client / auth / correction / coach / review）
│   │   └── styles/          Tailwind 主题 token
│   ├── nginx.conf           托管 SPA + 反代 /api（关缓冲以支持 SSE）
│   ├── tests/e2e/           Playwright
│   ├── Dockerfile
│   └── package.json / vite.config.ts
├── deploy/                  生产部署（compose / update.sh / nginx 模板 / 备份）
├── docs/                    PRD / tech-design / wireframes / superpowers
└── docker-compose.yml       本地开发三服务编排
```

## 四、顶层数据契约

### 4.1 实体总览

> **命名约定**：「登录会话」= `sessions`（认证令牌）；「纠错记录」= `corrections`（一次提交）。二者独立，勿混淆。
>
> 旧的 `session_conversations` / `messages` / `correction_reports` 与笔记表已随单条纠错改造删除（迁移 `b7c1d2e3f4a5`）；复盘相关表由 `e5f6a7b8c9d0` 创建；周/月复盘表由 `i0d1e2f3a4b5` 新增（`daily_reviews` 保留不动）。

| 实体 | 说明 | 归属文档 |
|------|------|----------|
| `users` | 账号（MVP 固定种子账号，`username` / `password_hash` / `status`） | `01-Login.md` |
| `sessions` | 登录会话（opaque token 的 SHA-256 哈希、有效期） | `01-Login.md` |
| `corrections` | 单条纠错记录（原文 + 结构化报告 JSONB） | `02-Correction.md` |
| `daily_reviews` | 每日复盘缓存（历史契约保留，新 UI 不再使用） | 本文件 §4.3 |
| `weekly_reviews` | 周复盘缓存（汇总 JSONB + 统计快照） | 本文件 §4.3 |
| `monthly_reviews` | 月复盘缓存（汇总 JSONB + 统计快照） | 本文件 §4.3 |
| `knowledge_points` | 知识点（按 `pattern_key` 跨天全局去重） | 本文件 §4.3 |
| `mistakes` | 错题集条目（引用纠错记录与知识点） | 本文件 §4.3 |

### 4.2 纠错记录（`corrections`）

| 字段 | 类型 | 说明 |
|------|------|------|
| `id` | UUID | 主键 |
| `user_id` | UUID FK → `users.id`（CASCADE） | 按账号隔离 |
| `mode` | varchar(32) | 当前固定 `correction`，为后续模式预留 |
| `source_text` | text | 用户提交的原文 |
| `report` | JSONB | `{schema_version, errors[], rewrites[]}`，见下 |
| `schema_version` | int | 报告结构版本，当前 `1` |
| `duration_ms` | int nullable | 本次 LLM 耗时 |
| `model` | varchar(128) nullable | 预留 |
| `created_at` | timestamptz | 索引 `(user_id, created_at, id)` 支撑 keyset 分页 |

`report` 结构：

```json
{
  "schema_version": 1,
  "errors": [
    {
      "severity": "Critical | Major | Minor",
      "fragment": "原文中的错误片段",
      "type": "错误类型",
      "reason": "中文解释",
      "fix": "修正片段"
    }
  ],
  "rewrites": [
    {"id": "formal", "text": "正式表达", "note": "可省略"},
    {"id": "casual", "text": "日常表达"},
    {"id": "minimal", "text": "最小修正"}
  ]
}
```

- 流式过程中推送的 `report_start` 携带 `mode`，`done` 事件携带完整 `report` 与 `correction_id`
- 纠错报告不含知识点/learning 字段；知识点由复盘环节另行归纳

### 4.3 复盘与知识点沉淀

| 表 | 关键字段 | 说明 |
|----|----------|------|
| `daily_reviews` | `user_id` / `review_date` / `timezone` / `summary` JSONB / `correction_count` / `error_count` / `source_last_at` | **遗留保留**：唯一约束 `(user_id, review_date, timezone)`；数据与接口不动，新周/月复盘 UI 不读取也不写入 |
| `weekly_reviews` | `id` / `user_id` / `week_start` / `timezone` / `summary` JSONB / `correction_count` / `error_count` / `source_last_at` / `source_max_correction_id` / `model` / `generated_at` / `created_at` / `updated_at` | 唯一约束 `(user_id, week_start, timezone)`；`week_start` 为本地周一日期；`summary` 结构见下 |
| `monthly_reviews` | `id` / `user_id` / `month_start` / `timezone` / `summary` JSONB / `correction_count` / `error_count` / `source_last_at` / `source_max_correction_id` / `model` / `generated_at` / `created_at` / `updated_at` | 唯一约束 `(user_id, month_start, timezone)`；`month_start` 为本地当月 1 日；`summary` 结构同周复盘 |
| `knowledge_points` | `user_id` / `pattern_key` / `title` / `rule` / `error_type` / `example` JSONB / `occurrence_count` / `instance_count` / `first_seen_at` / `last_seen_at` | 规则卡（主表）；唯一约束 `(user_id, pattern_key)`，跨天/跨周期去重；`example` 为 AI 示范句 `{text, note}`，仅新建规则时生成一次；计数写入时维护，列表直接读 |
| `mistakes` | `user_id` / `knowledge_point_id`(NOT NULL) / `correction_id` / `error_type` / `source_text` / `fragment` / `fix` / `reason` | 错题实例（从表）；唯一约束 `(knowledge_point_id, correction_id, fragment)` 防重复记录；纠错记录删除时 `correction_id` 置空 |

**周期与时间归一化**

- `period` 仅接受 `week` / `month`，其他值返回 `400 INVALID_PERIOD`
- `period_start` 归一化：`week` → 所在周的周一（`day - weekday`），`month` → 当月 1 日；跨年周允许（如 12 月末的周一可能落在 12 月，`period_end = period_start + 6 天` 可跨入次年）
- `period_end`：`week` = `period_start + 6 天`；`month` = 当月最后一天（12 月自动跨年）
- `timezone`：IANA 时区名（如 `Asia/Shanghai`）；空值或非法值回落到 `Asia/Shanghai`，响应返回归一化后的时区
- 统计边界：按归一化时区的本地零点取半开区间 `[period_start 00:00 本地, period_end+1 天 00:00 本地)` 转 UTC，查询 `corrections.created_at >= start AND < end`
- `days`：按该时区本地自然日聚合，返回有纠错的日期 `{date, correction_count, error_count}` 升序

**缓存、过期与生成规则**

- 复盘必须由用户手动触发，不自动调用 LLM；缓存命中时直接返回
- 统计快照字段：`correction_count`、`error_count`、`source_last_at`（周期内最后一条纠错时间）、`source_max_correction_id`（周期内最大纠错 ID）；任一与当前周期统计不一致即标记 `stale`，前端提示「重新生成」，仍不自动生成
- `generated_at` **仅在成功生成时更新**；候选「记录/忽略」只改 `summary` JSON 中的候选状态，不改统计快照与 `generated_at`
- 无纠错记录的周期调用生成返回 `400 REVIEW_EMPTY`，不写库不清空已有缓存
- 并发保护：按 `(user_id, period, period_start, timezone)` 计算 key，使用 PostgreSQL 会话级 `pg_try_advisory_lock(hashtext(key))`；未抢到锁返回 `409 REVIEW_IN_PROGRESS`；生成过程在事务内，异常时整体 `rollback`（已有旧缓存不被破坏）；释放锁放在 `finally` 且失败时 `invalidate` 连接避免会话级锁泄漏
- 行锁串行化与合并：候选操作对周期复盘行 `SELECT ... FOR UPDATE` 并强制刷新最新摘要后提交；生成在 LLM 返回后再对同一行加锁并重读当前摘要，将生成窗口内发生的候选操作（`recorded` / 新产生的 `ignored`）合并保留到新摘要对应 `pattern_key`；生成开始前已有的 `ignored` 按重新生成规则重置为 `none`，`recorded` 继续继承
- 候选事务边界：候选「记录」在单个事务中完成规则卡 upsert、错题实例写入与复盘 summary 候选状态提交（`record_issue_to_knowledge` 只 flush 不提交）；仅在提交成功后，若为新建规则卡且提供了 LLM，再单独生成示范句并提交，示范句失败/超时不影响已记录的候选
- 候选状态机：`review_action` 为 `none | recorded | ignored`；对候选「记录」时按 `pattern_key` upsert 规则卡 + 追加错题实例（重复记录幂等、不产生新行），并置 `knowledge_exists = true`、`knowledge_point_id` 为对应卡片 ID；「忽略」仅置 `ignored`；`knowledge_exists` 表示该 `pattern_key` 已在 `knowledge_points` 中存在（生成时即计算）
- 计数口径：`occurrence_count = COUNT(DISTINCT correction_id)`（有 N 条句子犯过），`instance_count = COUNT(*)`（N 条例句），只统计用户记录过的实例
- 知识卡列表按 `last_seen_at DESC, id DESC` 排序；列表不返回实例，进入详情后自动加载实例第一页（10 条）
- 遗留日复盘接口 `GET /api/v1/reviews/daily`、`POST /api/v1/reviews/daily/generate`、`POST /api/v1/reviews/daily/candidate` 与 `daily_reviews` 表原样保留以兼容旧调用，新复盘页只使用周/月周期接口

**周期复盘 `summary` JSON 结构**

```json
{
  "overview": "本周期概览（中文）",
  "issues": [
    {
      "pattern_key": "tense:past-time-base-verb",
      "type": "时态错误",
      "title": "规则名",
      "rule": "一句中文规则",
      "count": 3,
      "advice": "练习建议",
      "examples": [
        {"source": "原句", "fragment": "片段", "fix": "修正", "correction_id": "uuid"}
      ],
      "knowledge_point_id": "uuid | null",
      "knowledge_exists": false,
      "review_action": "none | recorded | ignored"
    }
  ],
  "suggestions": ["中文建议"]
}
```

- `pattern_key` 为稳定规则键，是候选操作与知识沉淀的定位键（不再用数组下标）；同一份 summary 内不允许重复 `pattern_key`（重复视为 LLM 返回非法）
- `examples` 最多 3 条；周期输入携带 `correction_id` 并要求提示词为每条示例回传对应 `correction_id`，服务端校验该 ID 属于本周期且与示例 `(source, fragment, fix)` 匹配后采用，缺失/非法时按 `(source_text, fragment, fix)` 回退并依次映射到不同纠错 ID（重复同句不会都指向第一条纠错），匹配不到的示例被丢弃

**周期复盘接口**

| 接口 | 请求 | 响应 / 说明 |
|------|------|-------------|
| `GET /api/v1/reviews/periods/{period}` | query `period_start`（必填日期）、`timezone`（默认 `Asia/Shanghai`） | `PeriodReviewResponse`；未生成时 `review=null`；`400 INVALID_PERIOD` |
| `POST /api/v1/reviews/periods/{period}/generate` | body `{period_start, timezone?}` | `PeriodReviewResponse`；`400 INVALID_PERIOD` / `REVIEW_EMPTY`，`409 REVIEW_IN_PROGRESS`，`502 LLM_INVALID_RESPONSE` / `LLM_UNAVAILABLE`，`504 LLM_TIMEOUT` |
| `POST /api/v1/reviews/periods/{period}/candidate` | body `{period_start, timezone?, pattern_key, action: "record"|"ignore"}` | 返回更新后的 `PeriodReviewResponse`；`400 REVIEW_CANDIDATE_INVALID`（复盘不存在/候选不存在/不支持的动作）；`action` 非枚举值时由请求校验返回 `400 VALIDATION_ERROR` |
| `GET /api/v1/reviews/periods/{period}/history` | query `timezone?`、`limit`（1~50，默认 10）、`offset`（≥0，默认 0）、`today?`（可选日期覆盖，默认时区本地今天，主要用于测试） | `PeriodHistoryResponse`；`400 INVALID_PERIOD` |

`PeriodReviewResponse`：

```json
{
  "period": "week",
  "period_start": "2026-12-21",
  "period_end": "2026-12-27",
  "timezone": "Asia/Shanghai",
  "correction_count": 12,
  "error_count": 18,
  "days_with_corrections": 4,
  "days": [{"date": "2026-12-21", "correction_count": 3, "error_count": 5}],
  "review": { "overview": "...", "issues": [], "suggestions": [] },
  "stale": false,
  "generated_at": "2026-12-28T02:00:00Z"
}
```

**历史列表规则**

- 周期序列始终从「当前周期」倒序到「最早一条纠错所在周期」；未来日期的纠错不会让列表出现未来周期；若用户没有任何纠错，只返回当前周期一条（`no_corrections`）；`offset/limit` 在该序列上分页
- 每条 `PeriodHistoryItem` 字段：`period_start` / `period_end` / `status` / `correction_count` / `error_count` / `generated_at` / `sedimented` / `candidate_total`
- `status` 判定优先级：`correction_count == 0` → `no_corrections`；无缓存 → `not_reviewed`；快照过期 → `stale`；否则 `reviewed`
- `candidate_total = len(issues)`；`sedimented = issues 中 knowledge_exists == true 或 review_action == "recorded" 的数量`；前端进度百分比 = `round(sedimented / candidate_total * 100)`（`candidate_total == 0` 时显示 `已沉淀 0/0`，百分比记为 0）
- 响应 `{items, has_more, next_offset}`，`has_more=false` 时 `next_offset=null`
- 按天纠错记录使用 `GET /api/v1/corrections?from&to&limit&before`（`limit ≤ 100`）分页；前端按天折叠区首次展开加载第一页，显示「已加载 x/N 条」（`N` 取 `days[].correction_count`），有下一页时通过 `before=next_cursor` 提供「加载更多」，重新生成/数据变化后重置按天缓存

**周期复盘 LLM 调用**

- 提示词任务：生成使用 `TASK: PERIOD_REVIEW`（输出 `overview/issues/suggestions` 单 JSON），分块合并使用 `TASK: PERIOD_REVIEW_MERGE`（按 `pattern_key` 合并、`count` 求和、每 issue 最多 3 条示例）
- 分块阈值：周期内纠错 `<= 60` 条单次调用；`> 60` 条先按本地自然日分组，再按每块 60 条切分，逐块生成部分摘要，最后调用一次合并提示词得到最终摘要
- 所有调用使用 `json_mode=True`、`thinking=False`、`reasoning_effort="low"`；返回 JSON 用 `PeriodReviewSummary` 校验，非法/重复 `pattern_key` 整体失败并 rollback（不落库、不改旧缓存）
- `LLM_MODE=mock` 为 `TASK: PERIOD_REVIEW` / `TASK: PERIOD_REVIEW_MERGE` 提供确定性 Mock 响应，支持端到端与后端测试

**知识点接口**

| 接口 | 说明 |
|------|------|
| `GET /api/v1/knowledge-points?limit&offset&q` | 规则卡列表（`q` 匹配 `title` / `rule`），返回 `{items, total}` |
| `GET /api/v1/knowledge-points/{id}` | 单张规则卡（含 `example`）；他人卡片返回 404 |
| `GET /api/v1/knowledge-points/{id}/mistakes?limit&offset` | 该卡的错题实例，按 `created_at DESC, id DESC` 分页 |

### 4.4 上下文策略

- 单条纠错不携带历史对话，每次请求只提交当前 `content`（≤2000 字符）
- 历史记录完整保存在 `corrections`，前端按天分组、每页 10 条向上加载
- `CONTEXT_LIMIT` / `CORRECTION_STYLE` 为遗留配置项，当前纠错链路未使用

## 五、顶层接口约定

### 5.1 风格

- REST，前缀 `/api/v1`
- 请求/响应均 JSON（`Content-Type: application/json`）
- 鉴权：`Authorization: Bearer <token>`（除 `/auth/login` 外均需鉴权）
- 未鉴权/令牌失效返回 `401`

### 5.2 统一错误响应

```json
{
  "code": "AUTH_INVALID_CREDENTIALS",
  "message": "用户名或密码错误",
  "details": {}
}
```

| HTTP | 常见场景 |
|------|----------|
| 400 | 请求参数校验失败 |
| 401 | 未登录 / 令牌失效 |
| 404 | 资源不存在 |
| 409 | 资源冲突（如周期复盘正在生成 `REVIEW_IN_PROGRESS`） |
| 429 | 限流（LLM 成本控制预留） |
| 500 | 服务异常 |
| 502 | LLM 返回无效（非流式接口，如复盘生成校验失败） |
| 503 | 服务降级/不可用（如 db 异常时的健康检查、LLM 未配置） |
| 504 | LLM 调用超时（非流式接口，如复盘生成） |

> 流式接口（纠错 / Coach）在响应建立后不再改变 HTTP 状态，失败以 SSE `error` 事件返回（见 §6.3）。

**健康检查**：`GET /api/v1/health`（**无需鉴权**）

- 200：`{ "status": "ok", "db": "connected" }`
- 503：`{ "status": "degraded", "db": "unavailable" }`（db 连接异常）

### 5.3 版本化契约

- 纠错报告结构与错误分类为版本化契约，变更需联动前端解析
- 接口向后兼容变更记录于各功能文档

## 六、顶层 AI 接入契约

### 6.1 接入方式

- OpenAI 兼容 Chat Completions API（`LLM_BASE_URL` / `LLM_API_KEY` / `LLM_MODEL`）
- **流式**（SSE）：`/api/v1/correction/stream` 与 `/api/v1/coach/stream` 均以 `text/event-stream` 输出，代理需关闭缓冲（见 §7.1）
- `LLM_MODE=mock` 时返回确定性 Mock 响应，供测试与演示；`""` 走真实调用
- 思考模式由 `LLM_THINKING_PARAM`（参数名）与 `LLM_THINKING_ALWAYS_ON`（仅思考模型必须固定开启）控制

### 6.2 结构化输出

- 纠错与复盘均要求模型输出 JSON，后端用 Pydantic 校验；校验失败不落库
- 流式链路使用增量 JSON 解析，只把已闭合的字段转成事件，避免半截字符串上屏
- 纠错提示词只定义 `errors` + `rewrites`；复盘提示词负责归并同类问题、生成知识点候选
- 周期复盘提示词任务：`TASK: PERIOD_REVIEW`（≤60 条纠错单次生成，>60 条按本地自然日分块，每块 60 条）与 `TASK: PERIOD_REVIEW_MERGE`（合并部分摘要），输出结构与校验细节见 §4.3

### 6.3 SSE 事件契约

| 事件 | 载荷 | 说明 |
|------|------|------|
| `reasoning` | `{text}` | 思考片段（模型思考开启时） |
| `report_start` | `{schema_version, mode}` | 报告开始 |
| `error_added` | `{index, severity, fragment, type, reason, fix}` | 新增一条错误 |
| `rewrite_ready` | `{id, text, note?}` | 某个改写变体完成 |
| `done` | `{report, correction_id}` | 成功结束，已落库；`correction_id` 可为 null |
| `error` | `{code, message}` | `CORRECTION_STREAM_TIMEOUT` / `CORRECTION_BUFFER_LIMIT` / `CORRECTION_STREAM_FAILED` |

- 错误以事件形式返回，不再使用 HTTP 502/504；流中断时不写库
- 响应头包含 `X-Accel-Buffering: no`，两跳 nginx 均需 `proxy_buffering off`

## 七、部署与运维

### 7.1 Docker Compose 拓扑

| 服务 | 镜像 | 端口 | 依赖 |
|------|------|------|------|
| `db` | postgres:15-alpine | 5432（内部） | — |
| `api` | backend Dockerfile | 8000（内部） | db |
| `web` | nginx（托管 SPA + 反代） | `127.0.0.1:${WEB_PORT:-8080}` → 80 | api |

**nginx 配置要点**：

- `location / { try_files $uri /index.html; }` —— SPA 客户端路由回退，刷新深链不 404
- `location /api/ { proxy_pass http://api:8000; }` —— 反代后端 API（同源，无需 CORS）

> **开发环境（本地 Vite dev server）**：本地开发前端直连 `http://localhost:8000`（跨源），需 FastAPI 启用 CORS 中间件，仅放行开发源（如 `http://localhost:5173`）；生产经 nginx 同源反代，无需 CORS。

> **生产环境（阿里云 ECS）**：采用 `deploy/docker-compose.prod.yml`（自包含：db/api/web），
> 80/443 由宿主 nginx 提供，按域名一份 `/etc/nginx/conf.d/<domain>.conf` 转发到
> `127.0.0.1:8080`（`web` 只绑定回环地址）；`web` 容器内 nginx 再把 `/api/` 反代到 `api:8000`。
> db/api 不对公网暴露端口，一台服务器可并行部署多个应用。完整部署说明见 [`deploy/README.md`](../../deploy/README.md)。

### 7.2 环境变量清单

> 完整定义见 `backend/app/core/config.py`；生产注入由 `deploy/docker-compose.prod.yml` + 服务器 `.env` 完成。

| 变量 | 用途 | 默认值 |
|------|------|--------|
| `DATABASE_URL` | PostgreSQL 连接串 | `postgresql+asyncpg://echo:echo@localhost:5432/echo` |
| `CORS_ORIGINS` | 允许的前端源（逗号分隔，本地开发用） | `http://localhost:5173` |
| `LLM_BASE_URL` / `LLM_API_KEY` / `LLM_MODEL` | LLM 服务地址、密钥、模型名 | 空（真实调用需配置） |
| `LLM_MODE` | `""`=真实调用；`mock`=确定性 Mock（测试/演示） | `""` |
| `LLM_THINKING_PARAM` | 思考参数名（`chat_template_kwargs` / `enable_thinking` / `thinking`） | `chat_template_kwargs` |
| `LLM_THINKING_ALWAYS_ON` | 仅思考模型（如 glm-5.3）必须固定开启 | `false` |
| `COACH_MVP_ENABLED` | Coach 流式端点开关 | `false`（生产 `.env` 置 `true`） |
| `CONTEXT_LIMIT` | 遗留配置，当前纠错链路未使用 | `40` |
| `SESSION_TTL_DAYS` | 会话有效期（天） | 30 |
| `CORRECTION_STYLE` | 遗留配置，当前未使用 | `casual` |
| `SEED_USERNAME` / `SEED_PASSWORD` | MVP 内置种子账号（幂等创建） | `shawn` / `shawn!QAZ1qaz` |
| `WEB_PORT` | 生产 compose：web 绑定的宿主回环端口 | `8080` |

### 7.3 日志与成本控制

> 当前 MVP 实现状态：

- **日志**：目前仅 FastAPI 默认访问日志 + uvicorn 日志，**尚未实现**结构化日志（请求 ID、耗时、token 用量）；属后期增强项
- **成本控制（已实现）**：纠错按单条提交、不携带历史上下文；复盘仅在用户手动触发时调用 LLM 并缓存结果；错误分类契约化（`{code,message,details}`）减少重复生成
- **限流（429）**：**未实现**，预留项

## 八、跨模块 Scenario 总览

> 单模块详细场景见各功能文档的场景矩阵。此处仅列**跨模块**/全链路场景。

| 场景 | 前置 | 触发 | 预期 | 关联 |
|------|------|------|------|------|
| 全链路：登录→纠错→历史 | 未登录 | 登录后提交英文，刷新页面查看历史 | 各步正常，记录持久化并按天分组 | AC-L-01 / AC-C-01 |
| 会话过期时提交纠错 | 会话已过期 | 提交英文 | 401 → **保留当前页面**，提示「会话已过期，请重新登录」，输入内容保留不丢失 | AC-L-08 / AC-C-08 |
| token 失效后刷新页面 | 令牌失效 | 刷新页面 | 重定向登录页，重新登录后历史仍在 | AC-L-08 / AC-C-11 |
| LLM 服务异常 | LLM 不可用 | 提交纠错 | SSE `error` 事件，前端提示重试，输入保留且不落库 | AC-C-08 / PRD §4.8 |
| 复盘缓存过期 | 当天已有复盘缓存 | 新增一条纠错后打开复盘页 | 展示缓存并提示「可能已过期」，不自动调用 LLM | 本文件 §4.3 |
| 账号数据隔离 | 多账号（后期） | 不同账号访问 | 数据按账号隔离（本期单账号，模型已预留 user_id） | PRD §3.2 |

## 九、系统级验证（冒烟）

> 功能级验证（API 契约 + UI 走查）见各功能文档「验证方式」章节。此处为**本地开发的系统级冒烟**，验证三服务编排与全链路连通。生产环境验证（宿主 nginx + db/api/web 三容器）见 [`deploy/README.md`](../../deploy/README.md) §二。

| # | 检查项 | 操作 | 预期 |
|---|--------|------|------|
| S-01 | 服务编排 | `docker compose up -d`（本地开发 compose） | db/api/web 三容器健康启动，web 映射 80 |
| S-02 | 数据库初始化 | 检查容器日志 | alembic 迁移成功，种子账号已创建 |
| S-03 | 健康检查 | `GET /api/v1/health` | 200，返回 db 连接状态 |
| S-04 | 静态资源 | 浏览器访问 `/` | 加载 SPA 登录页 |
| S-05 | 反代连通 | 浏览器访问 `/api/v1/health` | nginx 正确反代到 api 服务 |
| S-06 | 流式链路 | 纠错页提交一句英文 | SSE 事件逐条到达，完成后记录出现在历史中 |

> 验证顺序：S-01~S-06（系统就绪）→ 功能文档 API 验证 → 功能文档 UI 验证。纠错相关细节见 `02-Correction.md`。

---

**变更记录**

- V2.1 · 2026-12 · **周/月复盘技术设计同步**：§4.1/§2.2/§2.3 补充 `weekly_reviews` / `monthly_reviews` 与周期复盘链路；§4.3 新增周期表字段与唯一约束、时间归一化与本地零点边界、快照过期规则（`source_last_at` / `source_max_correction_id`，`generated_at` 仅成功生成更新）、周期接口与错误码（`INVALID_PERIOD` / `REVIEW_EMPTY` / `REVIEW_IN_PROGRESS` / `REVIEW_CANDIDATE_INVALID`）、历史状态与进度口径、候选字段（`knowledge_exists` / `review_action` / 稳定 `pattern_key`）、LLM 任务与 60 条分块阈值/事务回滚/advisory lock；补充行锁串行化与生成期间候选合并、候选记录单事务边界（示范句提交后独立生成）、例句 `correction_id` 回传校验与重复句回退映射、按天纠错游标分页、历史列表排除未来周期；明确 `daily_reviews` 与日复盘接口遗留保留；§5.2 增加 409；§6.2 补充周期复盘提示词任务；迁移 `i0d1e2f3a4b5`

- V2.0 · 2026-12 · **与实现对齐**：删除 `session_conversations` / `messages` / `correction_reports` / 笔记模型，改为 `corrections` + 复盘三表；纠错改为 SSE 流式并新增事件契约（§6.3）；模块/请求链路/项目结构按当前代码重写；环境变量清单移除 `LLM_TEMPERATURE`、`LLM_ENABLE_THINKING`，补 `LLM_THINKING_*`、`COACH_MVP_ENABLED`、`WEB_PORT`；部署拓扑改为宿主 nginx + 回环端口

- V1.2 · 2026-08 · **记笔记保存异步化**：§4.4 记笔记路由契约把 `POST /notes/save` 改为同步返回 `202 {accepted:true}` + 后台异步执行（BackgroundTasks + 独立 session，LLM 失败记日志静默丢弃；同步 02-Correction V0.6 / Correction PRD V2.9 / Overview V2.13）

- V1.1 · 2026-08 · **记笔记（F-02）契约补充**：§2.2 模块职责更新（web 新增笔记列表页/AppLayout sidebar、api 新增笔记路由、db 新增 notes/note_cases、llm 新增规则归纳）；§4.1 实体总览新增 `notes`/`note_cases`；新增 §4.4 笔记数据模型与 `/api/v1/notes` 路由契约（save 保存去重、list/detail/delete、全局规则跨用户共享 + 个人案例隔离）

- V1.0 · 2026-08 · §7.1 `db` 镜像 postgres:16 → postgres:15-alpine（与开发/生产 compose 一致）；§7.2 环境变量清单补全（LLM_MODE/TEMPERATURE/ENABLE_THINKING、CORS_ORIGINS、CORRECTION_STYLE、SEED_USERNAME/PASSWORD）；§7.3 标注结构化日志与限流为未实现规划项；§九 明确为本地开发冒烟视角，生产验证指向 deploy/README

- V0.9 · 2026-08 · §4.2.1 correction_reports.structure 示例补充「学到的规则」字段（learnings，同步 Correction V2.6 / 技术设计 02-Correction V0.3）

- V0.8 · 2026-08 · §5.2 补充 502/504 错误码（LLM 返回无效/超时，纠错功能使用）；§7.2 `CONTEXT_LIMIT` 默认值定为 40；§〇 功能文档指针更新（02-Correction 已完成）
- V0.7 · 2026-08 · §7.1 补充开发环境 CORS 说明（本地 Vite 直连 api 跨源需 FastAPI CORS 中间件；生产 nginx 同源无需）
- V0.6 · 2026-08 · 登录会话改回 DB 存储（`sessions` 表，服务重启/多 worker 不失效）；§6 意图判定细节收敛至 02-Correction；新增 health 契约与 nginx SPA 回退要点；删除 S-06 及「服务重启失效」场景（纠错/追问验证移出本总览）
- V0.5 · 2026-08 · 新增 §九 系统级验证（冒烟 S-01~S-06），明确「系统就绪→API→UI」验证顺序
- V0.4 · 2026-08 · `users` 实体注明字段（含 `status` 状态），与 Login V0.3 对齐
- V0.3 · 2026-08 · §4.2 新增对话示例（`session_conversations`/`messages`/`correction_reports` 关系图）与登录会话对比说明，消除命名歧义
- V0.2 · 2026-08 · 登录会话改为服务端内存存储（`sessions` 不落 DB）；会话过期提交纠错改为保留页面提示重登
- V0.1 · 2026-08 · 初稿：技术选型（React+FastAPI+PostgreSQL+OpenAI 兼容+Docker Compose）、项目结构、顶层数据/接口/AI 契约、部署与跨模块 Scenario

*本文档将随系统演进持续更新。*
