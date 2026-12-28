# Weekly / Monthly Review Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the single-day review UI/workflow with independent natural-week and natural-month reviews (manual generation, cache/stale, stable-key candidates, history) while keeping all legacy daily data and APIs untouched.

**Architecture:** Add two independent tables (`weekly_reviews`, `monthly_reviews`) with a shared period-review service/prompt/schema layer (period = `week|month`, keyed by `(period_start, normalized timezone)`). The new FastAPI router exposes `/api/v1/reviews/periods/{period}` CRUD/history/generate/candidate; the React `/review` page is rewritten as two tabs with a desktop right history rail and mobile stacked fallback. Legacy `daily_reviews` models/routes stay untouched for backward compatibility.

**Tech Stack:** FastAPI, SQLAlchemy async, Alembic/PostgreSQL, Pydantic v2, pytest, React 19 + TypeScript + Vite + Tailwind, Playwright.

**Spec:** `PRD/pages/03-Review.md` (V2.1)

**Approved UI:** `.superpowers/brainstorm/9333-1798464623/content/review-ui-v2.html` (desktop: main content + sticky right history rail; mobile: history below; keep 本周/本月纠错记录, no 按天分布)

## Global Constraints

- Do not drop, rename, migrate or delete `daily_reviews` table/data or its existing `/api/v1/reviews/daily*` endpoints. Existing backend daily-review tests must continue to pass.
- `knowledge_points` and `mistakes` data must never be lost or duplicated by regeneration; keep existing unique constraints/indexes.
- Period ranges: week = local Monday 00:00 through next Monday 00:00 (may cross month/year); month = local 1st 00:00 through next month 1st 00:00. All ranges are half-open in UTC for DB queries, inclusive date titles in UI.
- Timezone: frontend sends browser IANA timezone; server validates and normalizes; invalid/missing falls back to `Asia/Shanghai`.
- Max no manual arbitrary date range, no cross-period custom range, no auto-generation/scheduled LLM calls, no calendar, no notifications/export.
- Generate/regenerate is manual only; zero corrections must not call LLM; all corrections in the period (by `correction.created_at`) are used; regeneration overwrites the same period row.
- `generated_at` is updated only on successful generate/regenerate, never by candidate actions. Candidate actions never make a review `stale`.
- Candidate operations use `pattern_key` (never array index). Weekly and monthly reviews are independent; generating a month report must not touch weekly rows.
- LLM output for a generation must have unique `pattern_key`; invalid output is rejected atomically (old record unchanged).
- Commit style: `type(scope): 中文描述` (e.g. `feat(review): ...`).
- Backend tests require PostgreSQL with `echo_test` DB (`backend/.venv/bin/pytest`); frontend commands require Node 24 (`source ~/.nvm/nvm.sh && nvm use 24`).

## Review Focus

- Natural week crossing month/year (e.g. 2026-12-28 → 2027-01-03) must be a single valid weekly period; history groups it under the month of `week_start`.
- Invalid timezone input (e.g. `Not/AZone`) must not 500 and must normalize/fallback; DST dates must use local midnight bounds, not fixed 24h arithmetic.
- Regeneration must preserve `review_action="recorded"` for the same `pattern_key`, reset `"ignored"` to `"none"`, keep `knowledge_exists` true when a card exists, and never duplicate `mistakes`.
- A second generate request for the same period must not call the LLM; zero-correction periods must reject generate without calling the LLM.
- Reading/applying candidate on weekly must never mutate the monthly row for the same dates (and vice versa); old `/reviews/daily` behavior must remain intact.

---

### Task 1: Add weekly/monthly tables, models and migration

**Files:**
- Modify: `backend/app/models/review.py`
- Modify: `backend/app/models/__init__.py`
- Create: `backend/alembic/versions/i0d1e2f3a4b5_create_weekly_monthly_reviews.py`
- Modify: `backend/tests/conftest.py`
- Test: `backend/tests/test_period_review_models.py`

**Interfaces:**
- Produces: `WeeklyReview` (`__tablename__="weekly_reviews"`) and `MonthlyReview` (`__tablename__="monthly_reviews"`), each with columns: `id UUID pk`, `user_id FK users.id CASCADE`, `week_start`/`month_start` Date, `timezone String(64)`, `summary JSONB`, `correction_count Integer default 0`, `error_count Integer default 0`, `source_last_at DateTime(tz) nullable`, `source_max_correction_id UUID nullable`, `model String(128) nullable`, `generated_at DateTime(tz) non-null server_default now()`, `created_at`, `updated_at`; unique constraints `uq_weekly_review (user_id, week_start, timezone)`, `uq_monthly_review (user_id, month_start, timezone)`; index on `user_id`.
- Produces migration `revision="i0d1e2f3a4b5"`, `down_revision="h9c0d1e2f3a4"`, creates both tables + indexes, downgrade drops them.
- `conftest.py` drop/truncate table tuples include `weekly_reviews`, `monthly_reviews`.

- [ ] **Step 1: Write failing model test** in `backend/tests/test_period_review_models.py`: insert one `WeeklyReview` for demo user with `week_start=date(2026,12,28), timezone="Asia/Shanghai", summary={"overview":"x","issues":[],"suggestions":[]}`; assert persisted `generated_at` is not None; inserting second row with same `(user_id, week_start, timezone)` raises `IntegrityError`; same for `MonthlyReview` with `month_start=date(2026,12,1)`.
- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_period_review_models.py -v` from `backend/`; expect import error for missing model classes.
- [ ] **Step 3: Add models, `__init__.py` exports, migration, conftest table lists.** Follow `DailyReview` style; add `source_max_correction_id` and explicit `generated_at` column (default `func.now()`).
- [ ] **Step 4: Run** test above; expect PASS. Run `.venv/bin/alembic heads` and expect single head `i0d1e2f3a4b5`.
- [ ] **Step 5: Commit** `git add ... && git commit -m "feat(review): 新增周/月复盘数据表"`.

---

### Task 2: Period utilities, schemas, prompts and mock LLM support

**Files:**
- Create: `backend/app/services/review_period.py`
- Modify: `backend/app/schemas/review.py`
- Modify: `backend/app/prompts/review_prompt.py`
- Modify: `backend/app/services/llm_client.py`
- Test: `backend/tests/test_review_period.py`, `backend/tests/test_period_review_prompt.py`

**Interfaces:**
- `review_period.py`:
  - `PERIOD_WEEK: str = "week"`, `PERIOD_MONTH: str = "month"`, `VALID_PERIODS = ("week", "month")`
  - `normalize_timezone(tz_name: str | None) -> str` — validate via `ZoneInfo`; invalid/empty → `"Asia/Shanghai"`; strip whitespace.
  - `normalize_period_start(period: str, day: date) -> date` — week → Monday of `day`'s week; month → first day of `day`'s month; ValueError for unknown period.
  - `period_end_date(period: str, period_start: date) -> date` — inclusive end date (week: start+6 days; month: last day of month).
  - `period_bounds(period: str, period_start: date, tz_name: str) -> tuple[datetime, datetime]` — UTC half-open `[local midnight start, local midnight after period_end)` using `ZoneInfo`.
- Schemas in `schemas/review.py`:
  - `PeriodReviewRequest(BaseModel)`: `period_start: date`, `timezone: str = "Asia/Shanghai"`.
  - `PeriodCandidateRequest(PeriodReviewRequest)`: `pattern_key: str`, `action: Literal["record","ignore"]`.
  - `PeriodDayStat(BaseModel)`: `date: date`, `correction_count: int`, `error_count: int`.
  - `PeriodReviewIssue(BaseModel)`: same fields as `ReviewIssue` plus `knowledge_exists: bool = False`, `review_action: Literal["none","recorded","ignored"] = "none"` (keep `knowledge_point_id`); no legacy `status` field requirement.
  - `PeriodReviewSummary(BaseModel)`: `overview: str`, `issues: list[PeriodReviewIssue]`, `suggestions: list[str]`.
  - `PeriodReviewResponse(BaseModel)`: `period: Literal["week","month"]`, `period_start: date`, `period_end: date`, `timezone: str`, `correction_count: int`, `error_count: int`, `days_with_corrections: int`, `days: list[PeriodDayStat]`, `review: PeriodReviewSummary | None`, `stale: bool`, `generated_at: datetime | None`.
  - `PeriodHistoryItem(BaseModel)`: `period_start: date`, `period_end: date`, `status: Literal["no_corrections","not_reviewed","reviewed","stale"]`, `correction_count: int`, `error_count: int`, `generated_at: datetime | None`, `sedimented: int`, `candidate_total: int`.
  - `PeriodHistoryResponse(BaseModel)`: `items: list[PeriodHistoryItem]`, `has_more: bool`, `next_offset: int | None`.
- Prompt functions in `review_prompt.py`:
  - `build_period_review_messages(period: str, period_start: date, period_end: date, corrections: list[dict]) -> list[dict[str,str]]` with system prompt containing `TASK: PERIOD_REVIEW` and input JSON `{"period": period, "period_start": iso, "period_end": iso, "corrections": [...]}` between BEGIN/END DATA markers; same output schema as `REVIEW_SYSTEM_PROMPT` but wording "the given period".
  - `build_period_merge_messages(period: str, period_start: date, period_end: date, partial_summaries: list[dict]) -> list[dict[str,str]]` with system prompt containing `TASK: PERIOD_REVIEW_MERGE`; input JSON `{"period": ..., "period_start": iso, "period_end": iso, "partial_summaries": [...]}`; asks to merge into one JSON `{overview, issues, suggestions}` without inventing examples.
- Mock LLM in `llm_client._default_responder`: handle `"TASK: PERIOD_REVIEW"` by parsing corrections from `user_contents` and returning `overview: "本周期主要问题是时态和冠词。"`, issues derived per unique error type (`pattern_key: f"mock:{type}"`, title `"模拟知识点"`, count=1, examples source/fragment/fix from first matching error), max 3, suggestions; handle `"TASK: PERIOD_REVIEW_MERGE"` by merging `partial_summaries` issues by `pattern_key` (sum counts, concat examples max 3, overview concatenated/first).

- [ ] **Step 1: Write failing tests** `test_review_period.py`: week `normalize_period_start("week", date(2027,1,1)) == date(2026,12,28)`; `period_end_date("week", date(2026,12,28)) == date(2027,1,3)`; month `(2026,2,15)` → start `2026-02-01`, end `2026-02-28`; bounds for `Asia/Shanghai` week start equals `2026-12-27T16:00:00+00:00`; DST zone `Europe/Berlin` around `2026-03-29` start/end difference is 167h; `normalize_timezone("Bad/Zone") == "Asia/Shanghai"` and `" UTC "`/`"UTC"` accepted/valid.
- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_review_period.py -v`; expect import failure.
- [ ] **Step 3: Implement utilities/schemas/prompts/mock.** Follow signatures above; keep `DailyReview*` schemas untouched.
- [ ] **Step 4: Write + run prompt test** `test_period_review_prompt.py`: assert system prompt contains `TASK: PERIOD_REVIEW` / `PERIOD_REVIEW_MERGE`, user content includes `---BEGIN DATA---` and period dates; call `_default_responder` with generated messages and assert valid JSON with expected `pattern_key` `mock:...`.
- [ ] **Step 5: Run** both test files plus existing `tests/test_review_service.py`; expect PASS.
- [ ] **Step 6: Commit** `git commit -m "feat(review): 周期复盘时间工具、Schema 与提示词"`.

---

### Task 3: Period review generation service (cache, stale, candidate state, chunking)

**Files:**
- Create: `backend/app/services/period_review_service.py`
- Test: `backend/tests/test_period_review_service.py`

**Interfaces:**
- `class PeriodReviewInProgressError(Exception)`
- Helpers (private or public as named): `_period_corrections(session, user_id, start, end) -> list[Correction]`, `_period_stats(session, user_id, start, end) -> tuple[list[Correction], int, int, datetime | None, uuid.UUID | None]` returns `(corrections, correction_count, error_count, last_at, max_correction_id)`, `_day_stats(corrections, tz_name) -> list[PeriodDayStat]`.
- `async def get_period_review(session, user_id: uuid.UUID, period: str, period_start: date, tz_name: str) -> tuple[WeeklyReview | MonthlyReview | None, int, int, bool, list[PeriodDayStat]]` — returns `(review, correction_count, error_count, stale, day_stats)`; no LLM calls. `stale` compares current stats + `last_at` + max id against stored snapshot; missing old snapshot fields treated conservatively.
- `async def generate_period_review(session, user_id: uuid.UUID, period: str, period_start: date, tz_name: str, llm: LLMClient) -> tuple[WeeklyReview | MonthlyReview, int, int, list[PeriodDayStat]]`:
  1. normalize timezone/period start/bounds; fetch corrections; if none raise `ValueError("该周期没有纠错记录")`.
  2. acquire `pg_try_advisory_lock(hashtext(f"{user_id}:{period}:{period_start.isoformat()}:{tz}"))`; if false raise `PeriodReviewInProgressError`; always `pg_advisory_unlock` in `finally`.
  3. build summary: if `len(corrections) <= PERIOD_REVIEW_CHUNK_SIZE` (constant `60`), single `llm.complete(build_period_review_messages(...), thinking=False, json_mode=True, reasoning_effort="low")`; else chunk corrections by day into batches ≤ 60, generate partial summaries via same prompt per chunk, then final `llm.complete(build_period_merge_messages(...))`. Parse/validate JSON into intermediate issue structures; enforce unique `pattern_key` (raise `ValueError("重复的 pattern_key")` on duplicate); attach correction ids via lookup from `(source, fragment, fix)` to correction UUIDs; set `knowledge_exists` + `knowledge_point_id` from DB `KnowledgePoint` query; inherit `review_action="recorded"` from existing same-period review summary only for same `pattern_key`; ignore old `"ignored"` (reset to `"none"`).
  4. Upsert the single period row `(user_id, period_start, timezone)` updating summary/counts/snapshot/`generated_at=datetime.now(timezone.utc)`; commit atomically only after successful validation; return `(review, count, error_count, day_stats)`. Any failure before commit leaves old row untouched and unlocks.
- `async def serialize_period_review(review) -> PeriodReviewSummary | None` validates stored `summary` JSON.

- [ ] **Step 1: Write failing tests** using `review_helpers.add_correction` + fake LLM (complete returns JSON summary; records messages/call count):
  - `test_week_generation_only_uses_week_corrections`: corrections on `2026-12-27 23:59 UTC` (outside Shanghai week?) and inside period; generate week `2026-12-28` TZ `Asia/Shanghai`; assert count/bounds/response issue fields `knowledge_exists` false, `review_action == "none"`.
  - `test_generation_cache_stale_and_generated_at`: generate once; `get_period_review` stale False; add correction inside period; stale True; `generated_at` unchanged; regenerate updates same row count and `generated_at` increases, fake LLM call count increments only on regenerate.
  - `test_zero_corrections_does_not_call_llm`: generate empty week raises `ValueError`, llm.calls == 0.
  - `test_duplicate_pattern_key_rejected_atomically`: fake LLM returns duplicate keys; generate raises `ValueError`; no row persisted / old row unchanged.
  - `test_regenerate_preserves_recorded_resets_ignored_and_keeps_knowledge_exists`: seed card or record candidate; fake summary has two keys; mark one recorded/one ignored via stored summary fixture; regenerate; recorded inherited (`review_action="recorded"`), ignored resets `"none"`, knowledge_exists true for existing card.
  - `test_chunking_large_period_merges_once_and_fails_atomically`: monkeypatch `PERIOD_REVIEW_CHUNK_SIZE` small (e.g. 2) with 5 corrections across 2 days + fake LLM that returns partials then merge summary; assert merge prompt system contains `TASK: PERIOD_REVIEW_MERGE`, final one row, fake LLM called chunks+1; variant where merge raises → no row/old row unchanged.
  - `test_week_and_month_rows_are_independent`: generate week and month same dates; regenerate month does not change weekly row counts/`generated_at`.
- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_period_review_service.py -v`; expect import error.
- [ ] **Step 3: Implement service** per interfaces; reuse structures carefully; use `ZoneInfo` bounds from Task 2.
- [ ] **Step 4: Run** service tests; expect PASS.
- [ ] **Step 5: Commit** `git commit -m "feat(review): 周/月复盘生成、缓存与过期判定服务"`.

---

### Task 4: Shared knowledge recording helper + period candidate actions

**Files:**
- Modify: `backend/app/services/review_service.py` (extract helper, keep daily behavior)
- Modify: `backend/app/services/period_review_service.py`
- Test: `backend/tests/test_review_record.py` (existing, must stay green), `backend/tests/test_period_review_candidate.py`

**Interfaces:**
- In `review_service.py`: `async def record_issue_to_knowledge(session: AsyncSession, user_id: uuid.UUID, issue: ReviewIssue, llm: LLMClient | None = None) -> KnowledgePoint` — upserts `KnowledgePoint` by `(user_id, pattern_key)` (create with `first_seen_at/last_seen_at=now`, else update title/rule), inserts `Mistake` rows using existing partial-conflict-target logic, updates counts (`instance_count += inserted`, `occurrence_count += new correction ids`), updates `last_seen_at` if inserted, commits, and if newly created card and `llm` provided calls `generate_example` with existing timeout and commits example. Then refactor `review_service.apply_candidate` `"record"` branch to call this helper and still set `issue.status="recorded"`, `issue.knowledge_point_id=point.id`, commit review summary. Existing daily tests (`test_review_record.py`, `test_review_service.py`) must pass unchanged.
- In `period_review_service.py`: `async def apply_period_candidate(session, user_id, period, period_start, tz_name, pattern_key, action, llm=None) -> WeeklyReview | MonthlyReview` — locate row by key; find issue by exact `pattern_key` (raise `ValueError` if row/issue missing or unsupported action); for `ignore` set `review_action="ignored"`; for `record` build a `ReviewIssue`-compatible view from period issue, call `record_issue_to_knowledge`, set `knowledge_exists=True`, `knowledge_point_id=point.id`, `review_action="recorded"`; update summary JSON only; commit; **do not change `generated_at` or counts/stale snapshot**. Candidate errors rollback session and re-raise.

- [ ] **Step 1: Write failing tests** `test_period_review_candidate.py`:
  - `test_candidate_record_creates_card_and_mistakes_idempotently`: generate week with fake LLM; call `apply_period_candidate(..., pattern_key="tense:...", action="record")`; assert card exists, `instance_count`/`occurrence_count`, issue `review_action=="recorded"`, `knowledge_exists` true; call record twice → no duplicate mistakes; call with unknown pattern_key raises ValueError; `generated_at` unchanged.
  - `test_candidate_ignore_and_regenerate_reset`: ignore one key, assert `review_action=="ignored"` and no card; regenerate preserves recorded, resets ignored to `"none"`.
  - `test_weekly_candidate_does_not_touch_monthly`: generate both, record candidate via weekly; assert monthly row JSON/summary unchanged.
- [ ] **Step 2: Run** new tests; expect fail / missing helper.
- [ ] **Step 3: Extract shared helper and implement period candidate; run** `.venv/bin/pytest tests/test_period_review_candidate.py tests/test_review_record.py tests/test_review_service.py -v`; expect all PASS (daily behavior unchanged).
- [ ] **Step 4: Commit** `git commit -m "feat(review): 周期复盘候选记录/忽略与共享知识沉淀"`.

---

### Task 5: Period review API routes + history endpoint

**Files:**
- Create: `backend/app/routers/period_reviews.py`
- Modify: `backend/app/main.py` (include router)
- Test: `backend/tests/test_period_review_api.py`

**Interfaces:**
- Router prefix `/api/v1/reviews/periods`, tags `["reviews"]`; all endpoints require `get_current_user`.
- `GET /api/v1/reviews/periods/{period}?period_start=YYYY-MM-DD&timezone=Asia/Shanghai` → `PeriodReviewResponse`; period invalid → `AppError(400, "INVALID_PERIOD", ...)`; malformed query handled by FastAPI validation.
- `POST /api/v1/reviews/periods/{period}/generate` body `PeriodReviewRequest` → `PeriodReviewResponse`; `ValueError` → 400 `REVIEW_EMPTY` (or invalid), `PeriodReviewInProgressError` → 409 `REVIEW_IN_PROGRESS`; LLM timeout/unavailable/invalid JSON → 502/504 following existing error conventions (don't swallow).
- `POST /api/v1/reviews/periods/{period}/candidate` body `PeriodCandidateRequest` → `PeriodReviewResponse`; invalid row/pattern/action → 400 `REVIEW_CANDIDATE_INVALID`.
- `GET /api/v1/reviews/periods/{period}/history?timezone=Asia/Shanghai&limit=10&offset=0&today=YYYY-MM-DD` (today optional, default local today from timezone; for tests pass `today`) → `PeriodHistoryResponse`. History rules: normalize timezone; earliest correction local period start via min `created_at` converted to local date; if no corrections return single current-period item `status="no_corrections"`; otherwise enumerate period starts descending from current period start down to earliest period start, page by `offset`/`limit` (limit 1..50, default 10); for each period compute stats + row + status (`no_corrections` if count=0, `not_reviewed` if count>0 and no row, `stale` if row & stale, else `reviewed`), `sedimented = count(knowledge_exists or review_action=="recorded")`, `candidate_total = len(issues)`, `generated_at` only row's generated_at; `has_more`/`next_offset`.
- Implement `get_period_history` in `period_review_service.py` (add to Interfaces: `async def get_period_history(session, user_id, period, tz_name, today: date, limit: int = 10, offset: int = 0) -> tuple[list[PeriodHistoryItem], bool]`).

- [ ] **Step 1: Write failing API tests** `test_period_review_api.py` with `_login(client)` helper; monkeypatch `app.services.llm_client.get_llm_client` or set LLM_MODE mock (prefer dependency override/FakeLLM via `app.dependency_overrides[get_llm_client]`; check existing patterns); tests:
  - GET empty week returns `review=null`, stats 0, `days_with_corrections==0`, `days==[]`; POST generate empty → 400 `REVIEW_EMPTY` and no row.
  - POST generate week → 200 review summary, `generated_at` present; GET same → same cached, no extra LLM call; add correction via helper → GET `stale=true`.
  - POST generate again overwrites same row count (DB count == 1) and updates `generated_at`.
  - candidate record/ignore via API updates summary and preserves `generated_at`; unknown pattern_key → 400.
  - week/month independent via API; `period_start` normalized (e.g., send Wednesday date for week returns Monday start).
  - history returns statuses/paging/no_corrections; cross-year week grouping: correction on 2026-12-31 + `today=2027-01-05`, history week items include `week_start=2026-12-28`; limit/offset works; generate monthly then history monthly independent from week.
  - concurrent generate simulation: hold advisory lock via direct SQL on second connection then POST generate → 409 `REVIEW_IN_PROGRESS` (or deterministic monkeypatch lock false).
- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_period_review_api.py -v`; expect 404/fail.
- [ ] **Step 3: Implement router + history service + main include.** Map errors with existing `AppError`; use `get_llm_client` dependency for generate, `get_optional_llm_client` for candidate.
- [ ] **Step 4: Run** `.venv/bin/pytest tests/test_period_review_api.py tests/test_review_service.py tests/test_review_record.py -v`; expect PASS.
- [ ] **Step 5: Commit** `git commit -m "feat(review): 周/月复盘 API 与历史列表接口"`.

---

### Task 6: Frontend API client and types

**Files:**
- Create: `web/src/api/periodReview.ts`
- Modify: `web/src/api/review.ts` only if exports needed (do not break existing daily imports)
- Test: `web/src/api/periodReview.test.ts` if a unit runner exists; otherwise verification via `npm run build` + API call usage in Task 7. Keep types mirroring backend schemas.

**Interfaces:**
- `export type ReviewPeriod = 'week' | 'month'`
- `export type PeriodHistoryStatus = 'no_corrections' | 'not_reviewed' | 'reviewed' | 'stale'`
- Interfaces: `PeriodDayStat { date; correction_count; error_count }`, `PeriodReviewIssue { pattern_key; type; title; rule; count; advice; examples: ReviewExample[]; knowledge_point_id: string | null; knowledge_exists: boolean; review_action: 'none'|'recorded'|'ignored' }`, `PeriodReviewSummary`, `PeriodReviewResponse { period; period_start; period_end; timezone; correction_count; error_count; days_with_corrections; days; review; stale; generated_at }`, `PeriodHistoryItem { period_start; period_end; status; correction_count; error_count; generated_at; sedimented; candidate_total }`, `PeriodHistoryResponse { items; has_more; next_offset }`.
- Functions: `fetchPeriodReview(period, periodStart, timezone) -> Promise<PeriodReviewResponse>` GET `/reviews/periods/${period}?...`; `generatePeriodReview(period, periodStart, timezone)` POST generate; `updatePeriodCandidate(period, periodStart, timezone, patternKey, action)` POST candidate body `{period_start, timezone, pattern_key, action}`; `fetchPeriodHistory(period, timezone, offset=0, limit=10)` GET history.

- [ ] **Step 1: Add `periodReview.ts`** using existing `http` client from `./client` and `ReviewExample` type import from `./review`.
- [ ] **Step 2: Verify TypeScript/build** from `web/` after `source ~/.nvm/nvm.sh && nvm use 24`: `npm run build`; expect type errors only if unresolved imports; fix before moving on.
- [ ] **Step 3: Commit** `git commit -m "feat(review): 前端周/月复盘 API 封装"`.

---

### Task 7: Rewrite `/review` page to approved desktop + mobile UI

**Files:**
- Modify: `web/src/pages/ReviewPage.tsx` (full rewrite; may add small local components in same file or `web/src/components/review/*` if preferred)
- Reuse: `web/src/components/ui/button`, `@/api/correction` (`fetchCorrectionsRange`, `normalizeStoredReport`, `StoredCorrection`)
- Test: build/lint + e2e task 8

**Interfaces:**
- Reads/writes via Task 6 functions; existing `web/src/api/review.ts` stays for legacy/other code (do not delete).
- State: `period: ReviewPeriod` default `'week'`; `selectedStart` per period (current period start derived from `new Date()` + `timezone` via `Intl.DateTimeFormat().resolvedOptions().timeZone || 'Asia/Shanghai'`); current period start computation matches backend: week Monday local date, month 1st local date.
- Layout per approved mockup: top tabs (`role="tablist"`, `role="tab"`, `aria-selected`); period nav buttons with `aria-label` and disabled future; "回到本周/本月" button; status badge with text + `aria-label`; stats (`days_with_corrections` 天 · `correction_count` 次纠错 · `error_count` 个错误); stale yellow banner with "重新生成"; result section with overview/issues/suggestions and "重新生成" button; confirmation `window.confirm('重新生成会重新调用 LLM，并重置本次未处理的忽略状态，继续吗？')` before every manual generate/regenerate; candidates list using `pattern_key` stable action, display `已沉淀 x/y` computed as `(knowledge_exists || review_action==='recorded')` over total, status labels "已在知识库 · 记录以补充例句" / "新知识点" / "✓ 已记录" / "已忽略"; day records section collapsible rows from `days` showing count, expanding calls `fetchCorrectionsRange(dayStartISO, dayEndISO, 100)` and renders existing RecordCard-style display; history: desktop grid `lg:grid-cols-[minmax(0,1fr)_270px]` sticky right rail `lg:sticky lg:top-0` containing history list, mobile history below main content; history grouped by month of `period_start` (month title), label "2026年12月"; row shows range (`M/D–M/D` or single day for period? week always range; month show `YYYY年M月`), status badge text, counts, progress `已沉淀 x/y` with thin bar, click sets `selectedStart` and reloads; "加载更多" calls history offset=current items length; no 按天分布 section.
- Empty/error/loading states: no corrections disables generate, empty copy "本周没有纠错记录"/"本月没有纠错记录"; generate error keeps state + shows error; loading placeholders; future nav disabled.
- Mobile: `<768px` stacks single column, no horizontal overflow; history below.

- [ ] **Step 1: Implement page with tab/nav/result/candidates/day-records/history** matching approved mockup and all states; keep old ReviewPage helpers `REWRITE_LABELS`, `severityClass`, `RecordCard` for day detail render.
- [ ] **Step 2: Verify** `npm run lint` and `npm run build` from `web/` (Node 24); expect PASS.
- [ ] **Step 3: Manual smoke with dev server if available** (optional): `/review` renders week tab, empty state, tabs accessible.
- [ ] **Step 4: Commit** `git commit -m "feat(review): 复盘页改为周/月双 tab 与桌面历史侧栏"`.

---

### Task 8: Update Playwright E2E for weekly/monthly UX

**Files:**
- Modify: `web/tests/e2e/review.spec.ts`
- Optionally keep legacy daily API backend tests; no other e2e references should break (check `grep -rn "复盘\|review" web/tests/e2e`).

**Interfaces:**
- Uses mock LLM (`LLM_MODE=mock` configured by playwright config) and existing `login(page)`; week/month tabs labels `周复盘`/`月复盘`; buttons `生成本周复盘` / `重新生成`; stale text; candidate button `记录错误`; history rail text `历史周复盘`.

- [ ] **Step 1: Rewrite `review.spec.ts` tests:**
  - `R-01 本周可生成并展示复盘与候选`: create correction via `/correction/stream`, go `/review`, expect tab `周复盘` active, `生成本周复盘` click → expect `本周复盘` heading, `模拟知识点` visible, `已沉淀` text visible; expect `本周纠错记录` visible.
  - `R-02 刷新命中缓存`: reload `/review`, expect `本周复盘` still visible without clicking generate, `生成于` visible.
  - `R-03 新增纠错后标记有新增并可重新生成`: add another correction, reload `/review`, expect `本周有新增纠错` banner and `有新增` badge; click `重新生成` (accept confirm dialog via `page.on('dialog', d => d.accept())`), expect banner gone/`已复盘`.
  - `R-04 月复盘独立于周复盘`: generate week; switch `月复盘` tab, expect `本月复盘`/`生成本月复盘` empty (not week's summary), generate month, switch back week, expect week review remains; `历史月复盘` visible on month tab.
  - `R-05 历史列表可切换周期`: after generating current week, go previous week via `上一周` aria-label, expect `未复盘` or `无纠错`; click history current week row and expect title/period switches back.
- [ ] **Step 2: Run** from `web/` (ensure db container running and backend venv exists) `npm run test:e2e -- review.spec.ts`; expect all PASS. If selector ambiguity, add `data-testid` attributes in Task 7 (allowed) and adjust tests; keep tests behavior-focused.
- [ ] **Step 3: Run** `npm run lint` and `npm run build` again; expect PASS.
- [ ] **Step 4: Commit** `git commit -m "test(review): 更新周/月复盘 E2E 用例"`.

---

### Task 9: Sync tech design docs and final full verification

**Files:**
- Modify: `docs/tech-design/00-Architecture.md` (§4.3 replace/extend with weekly/monthly tables, endpoints, legacy daily note)
- Possibly update `PRD/pages/03-Review.md` changelog only if implementation deviates (should not).

**Interfaces:**
- Document tables `weekly_reviews` / `monthly_reviews` columns, unique keys, endpoints `/api/v1/reviews/periods/{week|month}` + `/history`, status rules, legacy `daily_reviews` retained, LLM prompt tasks and sharding threshold 60, candidate action by `pattern_key`, error codes `INVALID_PERIOD`, `REVIEW_IN_PROGRESS`, `REVIEW_EMPTY`, `REVIEW_CANDIDATE_INVALID`.

- [ ] **Step 1: Update `00-Architecture.md` §4.3** with new tables, endpoints, period bounds/timezone normalization, candidate fields, legacy daily compatibility; add doc changelog entry.
- [ ] **Step 2: Run full backend tests** from `backend/`: `.venv/bin/pytest -v` (needs PostgreSQL `echo_test`); expect all PASS, including legacy daily tests.
- [ ] **Step 3: Run full frontend verification** from `web/` with Node 24: `npm run lint && npm run build && npm run test:e2e`; expect PASS.
- [ ] **Step 4: Migration check**: from `backend/` `.venv/bin/alembic upgrade head` against dev DB if configured (or verify `alembic check`/heads); expect new head applied without touching `daily_reviews`.
- [ ] **Step 5: Commit** `git commit -m "docs(review): 同步周/月复盘技术设计"` (and final review fixes if any).
