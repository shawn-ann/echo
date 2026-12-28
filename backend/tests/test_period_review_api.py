import json
from datetime import date, datetime, timezone

from sqlalchemy import func, select, text, update

from app.db import async_session_factory
from app.models.review import MonthlyReview, WeeklyReview
from app.services.llm_client import (
    LLMTimeoutError,
    LLMUnavailableError,
    get_llm_client,
    get_optional_llm_client,
)
from tests.review_helpers import add_correction, get_user_id

TZ = "Asia/Shanghai"
WEEK_START = "2026-12-28"
MONTH_START = "2026-12-01"


async def _login(client) -> str:
    response = await client.post(
        "/api/v1/auth/login", json={"username": "demo", "password": "demo1234"}
    )
    assert response.status_code == 200
    return response.json()["token"]


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _override_llm(client, llm) -> None:
    app = client._transport.app
    app.dependency_overrides[get_llm_client] = lambda: llm
    app.dependency_overrides[get_optional_llm_client] = lambda: llm


def _data(messages):
    return json.loads(
        messages[1]["content"]
        .split("---BEGIN DATA---", 1)[1]
        .split("---END DATA---", 1)[0]
    )


class FakePeriodLLM:
    def __init__(self):
        self.calls = 0
        self.fail = None
        self.raw = None

    async def complete(self, messages, **kwargs):
        self.calls += 1
        if self.fail is not None:
            raise self.fail
        if self.raw is not None:
            return self.raw
        if "TASK: PERIOD_REVIEW" not in messages[0].get("content", ""):
            return json.dumps(
                {"text": "We visited the museum last weekend.", "note": "示范句"},
                ensure_ascii=False,
            )
        data = _data(messages)
        corrections = data.get("corrections") or []
        issues = []
        seen = set()
        for correction in corrections:
            for error in correction.get("errors") or []:
                fragment = error.get("fragment", "")
                pattern_key = f"tense:{fragment}"
                if pattern_key in seen:
                    continue
                seen.add(pattern_key)
                issues.append(
                    {
                        "pattern_key": pattern_key,
                        "type": "时态错误",
                        "title": "过去时间要用过去式",
                        "rule": "出现过去时间词时谓语用过去式。",
                        "count": 1,
                        "advice": "复习过去式。",
                        "examples": [
                            {
                                "source": correction.get("source", ""),
                                "fragment": fragment,
                                "fix": error.get("fix", ""),
                            }
                        ],
                    }
                )
        return json.dumps(
            {
                "overview": "本周期主要问题是时态。",
                "issues": issues,
                "suggestions": ["练习过去式"],
            },
            ensure_ascii=False,
        )


async def _count_rows(model, user_id) -> int:
    async with async_session_factory() as session:
        return (
            await session.scalar(
                select(func.count()).select_from(model).where(model.user_id == user_id)
            )
        ) or 0


async def test_get_empty_week_and_generate_empty(client):
    token = await _login(client)
    llm = FakePeriodLLM()
    _override_llm(client, llm)

    response = await client.get(
        "/api/v1/reviews/periods/week",
        params={"period_start": WEEK_START, "timezone": TZ},
        headers=_headers(token),
    )
    assert response.status_code == 200
    body = response.json()
    assert body["period"] == "week"
    assert body["period_start"] == WEEK_START
    assert body["period_end"] == "2027-01-03"
    assert body["timezone"] == TZ
    assert body["review"] is None
    assert body["correction_count"] == 0
    assert body["error_count"] == 0
    assert body["days_with_corrections"] == 0
    assert body["days"] == []
    assert body["stale"] is False
    assert body["generated_at"] is None

    response = await client.post(
        "/api/v1/reviews/periods/week/generate",
        json={"period_start": WEEK_START, "timezone": TZ},
        headers=_headers(token),
    )
    assert response.status_code == 400
    assert response.json()["code"] == "REVIEW_EMPTY"
    assert llm.calls == 0
    user_id = await get_user_id()
    assert await _count_rows(WeeklyReview, user_id) == 0

    invalid = await client.get(
        "/api/v1/reviews/periods/year",
        params={"period_start": WEEK_START, "timezone": TZ},
        headers=_headers(token),
    )
    assert invalid.status_code == 400
    assert invalid.json()["code"] == "INVALID_PERIOD"


async def test_generate_week_cache_stale_and_regenerate(client):
    token = await _login(client)
    user_id = await get_user_id()
    llm = FakePeriodLLM()
    _override_llm(client, llm)
    await add_correction(
        user_id,
        "Monday I go to school.",
        datetime(2026, 12, 28, 2, 0, tzinfo=timezone.utc),
    )

    generated = await client.post(
        "/api/v1/reviews/periods/week/generate",
        json={"period_start": WEEK_START, "timezone": TZ},
        headers=_headers(token),
    )
    assert generated.status_code == 200
    body = generated.json()
    assert body["correction_count"] == 1
    assert body["error_count"] == 1
    assert body["days_with_corrections"] == 1
    assert body["days"] == [
        {"date": "2026-12-28", "correction_count": 1, "error_count": 1}
    ]
    assert body["review"]["issues"][0]["pattern_key"] == "tense:go"
    assert body["stale"] is False
    assert body["generated_at"] is not None
    assert llm.calls == 1

    cached = await client.get(
        "/api/v1/reviews/periods/week",
        params={"period_start": WEEK_START, "timezone": TZ},
        headers=_headers(token),
    )
    assert cached.status_code == 200
    cached_body = cached.json()
    assert cached_body["review"] == body["review"]
    assert cached_body["generated_at"] == body["generated_at"]
    assert cached_body["stale"] is False
    assert llm.calls == 1

    await add_correction(
        user_id,
        "Tuesday I go home.",
        datetime(2026, 12, 29, 2, 0, tzinfo=timezone.utc),
    )
    stale = await client.get(
        "/api/v1/reviews/periods/week",
        params={"period_start": WEEK_START, "timezone": TZ},
        headers=_headers(token),
    )
    assert stale.status_code == 200
    stale_body = stale.json()
    assert stale_body["correction_count"] == 2
    assert stale_body["stale"] is True
    assert stale_body["generated_at"] == body["generated_at"]
    assert llm.calls == 1

    pinned = datetime(2026, 1, 1, tzinfo=timezone.utc)
    async with async_session_factory() as session:
        await session.execute(
            update(WeeklyReview)
            .where(
                WeeklyReview.user_id == user_id,
                WeeklyReview.week_start == date(2026, 12, 28),
                WeeklyReview.timezone == TZ,
            )
            .values(generated_at=pinned)
        )
        await session.commit()

    pinned_get = await client.get(
        "/api/v1/reviews/periods/week",
        params={"period_start": WEEK_START, "timezone": TZ},
        headers=_headers(token),
    )
    assert datetime.fromisoformat(
        pinned_get.json()["generated_at"].replace("Z", "+00:00")
    ) == pinned

    regenerated = await client.post(
        "/api/v1/reviews/periods/week/generate",
        json={"period_start": WEEK_START, "timezone": TZ},
        headers=_headers(token),
    )
    assert regenerated.status_code == 200
    regen_body = regenerated.json()
    assert regen_body["correction_count"] == 2
    assert regen_body["stale"] is False
    new_generated_at = datetime.fromisoformat(
        regen_body["generated_at"].replace("Z", "+00:00")
    )
    assert new_generated_at > pinned
    assert llm.calls == 2
    assert await _count_rows(WeeklyReview, user_id) == 1


async def test_candidate_record_ignore_and_invalid(client):
    token = await _login(client)
    user_id = await get_user_id()
    llm = FakePeriodLLM()
    _override_llm(client, llm)
    await add_correction(
        user_id,
        "Monday I go to school and see a cat.",
        datetime(2026, 12, 28, 2, 0, tzinfo=timezone.utc),
        fragments=("go", "see"),
    )

    generated = await client.post(
        "/api/v1/reviews/periods/week/generate",
        json={"period_start": WEEK_START, "timezone": TZ},
        headers=_headers(token),
    )
    assert generated.status_code == 200
    body = generated.json()
    generated_at = body["generated_at"]
    assert {issue["pattern_key"] for issue in body["review"]["issues"]} == {
        "tense:go",
        "tense:see",
    }
    assert body["correction_count"] == 1
    assert body["error_count"] == 2

    recorded = await client.post(
        "/api/v1/reviews/periods/week/candidate",
        json={
            "period_start": WEEK_START,
            "timezone": TZ,
            "pattern_key": "tense:go",
            "action": "record",
        },
        headers=_headers(token),
    )
    assert recorded.status_code == 200
    recorded_body = recorded.json()
    by_key = {issue["pattern_key"]: issue for issue in recorded_body["review"]["issues"]}
    assert by_key["tense:go"]["review_action"] == "recorded"
    assert by_key["tense:go"]["knowledge_exists"] is True
    assert by_key["tense:go"]["knowledge_point_id"] is not None
    assert recorded_body["generated_at"] == generated_at
    assert recorded_body["correction_count"] == 1
    assert recorded_body["error_count"] == 2

    ignored = await client.post(
        "/api/v1/reviews/periods/week/candidate",
        json={
            "period_start": WEEK_START,
            "timezone": TZ,
            "pattern_key": "tense:see",
            "action": "ignore",
        },
        headers=_headers(token),
    )
    assert ignored.status_code == 200
    ignored_body = ignored.json()
    by_key = {issue["pattern_key"]: issue for issue in ignored_body["review"]["issues"]}
    assert by_key["tense:see"]["review_action"] == "ignored"
    assert by_key["tense:see"]["knowledge_exists"] is False
    assert by_key["tense:go"]["review_action"] == "recorded"
    assert ignored_body["generated_at"] == generated_at

    unknown = await client.post(
        "/api/v1/reviews/periods/week/candidate",
        json={
            "period_start": WEEK_START,
            "timezone": TZ,
            "pattern_key": "unknown:key",
            "action": "record",
        },
        headers=_headers(token),
    )
    assert unknown.status_code == 400
    assert unknown.json()["code"] == "REVIEW_CANDIDATE_INVALID"


async def test_week_month_independent_and_period_start_normalized(client):
    token = await _login(client)
    user_id = await get_user_id()
    llm = FakePeriodLLM()
    _override_llm(client, llm)
    # 2026-12-30 是周三，属于 2026-12-28 这一周
    await add_correction(
        user_id,
        "Wednesday I go to school.",
        datetime(2026, 12, 30, 2, 0, tzinfo=timezone.utc),
    )

    week = await client.get(
        "/api/v1/reviews/periods/week",
        params={"period_start": "2026-12-30", "timezone": TZ},
        headers=_headers(token),
    )
    assert week.status_code == 200
    week_body = week.json()
    assert week_body["period_start"] == WEEK_START
    assert week_body["period_end"] == "2027-01-03"
    assert week_body["review"] is None
    assert week_body["correction_count"] == 1

    generated_week = await client.post(
        "/api/v1/reviews/periods/week/generate",
        json={"period_start": "2026-12-30", "timezone": TZ},
        headers=_headers(token),
    )
    assert generated_week.status_code == 200
    assert generated_week.json()["period_start"] == WEEK_START
    assert generated_week.json()["review"] is not None

    month = await client.get(
        "/api/v1/reviews/periods/month",
        params={"period_start": "2026-12-15", "timezone": TZ},
        headers=_headers(token),
    )
    assert month.status_code == 200
    month_body = month.json()
    assert month_body["period"] == "month"
    assert month_body["period_start"] == MONTH_START
    assert month_body["period_end"] == "2026-12-31"
    assert month_body["review"] is None
    assert month_body["correction_count"] == 1

    generated_month = await client.post(
        "/api/v1/reviews/periods/month/generate",
        json={"period_start": "2026-12-15", "timezone": TZ},
        headers=_headers(token),
    )
    assert generated_month.status_code == 200
    month_generated_body = generated_month.json()
    assert month_generated_body["period_start"] == MONTH_START
    assert month_generated_body["review"] is not None
    assert month_generated_body["correction_count"] == 1

    week_again = await client.get(
        "/api/v1/reviews/periods/week",
        params={"period_start": WEEK_START, "timezone": TZ},
        headers=_headers(token),
    )
    assert week_again.status_code == 200
    assert week_again.json()["review"] is not None

    async with async_session_factory() as session:
        weekly_rows = await session.scalar(
            select(func.count()).select_from(WeeklyReview).where(
                WeeklyReview.user_id == user_id
            )
        )
        monthly_rows = await session.scalar(
            select(func.count()).select_from(MonthlyReview).where(
                MonthlyReview.user_id == user_id
            )
        )
    assert weekly_rows == 1
    assert monthly_rows == 1


async def test_history_no_corrections(client):
    token = await _login(client)
    response = await client.get(
        "/api/v1/reviews/periods/week/history",
        params={"timezone": TZ, "today": "2026-12-31", "limit": 10, "offset": 0},
        headers=_headers(token),
    )
    assert response.status_code == 200
    body = response.json()
    assert body["has_more"] is False
    assert body["next_offset"] is None
    assert body["items"] == [
        {
            "period_start": WEEK_START,
            "period_end": "2027-01-03",
            "status": "no_corrections",
            "correction_count": 0,
            "error_count": 0,
            "generated_at": None,
            "sedimented": 0,
            "candidate_total": 0,
        }
    ]


async def test_history_statuses_and_paging(client):
    token = await _login(client)
    user_id = await get_user_id()
    llm = FakePeriodLLM()
    _override_llm(client, llm)

    # 2026-12-14 周：有纠错但未复盘 → not_reviewed
    await add_correction(
        user_id,
        "Old week correction.",
        datetime(2026, 12, 16, 2, 0, tzinfo=timezone.utc),
    )
    # 2026-12-28 周：先生成并记录候选，再加纠错 → stale
    await add_correction(
        user_id,
        "Monday I go to school.",
        datetime(2026, 12, 28, 2, 0, tzinfo=timezone.utc),
    )
    generated = await client.post(
        "/api/v1/reviews/periods/week/generate",
        json={"period_start": WEEK_START, "timezone": TZ},
        headers=_headers(token),
    )
    assert generated.status_code == 200
    stale_generated_at = generated.json()["generated_at"]
    recorded = await client.post(
        "/api/v1/reviews/periods/week/candidate",
        json={
            "period_start": WEEK_START,
            "timezone": TZ,
            "pattern_key": "tense:go",
            "action": "record",
        },
        headers=_headers(token),
    )
    assert recorded.status_code == 200
    await add_correction(
        user_id,
        "Tuesday I go home.",
        datetime(2026, 12, 29, 2, 0, tzinfo=timezone.utc),
    )

    # 2027-01-04 当前周：生成后无新增 → reviewed
    await add_correction(
        user_id,
        "Current week I go to school.",
        datetime(2027, 1, 5, 2, 0, tzinfo=timezone.utc),
    )
    current = await client.post(
        "/api/v1/reviews/periods/week/generate",
        json={"period_start": "2027-01-04", "timezone": TZ},
        headers=_headers(token),
    )
    assert current.status_code == 200
    current_generated_at = current.json()["generated_at"]

    response = await client.get(
        "/api/v1/reviews/periods/week/history",
        params={"timezone": TZ, "today": "2027-01-05", "limit": 10, "offset": 0},
        headers=_headers(token),
    )
    assert response.status_code == 200
    body = response.json()
    assert body["has_more"] is False
    assert body["next_offset"] is None
    items = body["items"]
    assert [item["period_start"] for item in items] == [
        "2027-01-04",
        "2026-12-28",
        "2026-12-21",
        "2026-12-14",
    ]
    assert [item["period_end"] for item in items] == [
        "2027-01-10",
        "2027-01-03",
        "2026-12-27",
        "2026-12-20",
    ]
    assert [item["status"] for item in items] == [
        "reviewed",
        "stale",
        "no_corrections",
        "not_reviewed",
    ]
    assert items[0]["correction_count"] == 1
    assert items[0]["error_count"] == 1
    assert items[0]["generated_at"] is not None
    # 上周已记录同一 pattern_key，知识库已存在卡片也算已沉淀
    assert items[0]["sedimented"] == 1
    assert items[0]["candidate_total"] == 1

    assert items[1]["correction_count"] == 2
    assert items[1]["error_count"] == 2
    assert datetime.fromisoformat(
        items[1]["generated_at"].replace("Z", "+00:00")
    ) == datetime.fromisoformat(stale_generated_at.replace("Z", "+00:00"))
    assert items[1]["sedimented"] == 1
    assert items[1]["candidate_total"] == 1

    assert items[2]["correction_count"] == 0
    assert items[2]["error_count"] == 0
    assert items[2]["generated_at"] is None
    assert items[2]["sedimented"] == 0
    assert items[2]["candidate_total"] == 0

    assert items[3]["correction_count"] == 1
    assert items[3]["error_count"] == 1
    assert items[3]["generated_at"] is None
    assert items[3]["sedimented"] == 0
    assert items[3]["candidate_total"] == 0

    assert datetime.fromisoformat(
        items[0]["generated_at"].replace("Z", "+00:00")
    ) == datetime.fromisoformat(current_generated_at.replace("Z", "+00:00"))

    first_page = await client.get(
        "/api/v1/reviews/periods/week/history",
        params={"timezone": TZ, "today": "2027-01-05", "limit": 2, "offset": 0},
        headers=_headers(token),
    )
    first_body = first_page.json()
    assert [item["period_start"] for item in first_body["items"]] == [
        "2027-01-04",
        "2026-12-28",
    ]
    assert first_body["has_more"] is True
    assert first_body["next_offset"] == 2

    second_page = await client.get(
        "/api/v1/reviews/periods/week/history",
        params={"timezone": TZ, "today": "2027-01-05", "limit": 2, "offset": 2},
        headers=_headers(token),
    )
    second_body = second_page.json()
    assert [item["period_start"] for item in second_body["items"]] == [
        "2026-12-21",
        "2026-12-14",
    ]
    assert second_body["has_more"] is False
    assert second_body["next_offset"] is None

    too_large = await client.get(
        "/api/v1/reviews/periods/week/history",
        params={"timezone": TZ, "today": "2027-01-05", "limit": 51},
        headers=_headers(token),
    )
    assert too_large.status_code == 400


async def test_history_cross_year_week_grouping(client):
    token = await _login(client)
    user_id = await get_user_id()
    await add_correction(
        user_id,
        "New Year's Eve correction.",
        datetime(2026, 12, 31, 2, 0, tzinfo=timezone.utc),
    )

    response = await client.get(
        "/api/v1/reviews/periods/week/history",
        params={"timezone": TZ, "today": "2027-01-05"},
        headers=_headers(token),
    )
    assert response.status_code == 200
    items = response.json()["items"]
    assert [item["period_start"] for item in items] == [
        "2027-01-04",
        "2026-12-28",
    ]
    cross_year = items[1]
    assert cross_year["period_start"] == "2026-12-28"
    assert cross_year["period_end"] == "2027-01-03"
    assert cross_year["status"] == "not_reviewed"
    assert cross_year["correction_count"] == 1
    assert items[0]["status"] == "no_corrections"


async def test_history_monthly_independent_from_week(client):
    token = await _login(client)
    user_id = await get_user_id()
    llm = FakePeriodLLM()
    _override_llm(client, llm)
    await add_correction(
        user_id,
        "December 31 correction.",
        datetime(2026, 12, 31, 2, 0, tzinfo=timezone.utc),
    )

    generated = await client.post(
        "/api/v1/reviews/periods/month/generate",
        json={"period_start": "2026-12-15", "timezone": TZ},
        headers=_headers(token),
    )
    assert generated.status_code == 200
    recorded = await client.post(
        "/api/v1/reviews/periods/month/candidate",
        json={
            "period_start": MONTH_START,
            "timezone": TZ,
            "pattern_key": "tense:go",
            "action": "record",
        },
        headers=_headers(token),
    )
    assert recorded.status_code == 200

    month_history = await client.get(
        "/api/v1/reviews/periods/month/history",
        params={"timezone": TZ, "today": "2027-01-05"},
        headers=_headers(token),
    )
    assert month_history.status_code == 200
    month_items = month_history.json()["items"]
    assert [item["period_start"] for item in month_items] == [
        "2027-01-01",
        "2026-12-01",
    ]
    assert month_items[0]["status"] == "no_corrections"
    assert month_items[1]["status"] == "reviewed"
    assert month_items[1]["correction_count"] == 1
    assert month_items[1]["error_count"] == 1
    assert month_items[1]["generated_at"] is not None
    assert month_items[1]["sedimented"] == 1
    assert month_items[1]["candidate_total"] == 1

    week_history = await client.get(
        "/api/v1/reviews/periods/week/history",
        params={"timezone": TZ, "today": "2027-01-05"},
        headers=_headers(token),
    )
    assert week_history.status_code == 200
    week_items = week_history.json()["items"]
    assert [item["period_start"] for item in week_items] == [
        "2027-01-04",
        "2026-12-28",
    ]
    assert week_items[1]["status"] == "not_reviewed"
    assert week_items[1]["generated_at"] is None
    assert week_items[1]["sedimented"] == 0
    assert week_items[1]["candidate_total"] == 0


async def test_generate_conflict_returns_409(client):
    token = await _login(client)
    user_id = await get_user_id()
    llm = FakePeriodLLM()
    _override_llm(client, llm)
    await add_correction(
        user_id,
        "Monday lock test.",
        datetime(2026, 12, 28, 2, 0, tzinfo=timezone.utc),
    )
    lock_key = f"{user_id}:week:2026-12-28:{TZ}"
    async with async_session_factory() as holder:
        acquired = (
            await holder.execute(
                text("SELECT pg_try_advisory_lock(hashtext(:key))"),
                {"key": lock_key},
            )
        ).scalar()
        assert acquired is True
        try:
            response = await client.post(
                "/api/v1/reviews/periods/week/generate",
                json={"period_start": WEEK_START, "timezone": TZ},
                headers=_headers(token),
            )
            assert response.status_code == 409
            assert response.json()["code"] == "REVIEW_IN_PROGRESS"
            assert llm.calls == 0
        finally:
            await holder.execute(
                text("SELECT pg_advisory_unlock(hashtext(:key))"),
                {"key": lock_key},
            )
            await holder.commit()


async def test_generate_llm_error_mapping(client):
    token = await _login(client)
    user_id = await get_user_id()
    llm = FakePeriodLLM()
    _override_llm(client, llm)
    await add_correction(
        user_id,
        "Monday I go to school.",
        datetime(2026, 12, 28, 2, 0, tzinfo=timezone.utc),
    )

    llm.fail = LLMTimeoutError()
    timeout = await client.post(
        "/api/v1/reviews/periods/week/generate",
        json={"period_start": WEEK_START, "timezone": TZ},
        headers=_headers(token),
    )
    assert timeout.status_code == 504
    assert timeout.json()["code"] == "LLM_TIMEOUT"

    llm.fail = LLMUnavailableError()
    unavailable = await client.post(
        "/api/v1/reviews/periods/week/generate",
        json={"period_start": WEEK_START, "timezone": TZ},
        headers=_headers(token),
    )
    assert unavailable.status_code == 502
    assert unavailable.json()["code"] == "LLM_UNAVAILABLE"

    llm.fail = None
    llm.raw = "not json"
    invalid = await client.post(
        "/api/v1/reviews/periods/week/generate",
        json={"period_start": WEEK_START, "timezone": TZ},
        headers=_headers(token),
    )
    assert invalid.status_code == 502
    assert invalid.json()["code"] == "LLM_INVALID_RESPONSE"
    assert await _count_rows(WeeklyReview, user_id) == 0


async def test_history_excludes_future_periods_from_future_dated_corrections(client):
    token = await _login(client)
    user_id = await get_user_id()
    await add_correction(
        user_id,
        "Future correction.",
        datetime(2027, 2, 3, 2, 0, tzinfo=timezone.utc),
    )
    response = await client.get(
        "/api/v1/reviews/periods/week/history",
        params={"timezone": TZ, "today": "2027-01-05"},
        headers=_headers(token),
    )
    assert response.status_code == 200
    body = response.json()
    assert body["has_more"] is False
    assert [item["period_start"] for item in body["items"]] == ["2027-01-04"]
    assert body["items"][0]["status"] == "no_corrections"
