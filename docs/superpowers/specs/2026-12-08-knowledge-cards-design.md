# 知识卡展示设计（主从结构 + 单按钮记录）

日期：2026-12-08

## 目标

- 复盘页从「加入知识库 / 加入错题集 / 忽略」三个动作收敛为**一个「记录错误」按钮**
- 数据结构改为**主从**：规则卡（主）+ 错题实例（从）
- 新增**知识库页面**，只做展示与回顾；练习、错题集页面暂不做
- 次数改为可校验的派生值：**不同纠错条数**

## 非目标

- 不做错题集页面（页面形态待定）
- 不做练习功能（题型、出题、判分后续单独设计）
- 不做规则合并/手工编辑（只记录自动归并的结果）
- 不做跨用户共享（规则仍按 `user_id` 隔离）

## 概念

| 层 | 表 | 一条代表什么 |
|----|----|--------------|
| 主 | `knowledge_points` | 一条可复习的**规则**（跨天去重） |
| 从 | `mistakes` | 一条**错题实例**（某次纠错里的一个错误片段） |

「错题集」未来只是从表的一种视图/练习池，不新增表。

## 数据模型变更

### `knowledge_points`

保留：`id` / `user_id` / `pattern_key` / `title` / `rule` / `error_type` / `first_seen_at` / `last_seen_at` / `created_at` / `updated_at`

删除：`examples`（JSONB）

新增 `example`（JSONB，可空）：AI 示范句，结构 `{text, note}`；仅在**新建规则**时生成一次，之后固定不变。生成失败留空，不阻塞记录。

计数与时间字段（写入时维护，列表直接读，不聚合）：
- `occurrence_count`：不同纠错条数
- `instance_count`：实例行数
- `first_seen_at` / `last_seen_at`：由实例时间维护，写入时更新

### `mistakes`

- `knowledge_point_id` 改为 **NOT NULL**（FK → `knowledge_points.id`，CASCADE）
- 唯一约束 `(knowledge_point_id, correction_id, fragment)`，防重复记录
- `correction_id` 保持可空（纠错记录删除时 SET NULL）
- 字段沿用：`source_text` / `fragment` / `fix` / `reason` / `error_type`

### 次数定义与维护

```
occurrence_count = COUNT(DISTINCT correction_id)   -- 「有 N 条句子犯了这个规则」
instance_count   = COUNT(*)                        -- 「共 N 条例句」
first_seen_at    = MIN(示例 created_at)
last_seen_at     = 最近一次记录时间
```

**存字段、写入时更新**（列表查询不聚合）：

| 时机 | 更新 |
|------|------|
| 记录错误，新增 K 条例句（K 条属于 J 条此前未统计过的纠错） | `instance_count += K`；`occurrence_count += J`；`last_seen_at = now()`；`first_seen_at = LEAST(旧值, 最早新实例时间)` |
| 记录重复内容（唯一约束冲突，全部跳过） | 不变 |
| 删除实例（本期无入口，迁移/手工维护时） | 按子表 `COUNT(*)` / `COUNT(DISTINCT correction_id)` 重算 |

- 判定 `J` 时先查该 `knowledge_point_id` 下已存在的 `correction_id` 集合，避免同一句里多个片段重复计数
- 存储值可能与子表漂移（尤其删改），因此迁移末尾与后续维护脚本都要重算一次；测试里用「重算值 = 存储值」做断言

## 迁移（单条 revision）

1. 从 `knowledge_points.examples` 逐条回填 `mistakes`：`source_text` / `fragment` / `fix` / `correction_id`（`note` 丢弃）
2. 回填 `reason`：按 `correction_id + fragment` 到 `corrections.report->errors` 里找对应 `reason`，找不到留空
3. `knowledge_point_id IS NULL` 的历史行删除（无法归属规则）
4. `ALTER mistakes.knowledge_point_id SET NOT NULL`
5. 建唯一索引 `(knowledge_point_id, correction_id, fragment)`
6. `DROP knowledge_points.examples`
7. 按回填后的子表重算每张卡的 `occurrence_count` / `instance_count` / `first_seen_at` / `last_seen_at`

## 写入路径

复盘候选卡片改为两个动作：`记录` / `忽略`。

`record` 逻辑：

```
upsert knowledge_points by (user_id, pattern_key)
  ├─ 不存在：创建（title / rule / error_type）
  └─ 存在：更新 title / rule（以最新为准）
对候选的每条 example：
  INSERT mistakes (knowledge_point_id, correction_id, source_text, fragment, fix, reason, error_type)
  ON CONFLICT (knowledge_point_id, correction_id, fragment) DO NOTHING
统计实际插入行数 K 与新出现的 correction_id 数 J
更新规则：instance_count += K, occurrence_count += J,
          first_seen_at = LEAST(旧值, 最早新实例时间), last_seen_at = now()
```

- 新建规则时调用一次 LLM 生成示范句，写入 `knowledge_points.example`；规则已存在则沿用旧例句
- 示范句内容：「一句正确示范 + 一句它如何体现这条规则」，用中文解释，英文句子本身不加中文
- 候选 `status` 简化为 `recorded` / `ignored`（不再有 `existing` / `added` / `mistakes`）
- 已记录过的候选再次生成复盘时显示「已记录 · 本次新增 N 条例句」
- `ReviewIssue.count` 仅用于 issues 排序，不再写入卡片

## 读取接口

### `GET /api/v1/knowledge-points`

| 参数 | 说明 |
|------|------|
| `limit` / `offset` | 默认 20，最大 100 |
| `q` | 可选，按 `title` / `rule` 模糊匹配 |

响应：

```json
{
  "items": [
    {
      "id": "...",
      "pattern_key": "tense:past-time-base-verb",
      "title": "过去时间要用过去式",
      "rule": "出现 yesterday 等过去时间词时，谓语用过去式。",
      "error_type": "时态错误",
      "occurrence_count": 12,
      "instance_count": 15,
      "first_seen_at": "2026-11-20T...",
      "last_seen_at": "2026-12-08T..."
    }
  ],
  "total": 23
}
```

**排序：按知识点更新时间倒序**，即 `last_seen_at DESC, id DESC`。

- 「更新」的定义：每当「记录错误」为某张卡片追加实例（或更新规则文案），就把 `last_seen_at` 刷新为当前时间
- 因此列表最上面永远是**最近又犯了/刚记录**的规则，符合「先看最新错误」的使用习惯
- 同一时间戳（同一批记录）用 `id DESC` 兜底，保证分页稳定

### `GET /api/v1/knowledge-points/{id}`

返回卡片本身（规则 + `example` + 存储的计数与时间），不带实例列表。

### `GET /api/v1/knowledge-points/{id}/mistakes`

进入详情时自动请求第一页（`limit` 默认 10、`offset`），倒序分页；底部「加载更多」续取。实例字段：`source_text` / `fragment` / `fix` / `reason` / `correction_id` / `created_at`。

均需登录，且只能访问自己的卡片（404 而非 403）。

## 前端

**一个页面 + URL 参数驱动**：`/knowledge` 显示列表，`/knowledge?id=<id>` 显示详情（桌面/手机同一套路由）。

- 桌面与手机都采用「规则列表 → 详情」，不再有左右两栏
- 列表项：

```
规则名称（title）                        [error_type]
错误记录 12 条 · 最近 2 小时前
```

- 详情头部与列表一致：规则名称 + 类型标签 + 「错误记录 N 条 · 最近 …」
- 详情内容顺序：规则说明 → AI 示范（`example` 为空则不渲染）→ 错题例句 → 「加载更多」
- 进入详情自动请求实例第一页（10 条），底部「加载更多（还有 N 条）」
- 返回：清掉 `id` 参数（`replace: false`，浏览器返回键可用），保留搜索词、已加载列表与滚动位置
- 时间格式：`最近 35 分钟前` / `最近 2 小时前` / `最近 3 天前`，超过 30 天显示日期
- 空态：「还没有记录的错误，去复盘页记录一条」

## 影响面

- 复盘页：去掉「加入错题集」按钮与相关状态样式
- `apply_candidate` 服务重写为 `record` / `ignore`
- 迁移后删除 `knowledge_points.examples` 的读写
- 现有 `mistakes` 的接口/页面本就不存在，无兼容负担

## 测试

- 迁移：回填数量与 `examples` 条数一致；`knowledge_point_id` 非空；唯一约束生效
- 记录：新规则创建、已有规则追加、重复记录不新增（计数不变）、同一句多片段只计一次 `occurrence_count`、存储值与子表重算值一致
- 接口：卡片列表不返回实例；实例接口分页倒序
- 读：排序、分页、`q` 过滤、越权 404、`example` 返回
- E2E：复盘记录 → 知识库出现卡片 → 实例展开 → 重复记录不重复

## 生成校验

- 示范句必须包含规则中的目标结构；后端只校验 JSON 结构与非空，不校验语义
- LLM 调用失败/超时：`example = null`，日志记录，记录动作仍成功
- 同一 `pattern_key` 再次记录不重新生成，避免例句随练习漂移

## 待定（后续单独设计）

- 错题集页面是全部实例，还是筛选子集
- 练习题型的生成与判分
- 规则 `pattern_key` 不稳定时的合并手段
