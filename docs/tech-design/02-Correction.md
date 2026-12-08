# 纠错功能详细设计文档（02-Correction）

**所属**：地道英语纠错 · 智能笔记本 | **版本**：V1.0 | **状态**：草稿 | **日期**：2026年12月
**对应 PRD**：`PRD/pages/02-Correction.md`、`PRD/Overview.md` §1.1
**依赖**：`00-Architecture.md`（顶层契约：接口风格、错误格式、鉴权、数据契约、SSE 事件契约、LLM 接入契约）

> 本文档为纠错功能的**详细技术设计**（LLM 层、数据模型、API 契约、前端行为、验证方式）。顶层约定不重复定义，统一引用 `00-Architecture.md`。

## 〇、功能概述

- **目标**：提交一条英文，流式获得「错误分析 + 三种改写」；成功后持久化，历史可回溯
- **入口**：登录后默认落地页 `/correction/stream`
- **形态**：**单条纠错**（无对话上下文、无追问、无笔记模块）；历史在页面下方按天分组展示
- **不做**：意图判定、追问、学习规则（learnings）生成、自动复盘

## 一、LLM 层

### 1.1 调用方式

- 接口：OpenAI 兼容 Chat Completions，`stream=True`
- 提示词：`app/prompts/coach_prompt.py` 的 `COACH_SYSTEM_PROMPT`（只定义纠错职责，输出 `errors` + `rewrites`）
- 消息：`system = COACH_SYSTEM_PROMPT`，`user = 用户原文`；不携带历史
- 参数：`json_mode`、低温度；思考模式由 `LLM_THINKING_PARAM` + `LLM_THINKING_ALWAYS_ON` 决定（仅思考模型固定开启）
- `LLM_MODE=mock` 时 `LLMClient` 返回确定性 Mock 流，供测试与演示

### 1.2 输出契约

模型输出一个 JSON 对象：

```json
{
  "errors": [
    {
      "severity": "Critical | Major | Minor",
      "fragment": "原文片段",
      "type": "错误类型",
      "reason": "中文解释",
      "fix": "修正片段"
    }
  ],
  "rewrites": {
    "formal":  {"text": "正式表达", "note": "可选"},
    "casual":  {"text": "日常表达", "note": "可选"},
    "minimal": {"text": "最小修正", "note": "可选"}
  }
}
```

- 无错误时 `errors: []`，三种改写仍需返回
- 不返回 `mode` / `has_errors` / `learnings`；`mode` 由服务端补为 `correct`，`has_errors` 由 `errors` 是否为空推导

### 1.3 流式解析与容错

- 用 `app/services/partial_json.py` 增量解析未闭合 JSON，只把**已闭合**字段转成事件，避免半截字符串上屏
- `app/services/coach_events.py` 做幂等差分：同一份数据多次 feed 只发新增条目
- 超时 `STREAM_TIMEOUT_SECONDS = 300`；累计输出超过 `MAX_BUFFER_CHARS = 200_000` 中止
- 流结束仍未通过 Pydantic 校验：`done` 带 `report: null` + `raw` 片段，前端提示重试
- 校验失败、超时、客户端断开：**不写库**

## 二、数据模型

### 2.1 `corrections`

| 字段 | 类型 | 说明 |
|------|------|------|
| `id` | UUID | 主键 |
| `user_id` | UUID FK → `users.id`（CASCADE） | 按账号隔离 |
| `mode` | varchar(32) | 固定 `correction` |
| `source_text` | text | 提交原文 |
| `report` | JSONB | 见 §2.2 |
| `schema_version` | int | 当前 `1` |
| `duration_ms` | int nullable | LLM 耗时 |
| `model` | varchar(128) nullable | 预留，当前为 null |
| `created_at` | timestamptz | 默认 `now()` |

索引：`(user_id, created_at DESC, id DESC)`（迁移 `d4e5f6a7b8c9`），支撑 keyset 分页。

### 2.2 存档结构

写入前由 `storage_report()` 规范化：`rewrites` 从对象转成数组，保留展示顺序 `formal → casual → minimal`，`note` 为空时省略。

```json
{
  "schema_version": 1,
  "errors": [{"severity": "Major", "fragment": "go", "type": "时态", "reason": "...", "fix": "went"}],
  "rewrites": [
    {"id": "formal", "text": "..."},
    {"id": "casual", "text": "..."},
    {"id": "minimal", "text": "..."}
  ]
}
```

## 三、API 契约

> 均需 `Authorization: Bearer <token>`（见 `01-Login.md`）。前缀 `/api/v1`。

### 3.1 `POST /correction/stream`

请求：

```json
{ "content": "Yesterday I go to school.", "mode": "correction" }
```

- `content`：1–2000 字符；`mode`：当前仅接受 `correction`（预留扩展）
- 响应：`Content-Type: text/event-stream`，另有 `Cache-Control: no-cache`、`X-Accel-Buffering: no`
- 事件见 `00-Architecture.md` §6.3；`done` 的 `correction_id` 在已登录且成功落库时非空

失败示例（HTTP 已建立后）：

```
event: error
data: {"code":"CORRECTION_STREAM_FAILED","message":"AI 服务暂时不可用，请重试"}
```

未登录时在建立流之前返回 `401`。

### 3.2 `GET /corrections`

| 参数 | 说明 |
|------|------|
| `limit` | 1–100，默认 10 |
| `before` | keyset 游标（base64 of `created_at.isoformat()\|id`），取更早记录 |
| `from` / `to` | ISO 时间区间，`from` 含、`to` 不含，用于复盘页按天取数 |

响应：

```json
{
  "corrections": [
    {
      "id": "...",
      "mode": "correction",
      "source_text": "...",
      "report": {"schema_version": 1, "errors": [], "rewrites": []},
      "schema_version": 1,
      "duration_ms": 1234,
      "model": null,
      "created_at": "2026-12-08T10:00:00Z"
    }
  ],
  "next_cursor": "…",
  "has_more": true
}
```

按 `created_at DESC, id DESC` 排序；`has_more` / `next_cursor` 用于「向上加载更早」。

## 四、前端

### 4.1 页面结构（`web/src/pages/CorrectionStreamPage.tsx`）

```
CorrectionStreamPage
├── 输入区 Composer        textarea + 发送按钮；Enter 发送、Shift+Enter 换行；≤2000 字
├── 进行中卡片
│   ├── 思考面板            reasoning 事件累积；出现第一条 error 后自动收起
│   ├── 错误列表            按 error_added 逐条出现（severity 配色）
│   └── 改写区              按 rewrite_ready 出现，正式/日常/最小修正
└── 历史区                  按天分组，最新在底部；滚动到顶部加载更早 10 条
```

- 计时器：进行中显示「已用时 X.Xs」，完成后显示总耗时
- 乐观渲染：提交时先插入骨架卡片，事件到达后填充
- 自动滚底：用户停留在底部时跟随新内容；手动上滚后不再强制
- 加载更早：保持滚动位置（记录 `scrollHeight` 差值回填）
- 组件卸载/离开页面时 `AbortController.abort()`，服务端检测断开后停止生成且不落库

### 4.2 空态与错误

| 状态 | 表现 |
|------|------|
| 未提交 | 展示输入区 + 已有历史 |
| 提交中 | 骨架卡片 + 计时 + 思考内容 |
| 成功 | 错误/改写填充，记录出现在历史底部 |
| `error` 事件 | 卡片内提示错误并提供重试，输入内容保留 |
| 历史加载失败 | 底部提示「历史加载失败」，不影响新提交 |
| 401 | 提示会话过期，跳转登录，输入内容保留 |

## 五、验证方式

### 5.1 后端

| 测试 | 覆盖 |
|------|------|
| `tests/test_correction_stream.py` | 事件顺序、Mock 流、错误分支、断开不落库 |
| `tests/test_correction_persistence.py` | 成功落库、失败不落库、report 结构 |
| `tests/test_partial_json.py` / `test_coach_events.py` | 增量解析、幂等差分 |
| `tests/test_corrections_api.py` | 分页游标、`from`/`to` 区间、账号隔离 |
| `tests/test_llm_client.py` | 请求构造、思考参数、Mock 响应 |

运行：`cd backend && .venv/bin/pytest -q`

### 5.2 前端 E2E

`web/tests/e2e/correction-stream.spec.ts`：提交后出现错误与改写、取消/重试、历史向上加载、按天分组。

运行：`cd web && npx playwright test --workers=1`（后端以 `LLM_MODE=mock` 启动）

## 六、场景矩阵

| # | 前置 | 操作 | 预期 |
|---|------|------|------|
| C-01 | 已登录 | 提交含错英文 | 错误逐条出现，三种改写完整，历史新增一条 |
| C-02 | 已登录 | 提交无错英文 | `errors: []`，三种改写仍出现，记录入库 |
| C-03 | 已登录 | 提交纯中文 | 按纠错报告返回（可能提示用英文），不报错 |
| C-04 | 已登录 | 空内容 / 超 2000 字 | 前端阻止发送；接口返回 400 |
| C-05 | 未登录 | 直接调用接口 | 401，前端跳登录 |
| C-06 | 已登录 | 生成中离开页面 | 请求中断，服务端停止生成，不落库 |
| C-07 | 已有 10 条以上 | 滚动到顶部 | 追加更早 10 条，滚动位置不跳 |
| C-08 | LLM 返回非法 JSON | 提交 | `done` 带 `report: null`，提示重试，不落库 |
| C-09 | LLM 超时（>300s） | 提交 | `error: CORRECTION_STREAM_TIMEOUT`，不落库 |
| C-10 | 已登录 | 提交后刷新页面 | 新记录出现在历史中（读库） |

## 七、已知约束

- 单条纠错不参考历史，相同错误重复出现时由复盘环节归并
- 历史记录不提供编辑/删除接口
- 流式接口在响应建立后只能用 SSE `error` 事件报错，HTTP 状态固定 200

---

**变更记录**

- V1.0 · 2026-12 · **与实现对齐重写**：改为单条纠错 + SSE 流式（`/correction/stream`）；数据模型改为 `corrections`（JSONB 报告）；新增 keyset 分页与 `from`/`to` 区间；删除追问、意图判定、learnings、笔记相关章节；前端行为按 `CorrectionStreamPage` 现状重写
