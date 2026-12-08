# 知识卡详情与 AI 示范 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 知识库改为「规则列表 → 详情」单页结构，详情自动加载错题例句，并为新建规则生成一次 AI 示范句。

**Architecture:** 新增 `knowledge_points.example`（JSONB 可空），在 `record` 新建规则时调用一次 LLM 生成并写入；前端 `/knowledge?id=` 驱动列表/详情，桌面与手机共用同一套列表样式。

**Tech Stack:** FastAPI + SQLAlchemy + Alembic、React 19 + TypeScript、pytest、Playwright

**Spec:** `docs/superpowers/specs/2026-12-08-knowledge-cards-design.md`

## Global Constraints

- AI 示范句只在新规则创建时生成一次；已存在的规则不重新生成，失败留空、不阻塞记录
- 列表与详情头部统一格式：规则名 + 类型标签 + `错误记录 N 条 · 最近 …`
- 一个页面 + `?id=` 参数；返回时清除参数、保留搜索与列表状态
- 详情进入即加载实例第一页（10 条），底部「加载更多」
- 不再有「查看错误列表」按钮与左右两栏布局
- 中文文案；提交信息 `type(scope): 中文描述`

## Review Focus

- 生成失败（LLM 抛错/超时/非法 JSON）时记录仍成功，`example` 为 null
- 同一规则第二次记录不重新生成、不覆盖已有示范句
- 列表与详情的时间格式一致：分钟/小时/天，超过 30 天显示日期
- 手机返回键能回到列表且不重新加载；直接打开 `?id=` 能展示详情
- 旧数据 `example` 为 null 时详情不渲染空区块

---

### Task 1: 数据库与模型加 `example`

**Files:**
- Modify: `backend/app/models/review.py`
- Create: `backend/alembic/versions/h9c0d1e2f3a4_knowledge_point_example.py`
- Modify: `backend/app/schemas/knowledge.py`
- Test: `backend/tests/test_knowledge_api.py`

**Interfaces:**
- Produces: `KnowledgePoint.example: dict | None`；`KnowledgePointOut.example: ExampleOut | None`，`ExampleOut = {text: str, note: str}`。

- [ ] **Step 1: 写失败测试**

在 `test_knowledge_api.py` 的列表用例中断言 `items[0]["example"]["text"]` 可读：

```python
async def test_list_returns_example_when_present(client):
    token = await _login(client)
    user_id = await _demo_user_id()
    point = await _seed_card(user_id, "带示范的规则", datetime.now(timezone.utc))
    async with async_session_factory() as session:
        row = await session.get(KnowledgePoint, point.id)
        row.example = {"text": "We visited the museum last weekend.", "note": "last weekend 用过去式"}
        await session.commit()

    body = (await client.get("/api/v1/knowledge-points", headers={"Authorization": f"Bearer {token}"})).json()
    assert body["items"][0]["example"]["text"] == "We visited the museum last weekend."
```

- [ ] **Step 2: 跑测试确认失败**

Run: `cd backend && .venv/bin/pytest tests/test_knowledge_api.py::test_list_returns_example_when_present -q`
Expected: FAIL（`example` 不是字段 / 列不存在）。

- [ ] **Step 3: 加列与 schema**

模型：

```python
example: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
```

迁移 `h9c0d1e2f3a4`（down_revision `g8b9c0d1e2f3`）：`op.add_column("knowledge_points", sa.Column("example", postgresql.JSONB(astext_type=sa.Text()), nullable=True))`；downgrade 删除该列。

`schemas/knowledge.py`：

```python
class ExampleOut(BaseModel):
    text: str
    note: str = ""

class KnowledgePointOut(BaseModel):
    ...
    example: ExampleOut | None = None
```

- [ ] **Step 4: 执行迁移并跑测试**

Run: `cd backend && .venv/bin/alembic upgrade head && .venv/bin/pytest tests/test_knowledge_api.py -q`
Expected: migration 到 `h9c0d1e2f3a4`；测试全绿。

- [ ] **Step 5: 提交**

```bash
git add backend/app/models/review.py backend/app/schemas/knowledge.py backend/alembic/versions/h9c0d1e2f3a4_knowledge_point_example.py backend/tests/test_knowledge_api.py
git commit -m "feat(knowledge): 知识卡增加 AI 示范句字段"
```

---

### Task 2: 新建规则时生成示范句

**Files:**
- Create: `backend/app/prompts/knowledge_prompt.py`
- Modify: `backend/app/services/review_service.py`
- Test: `backend/tests/test_review_record.py`

**Interfaces:**
- Consumes: Task 1 的 `KnowledgePoint.example`
- Produces: `build_example_messages(title, rule) -> list[dict]`；`generate_example(llm, title, rule) -> dict | None`（失败返回 None）

- [ ] **Step 1: 写失败测试**

`test_review_record.py`：

```python
class FakeExampleLLM:
    def __init__(self, fail=False):
        self.fail = fail
        self.calls = 0

    async def complete(self, messages, **kwargs):
        self.calls += 1
        if self.fail:
            raise RuntimeError("boom")
        return '{"text": "We visited the museum last weekend.", "note": "last weekend 用过去式"}'


async def test_new_card_generates_example_once():
    ...  # 记录一次
    assert point.example == {"text": "We visited the museum last weekend.", "note": "last weekend 用过去式"}
    ...  # 再记录一次（同规则）
    assert llm.calls == 1


async def test_example_failure_does_not_block_record():
    # llm.fail=True
    updated = await apply_candidate(..., "record")
    assert updated.summary["issues"][0]["status"] == "recorded"
    assert point.example is None
```

`apply_candidate` 需要接收 `llm`：签名改为 `apply_candidate(session, user_id, day, tz_name, index, action, llm=None)`；路由把 `Depends(get_llm_client)` 传进来。

- [ ] **Step 2: 跑测试确认失败**

Run: `cd backend && .venv/bin/pytest tests/test_review_record.py -q`
Expected: FAIL（`example` 恒为 None，`calls` 断言不成立）。

- [ ] **Step 3: 实现 prompt + 生成**

`knowledge_prompt.py`：

```python
KNOWLEDGE_EXAMPLE_PROMPT = """TASK: KNOWLEDGE_EXAMPLE
给出一条英文教学示范句，演示下面这条语法规则。
只输出 JSON：{"text": "<一句英文，包含规则中的结构>", "note": "<一句中文，说明它如何体现规则>"}
不要输出 Markdown。"""

def build_example_messages(title: str, rule: str) -> list[dict[str, str]]:
    return [
        {"role": "system", "content": KNOWLEDGE_EXAMPLE_PROMPT},
        {"role": "user", "content": f"规则：{title}\n说明：{rule}"},
    ]
```

`review_service.generate_example`：调用 `llm.complete(messages, thinking=False, json_mode=True)`，`json.loads` + 校验 `text` 非空，异常返回 `None` 并记日志。

在 `record` 分支创建新规则后调用一次；已存在规则不调用。`llm` 为 None 时跳过（测试/降级）。

- [ ] **Step 4: 跑测试确认通过**

Run: `cd backend && .venv/bin/pytest tests/test_review_record.py tests/test_review_service.py -q`
Expected: 全绿。

- [ ] **Step 5: 提交**

```bash
git add backend/app/prompts/knowledge_prompt.py backend/app/services/review_service.py backend/app/routers/reviews.py backend/tests/test_review_record.py
git commit -m "feat(knowledge): 新建规则时生成 AI 示范句"
```

---

### Task 3: 前端改为列表 → 详情

**Files:**
- Modify: `web/src/api/knowledge.ts`
- Rewrite: `web/src/pages/KnowledgePage.tsx`

**Interfaces:**
- Consumes: `KnowledgePoint.example`；`fetchKnowledgePoints` / `fetchKnowledgePoint` / `fetchKnowledgePointMistakes`
- Produces: `/knowledge` 列表；`/knowledge?id=<id>` 详情；返回用 `setSearchParams({})`

- [ ] **Step 1: 补类型**

`knowledge.ts`：`KnowledgePoint` 加 `example: { text: string; note: string } | null`。

- [ ] **Step 2: 重写页面**

结构：

```tsx
const [params, setParams] = useSearchParams()
const selectedId = params.get('id')

// 列表：标题 + 搜索 + items（规则名 + 错误记录 N 条 · 最近 …）
// 选中：进入详情视图
// 详情：返回（setParams({})）+ 头部 + rule + example（可空）+ instances + 加载更多
```

- 详情进入时：`fetchKnowledgePoint(id)` + `fetchKnowledgePointMistakes(id, 10, 0)`
- 实例「加载更多」追加，`offset=mistakes.length`
- 相对时间：`<1 分钟`、`N 分钟前`、`N 小时前`、`N 天前`，≥30 天用 `toLocaleDateString`
- 去掉旧的左右分栏、`selected` state 与「查看错误列表」按钮
- 列表项整行可点，`onClick={() => setParams({ id: item.id })}`

- [ ] **Step 3: lint + build**

Run: `cd web && source ~/.nvm/nvm.sh && nvm use 24 >/dev/null && npm run lint && npm run build`
Expected: 通过（仅既有 button warning）。

- [ ] **Step 4: 提交**

```bash
git add web/src/api/knowledge.ts web/src/pages/KnowledgePage.tsx
git commit -m "feat(knowledge): 知识库改为列表与详情单页结构"
```

---

### Task 4: 端到端更新

**Files:**
- Modify: `web/tests/e2e/knowledge.spec.ts`

**Interfaces:**
- Consumes: Task 3 的列表/详情交互

- [ ] **Step 1: 更新用例**

K-01：记录后打开 `/knowledge`，点「模拟知识点」→ 断言 URL 含 `id=`、详情出现「错误记录」与 `AI 示范`（mock LLM 返回示范句时）→ 断言实例可见。

K-02：重复记录后卡片「错误记录 N 条」不变。

K-03：详情页点返回 → 回到列表（URL 无 `id`）。

> Mock 的 `LLM_MODE=mock` 需要在 `llm_client` 的 review 分支之外补 `TASK: KNOWLEDGE_EXAMPLE` 的确定性响应，返回 `{"text": "We visited the museum last weekend.", "note": "模拟示范"}`。

- [ ] **Step 2: 跑全量**

Run:

```bash
lsof -nP -iTCP:8000 -sTCP:LISTEN -t | xargs -r kill
cd backend && .venv/bin/pytest -q
cd ../web && source ~/.nvm/nvm.sh && nvm use 24 >/dev/null && npx playwright test --workers=1
```

Expected: 后端与 E2E 全绿。

- [ ] **Step 3: 提交**

```bash
git add web/tests/e2e/knowledge.spec.ts backend/app/services/llm_client.py
git commit -m "test(knowledge): 覆盖列表/详情与 AI 示范"
```

---

### Task 5: 文档同步

**Files:**
- Modify: `docs/tech-design/00-Architecture.md`

- [ ] **Step 1: 更新 §4.3**

`knowledge_points` 字段补 `example`（AI 示范，新建时生成一次）；补一句「详情进入自动加载实例第一页」。

- [ ] **Step 2: 提交**

```bash
git add docs/tech-design/00-Architecture.md
git commit -m "docs(tech-design): 同步知识卡 AI 示范与详情结构"
```
