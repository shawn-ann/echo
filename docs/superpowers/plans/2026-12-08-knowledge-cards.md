# 知识卡展示 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 把「知识库 / 错题集」两个动作收敛为一个「记录错误」，用主从结构（规则卡 + 错题实例）沉淀错误，并新增只读的知识库展示页。

**Architecture:** `knowledge_points` 存规则与冗余计数，`mistakes` 存每次记录的错误片段实例；写入时增量维护计数，列表直接读字段，实例列表按需分页查询。

**Tech Stack:** FastAPI + SQLAlchemy(async) + Alembic、React 19 + TypeScript、pytest、Playwright

**Spec:** `docs/superpowers/specs/2026-12-08-knowledge-cards-design.md`

## Global Constraints

- 统计口径：只统计**用户记录过**的实例；`occurrence_count = COUNT(DISTINCT correction_id)`，`instance_count = COUNT(*)`。
- 列表排序固定 `last_seen_at DESC, id DESC`；详情实例固定 `created_at DESC, id DESC`。
- 记录是唯一写入口，动作只有 `record` / `ignore`；不再有「加入知识库 / 加入错题集」。
- 卡片列表不返回实例；实例走独立接口懒加载。
- 所有接口按 `user_id` 隔离，访问他人卡片返回 404。
- 中文文案，提交信息 `type(scope): 中文描述`。

## Review Focus

- 同一句里同一规则错两次：`instance_count` 加 2，`occurrence_count` 只加 1。
- 重复点「记录」：不产生新行，两个计数都不变。
- 迁移回填：`examples` 里的例句一条不丢（除 `correction_id` 为空仍保留），删掉无法归属规则的旧 `mistakes` 行。
- 列表排序依赖存储的 `last_seen_at`，不是子表聚合：记录后旧卡片必须被顶到最前。
- 懒加载实例接口不能返回其他用户的句子（越权 404 / 空）。

---

### Task 1: 迁移到主从结构

**Files:**
- Modify: `backend/app/models/review.py`
- Create: `backend/alembic/versions/f7a8b9c0d1e2_knowledge_cards_master_detail.py`
- Test: 迁移校验脚本（见 Step 5，不写 pytest）

**Interfaces:**
- Produces: `knowledge_points.instance_count: int`（NOT NULL，默认 0）；`knowledge_points.examples` 被删除；`mistakes.knowledge_point_id` NOT NULL；唯一索引 `uq_mistakes_kp_correction_fragment`。

- [ ] **Step 1: 模型加 `instance_count`**

`KnowledgePoint` 增加：

```python
instance_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
```

删除 `examples` 字段声明（保留 `occurrence_count`）。

- [ ] **Step 2: 写迁移（upgrade 按序）**

`revision = "f7a8b9c0d1e2"`，`down_revision = "e5f6a7b8c9d0"`。upgrade 顺序：

1. `op.add_column("knowledge_points", sa.Column("instance_count", sa.Integer(), nullable=False, server_default="0"))`
2. 建唯一索引（先建，回填时可 `ON CONFLICT DO NOTHING`）：
   `op.create_index("uq_mistakes_kp_correction_fragment", "mistakes", ["knowledge_point_id", "correction_id", "fragment"], unique=True)`
3. 从 `examples` 回填（`correction_id` 为空的也保留）：

```sql
INSERT INTO mistakes (id, user_id, correction_id, knowledge_point_id, error_type, source_text, fragment, fix, reason, created_at)
SELECT gen_random_uuid(), kp.user_id,
       NULLIF(e->>'correction_id', '')::uuid,
       kp.id, kp.error_type,
       COALESCE(e->>'source', ''), COALESCE(e->>'fragment', ''), COALESCE(e->>'fix', ''),
       COALESCE((
         SELECT err->>'reason'
         FROM corrections c, jsonb_array_elements(c.report->'errors') err
         WHERE c.id = NULLIF(e->>'correction_id', '')::uuid
           AND err->>'fragment' = COALESCE(e->>'fragment', '')
         LIMIT 1
       ), ''),
       now()
FROM knowledge_points kp, jsonb_array_elements(kp.examples) e
ON CONFLICT DO NOTHING;
```

4. 删除无归属的旧行：`DELETE FROM mistakes WHERE knowledge_point_id IS NULL`
5. `op.alter_column("mistakes", "knowledge_point_id", nullable=False)`
6. 重算计数与时间：

```sql
UPDATE knowledge_points kp
SET occurrence_count = s.occ, instance_count = s.inst,
    first_seen_at = s.first_at, last_seen_at = s.last_at
FROM (
  SELECT knowledge_point_id,
         COUNT(DISTINCT correction_id) AS occ,
         COUNT(*) AS inst,
         MIN(created_at) AS first_at,
         MAX(created_at) AS last_at
  FROM mistakes GROUP BY knowledge_point_id
) s
WHERE kp.id = s.knowledge_point_id;
```

7. `op.drop_column("knowledge_points", "examples")`
8. `op.create_index("ix_knowledge_points_user_last_seen", "knowledge_points", [sa.text("user_id"), sa.text("last_seen_at DESC")])`

downgrade：删两个索引 → 加回 `examples JSONB NOT NULL DEFAULT '[]'` → `knowledge_point_id` 改回 nullable → 删 `instance_count`（数据不回填，属已知限制）。

- [ ] **Step 3: 执行迁移**

Run: `cd backend && .venv/bin/alembic upgrade head`
Expected: 输出 `Running upgrade e5f6a7b8c9d0 -> f7a8b9c0d1e2`，无报错。

- [ ] **Step 4: 校验结构**

Run:

```bash
cd backend && .venv/bin/python - <<'PY'
import asyncio
from sqlalchemy import text
from app.db import engine

async def main():
    async with engine.connect() as conn:
        cols = (await conn.execute(text(
            "select column_name from information_schema.columns where table_name='knowledge_points'"
        ))).scalars().all()
        print(sorted(cols))
        nulls = (await conn.execute(text(
            "select count(*) from mistakes where knowledge_point_id is null"
        ))).scalar()
        drift = (await conn.execute(text("""
            select count(*) from knowledge_points kp
            left join (select knowledge_point_id, count(*) c from mistakes group by 1) s
              on s.knowledge_point_id = kp.id
            where kp.instance_count <> coalesce(s.c, 0)
        """))).scalar()
        print("null_kp:", nulls, "count_drift:", drift)

asyncio.run(main())
PY
```

Expected: `knowledge_points` 列包含 `instance_count` 且不含 `examples`；`null_kp: 0 count_drift: 0`。

- [ ] **Step 5: 提交**

```bash
git add backend/app/models/review.py backend/alembic/versions/f7a8b9c0d1e2_knowledge_cards_master_detail.py
git commit -m "feat(review): 知识卡改为规则+错题实例主从结构"
```

---

### Task 2: 记录/忽略逻辑（单按钮）

**Files:**
- Modify: `backend/app/services/review_service.py`
- Modify: `backend/app/schemas/review.py`
- Test: `backend/tests/test_review_record.py`

**Interfaces:**
- Produces: `apply_candidate(session, user_id, day, tz_name, index, action)`，`action ∈ {"record", "ignore"}`；`CandidateActionRequest.action` 正则改为 `^(record|ignore)$`。
- Produces: 卡片 `status ∈ {"pending", "existing", "recorded", "ignored"}`；`record` 后为 `recorded`，生成复盘时规则已存在为 `existing`。

- [ ] **Step 1: 写失败测试**

`backend/tests/test_review_record.py`：

```python
async def test_record_creates_card_and_instances():
    # 准备：一条纠错含两个错误片段，均属同一 pattern_key
    review = await generate_daily_review(session, user_id, TODAY, "Asia/Shanghai", FakeLLM(["go", "study"]))
    updated = await apply_candidate(session, user_id, TODAY, "Asia/Shanghai", 0, "record")
    kp = await get_card(session, user_id, "tense:past-time-base-verb")
    assert kp.instance_count == 2
    assert kp.occurrence_count == 1          # 同一句只算一次
    assert updated.summary["issues"][0]["status"] == "recorded"


async def test_record_is_idempotent():
    await apply_candidate(..., "record")
    await apply_candidate(..., "record")
    kp = await get_card(...)
    assert kp.instance_count == 2            # 没有重复行
    assert kp.occurrence_count == 1


async def test_record_appends_across_days_and_bumps_last_seen():
    # 第一天记录一条，第二天同 pattern 再记录一条
    assert kp.instance_count == 2
    assert kp.occurrence_count == 2
    assert kp.last_seen_at > kp.first_seen_at


async def test_ignore_marks_status_only():
    updated = await apply_candidate(..., "ignore")
    assert updated.summary["issues"][0]["status"] == "ignored"
    assert await count_cards(session, user_id) == 0
```

测试辅助：`FakeLLM` 在 `tests/test_review_service.py` 已有，抽到 `tests/review_helpers.py` 复用（`FakeReviewLLM`、`_add_correction`、`_user_id`）。

- [ ] **Step 2: 跑测试确认失败**

Run: `cd backend && .venv/bin/pytest tests/test_review_record.py -q`
Expected: FAIL（`apply_candidate` 不认 `record`，`get_card` 不存在）。

- [ ] **Step 3: 实现 record**

`apply_candidate` 的 `record` 分支：

```python
now = datetime.now(timezone.utc)
point = await session.scalar(select(KnowledgePoint).where(
    KnowledgePoint.user_id == user_id,
    KnowledgePoint.pattern_key == issue.pattern_key,
))
if point is None:
    point = KnowledgePoint(
        user_id=user_id, pattern_key=issue.pattern_key, title=issue.title,
        rule=issue.rule, error_type=issue.type,
        occurrence_count=0, instance_count=0,
        first_seen_at=now, last_seen_at=now,
    )
    session.add(point)
    await session.flush()
else:
    point.title = issue.title
    point.rule = issue.rule

existing_ids = set((await session.execute(
    select(Mistake.correction_id).where(Mistake.knowledge_point_id == point.id)
)).scalars())
reasons = await _reason_map(session, [e.correction_id for e in issue.examples if e.correction_id])
inserted = []
for example in issue.examples:
    stmt = pg_insert(Mistake).values(
        user_id=user_id, knowledge_point_id=point.id,
        correction_id=example.correction_id,
        error_type=issue.type,
        source_text=example.source,
        fragment=example.fragment,
        fix=example.fix,
        reason=reasons.get((example.correction_id, example.fragment), ""),
        created_at=now,
    ).on_conflict_do_nothing(
        index_elements=["knowledge_point_id", "correction_id", "fragment"]
    ).returning(Mistake.id)
    if (await session.execute(stmt)).scalar() is not None:
        inserted.append(example)

point.instance_count += len(inserted)
new_ids = {e.correction_id for e in inserted if e.correction_id and e.correction_id not in existing_ids}
point.occurrence_count += len(new_ids)
point.last_seen_at = now
if inserted:
    point.first_seen_at = min(point.first_seen_at, now)
issue.knowledge_point_id = point.id
issue.status = "recorded"
```

`_reason_map`：按 `correction_id` 批量查 `corrections`，把 `report->errors` 里 `fragment` 相同的 `reason` 建 `dict[(correction_id, fragment), str]`。

- [ ] **Step 4: 跑测试确认通过**

Run: `cd backend && .venv/bin/pytest tests/test_review_record.py tests/test_review_service.py -q`
Expected: 全部 PASS。

- [ ] **Step 5: 提交**

```bash
git add backend/app/services/review_service.py backend/app/schemas/review.py backend/tests/review_helpers.py backend/tests/test_review_record.py backend/tests/test_review_service.py
git commit -m "feat(review): 记录错误收敛为单按钮并维护规则计数"
```

---

### Task 3: 知识卡读取接口

**Files:**
- Create: `backend/app/routers/knowledge.py`
- Create: `backend/app/schemas/knowledge.py`
- Modify: `backend/app/main.py`
- Test: `backend/tests/test_knowledge_api.py`

**Interfaces:**
- Produces: `GET /api/v1/knowledge-points?limit=20&offset=0&q=` → `{items, total}`
- Produces: `GET /api/v1/knowledge-points/{id}` → 卡片
- Produces: `GET /api/v1/knowledge-points/{id}/mistakes?limit=20&offset=0` → `{items, total}`

- [ ] **Step 1: 写失败测试**

`test_knowledge_api.py` 覆盖：列表按 `last_seen_at DESC` 排序、`total` 正确、`q` 匹配 `title`/`rule`、分页不重叠、他人卡片 404、实例倒序且只含本卡。

```python
async def test_list_sorted_by_last_seen(client, seed_cards):
    response = await client.get("/api/v1/knowledge-points")
    titles = [item["title"] for item in response.json()["items"]]
    assert titles == ["最近记录的规则", "更早的规则"]

async def test_detail_404_for_other_user(client, other_user_card):
    response = await client.get(f"/api/v1/knowledge-points/{other_user_card.id}")
    assert response.status_code == 404
```

- [ ] **Step 2: 跑测试确认失败**

Run: `cd backend && .venv/bin/pytest tests/test_knowledge_api.py -q`
Expected: FAIL（404，路由不存在）。

- [ ] **Step 3: 实现 schema + router**

`schemas/knowledge.py`：

```python
class KnowledgePointOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    pattern_key: str
    title: str
    rule: str
    error_type: str
    occurrence_count: int
    instance_count: int
    first_seen_at: datetime
    last_seen_at: datetime

class KnowledgePointsResponse(BaseModel):
    items: list[KnowledgePointOut]
    total: int

class MistakeOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    source_text: str
    fragment: str
    fix: str
    reason: str
    correction_id: uuid.UUID | None
    created_at: datetime

class MistakesResponse(BaseModel):
    items: list[MistakeOut]
    total: int
```

`routers/knowledge.py`（prefix `/api/v1`）三个端点均 `Depends(get_current_user)`；列表 `order_by(KnowledgePoint.last_seen_at.desc(), KnowledgePoint.id.desc())`，`q` 用 `ilike(f"%{q}%")` 同时匹配 `title` / `rule`；`total` 用 `select(func.count())` 同条件；详情 `select(KnowledgePoint).where(id==, user_id==)`，找不到抛 `AppError(404, "KNOWLEDGE_POINT_NOT_FOUND", ...)`；实例按 `created_at.desc(), id.desc()`。

`main.py`：`from app.routers import ..., knowledge` 并 `app.include_router(knowledge.router)`。

- [ ] **Step 4: 跑测试确认通过**

Run: `cd backend && .venv/bin/pytest tests/test_knowledge_api.py -q`
Expected: 全部 PASS。

- [ ] **Step 5: 提交**

```bash
git add backend/app/routers/knowledge.py backend/app/schemas/knowledge.py backend/app/main.py backend/tests/test_knowledge_api.py
git commit -m "feat(knowledge): 新增知识卡列表、详情与实例接口"
```

---

### Task 4: 知识库页面

**Files:**
- Create: `web/src/api/knowledge.ts`
- Create: `web/src/pages/KnowledgePage.tsx`
- Modify: `web/src/App.tsx`
- Modify: `web/src/components/Sidebar.tsx`
- Modify: `web/src/components/AppLayout.tsx`

**Interfaces:**
- Consumes: Task 3 的三个接口。
- Produces: `/knowledge` 路由与侧边栏「知识库」入口；卡片列表 + 详情（懒加载实例）。

- [ ] **Step 1: 写 API 客户端**

`knowledge.ts` 定义 `KnowledgePoint`、`Mistake`、`fetchKnowledgePoints(limit, offset, q)`、`fetchKnowledgePoint(id)`、`fetchKnowledgePointMistakes(id, limit, offset)`，沿用 `http` 封装。

- [ ] **Step 2: 写页面**

`KnowledgePage.tsx`：

- 顶部：标题 + 搜索框（输入 300ms 防抖后带 `q` 重新请求）
- 列表：`title` / `error_type` 标签 / `{occurrence_count} 条句子` / `最近 {相对时间}`；点击选中卡片
- 详情面板：`rule` + 「查看错误列表」按钮；点击后请求实例并渲染 `source_text`（错误片段删除线、`fix` 绿色），底部「加载更多」
- 空态：「还没有记录的错误，去复盘页记录一条」
- 加载/错误状态沿用 ReviewPage 的写法

- [ ] **Step 3: 挂路由与导航**

`App.tsx` 加 `<Route path="/knowledge" element={<KnowledgePage />} />`；`Sidebar.tsx` 加 `{ to: '/knowledge', label: '知识库', icon: '📚' }`；`AppLayout.tsx` 标题映射加 `pathname.startsWith('/knowledge') ? '知识库'`。

- [ ] **Step 4: 构建与 lint**

Run: `cd web && source ~/.nvm/nvm.sh && nvm use 24 >/dev/null && npm run lint && npm run build`
Expected: lint 无新增 error，`tsc -b && vite build` 成功。

- [ ] **Step 5: 提交**

```bash
git add web/src/api/knowledge.ts web/src/pages/KnowledgePage.tsx web/src/App.tsx web/src/components/Sidebar.tsx web/src/components/AppLayout.tsx
git commit -m "feat(knowledge): 新增知识库展示页"
```

---

### Task 5: 复盘页改为单按钮

**Files:**
- Modify: `web/src/pages/ReviewPage.tsx`
- Modify: `web/src/api/review.ts`

**Interfaces:**
- Consumes: `updateReviewCandidate(..., action: 'record' | 'ignore')`
- Produces: 候选卡片只有「记录错误」与「忽略」；`recorded` 显示「✓ 已记录」，`existing` 显示「已在知识库 · 记录以补充例句」。

- [ ] **Step 1: 更新类型与调用**

`review.ts`：`ReviewIssue.status` 改为 `'pending' | 'existing' | 'recorded' | 'ignored'`，`updateReviewCandidate` 的 action 改为 `'record' | 'ignore'`。

- [ ] **Step 2: 改卡片动作区**

`KnowledgeCard` 组件：删除「加入错题集」按钮与 `mistakes` 分支；主按钮文案「记录错误」→ 调 `onAct('record')`；`recorded` / `existing` 时按钮替换为状态标签。

- [ ] **Step 3: 构建与 lint**

Run: `cd web && source ~/.nvm/nvm.sh && nvm use 24 >/dev/null && npm run lint && npm run build`
Expected: 通过。

- [ ] **Step 4: 提交**

```bash
git add web/src/pages/ReviewPage.tsx web/src/api/review.ts
git commit -m "feat(review): 复盘候选改为记录/忽略两个动作"
```

---

### Task 6: 端到端验证

**Files:**
- Create: `web/tests/e2e/knowledge.spec.ts`
- Modify: `web/tests/e2e/review.spec.ts`（如按钮文案断言）

**Interfaces:**
- Consumes: Task 1–5 全部改动。

- [ ] **Step 1: 写 E2E**

```ts
test('K-01 记录错误后知识库出现卡片并可查看实例', async ({ page }) => {
  // 纠错 → 复盘生成 → 点击「记录错误」
  await page.goto('/review')
  await page.getByRole('button', { name: '生成今日复盘' }).click()
  await page.getByRole('button', { name: '记录错误' }).first().click()
  await expect(page.getByText('已记录').first()).toBeVisible()

  await page.goto('/knowledge')
  await expect(page.getByText('模拟知识点').first()).toBeVisible()
  await page.getByText('模拟知识点').first().click()
  await page.getByRole('button', { name: '查看错误列表' }).click()
  await expect(page.locator('[data-testid="knowledge-instance"]').first()).toBeVisible()
})

test('K-02 重复记录不增加计数', async ({ page }) => {
  // 再次生成复盘并记录同一候选，卡片次数不变
})
```

- [ ] **Step 2: 跑全量测试**

Run:

```bash
lsof -nP -iTCP:8000 -sTCP:LISTEN -t | xargs -r kill
cd backend && .venv/bin/pytest -q
cd ../web && source ~/.nvm/nvm.sh && nvm use 24 >/dev/null && npx playwright test --workers=1
```

Expected: 后端全绿；E2E 全绿。

- [ ] **Step 3: 提交**

```bash
git add web/tests/e2e/knowledge.spec.ts web/tests/e2e/review.spec.ts
git commit -m "test(knowledge): 覆盖记录与知识卡展示链路"
```

---

### Task 7: 同步技术文档

**Files:**
- Modify: `docs/tech-design/00-Architecture.md`

**Interfaces:**
- Consumes: 最终数据模型与接口。

- [ ] **Step 1: 更新 §4.3**

把 `knowledge_points` 行改为：字段含 `occurrence_count` / `instance_count` / 首末时间，不再有 `examples`；补充「错题实例」说明：`mistakes` 为规则下的实例表，卡片列表读冗余计数，实例懒加载。

- [ ] **Step 2: 补接口清单**

在 §4.3 末尾记录三个 `knowledge-points` 接口与排序规则。

- [ ] **Step 3: 提交**

```bash
git add docs/tech-design/00-Architecture.md
git commit -m "docs(tech-design): 同步知识卡主从结构与接口"
```
