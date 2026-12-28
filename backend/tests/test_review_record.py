import asyncio
from datetime import datetime, timedelta, timezone

from sqlalchemy import distinct, func, select

from app.db import async_session_factory
from app.models.review import DailyReview, Mistake
from app.schemas.review import ReviewSummary
from app.services.review_service import apply_candidate, generate_daily_review
from tests.review_helpers import (
    FakeReviewLLM,
    add_correction,
    count_cards,
    get_card,
    get_user_id,
)

TZ = "Asia/Shanghai"


async def test_record_creates_card_and_instances():
    user_id = await get_user_id()
    await add_correction(
        user_id, "Yesterday I go and study.", datetime.now(timezone.utc), ("go", "study")
    )

    async with async_session_factory() as session:
        await generate_daily_review(
            session, user_id, datetime.now(timezone.utc).date(), TZ, FakeReviewLLM(("go", "study"))
        )
        updated = await apply_candidate(
            session, user_id, datetime.now(timezone.utc).date(), TZ, 0, "record"
        )

        point = await get_card(session, user_id)
        assert point is not None
        assert point.instance_count == 2
        assert point.occurrence_count == 1  # 同一句里的两个片段只算一次
        assert updated.summary["issues"][0]["status"] == "recorded"


async def test_record_is_idempotent():
    user_id = await get_user_id()
    today = datetime.now(timezone.utc).date()
    await add_correction(user_id, "Yesterday I go to school.", datetime.now(timezone.utc))

    async with async_session_factory() as session:
        await generate_daily_review(session, user_id, today, TZ, FakeReviewLLM())
        await apply_candidate(session, user_id, today, TZ, 0, "record")
        await apply_candidate(session, user_id, today, TZ, 0, "record")

        point = await get_card(session, user_id)
        assert point is not None
        assert point.instance_count == 1
        assert point.occurrence_count == 1


async def test_record_appends_across_days_and_updates_last_seen():
    user_id = await get_user_id()
    now = datetime.now(timezone.utc)
    today = now.date()
    yesterday = today - timedelta(days=1)

    await add_correction(user_id, "Yesterday I go home.", now - timedelta(days=1))
    await add_correction(user_id, "Yesterday I go to school.", now)

    async with async_session_factory() as session:
        await generate_daily_review(session, user_id, yesterday, TZ, FakeReviewLLM())
        await apply_candidate(session, user_id, yesterday, TZ, 0, "record")
        first = await get_card(session, user_id)
        assert first is not None
        first_last_seen = first.last_seen_at

        await generate_daily_review(session, user_id, today, TZ, FakeReviewLLM())
        updated = await apply_candidate(session, user_id, today, TZ, 0, "record")

        point = await get_card(session, user_id)
        assert point is not None
        assert point.instance_count == 2
        assert point.occurrence_count == 2
        assert point.last_seen_at > first_last_seen
        stored = (
            await session.execute(
                select(
                    func.count(Mistake.id),
                    func.count(distinct(Mistake.correction_id)),
                ).where(Mistake.knowledge_point_id == point.id)
            )
        ).one()
        assert (point.instance_count, point.occurrence_count) == (stored[0], stored[1])
        assert updated.summary["issues"][0]["status"] == "recorded"


async def test_ignore_marks_status_only():
    user_id = await get_user_id()
    today = datetime.now(timezone.utc).date()
    await add_correction(user_id, "Yesterday I go to school.", datetime.now(timezone.utc))

    async with async_session_factory() as session:
        await generate_daily_review(session, user_id, today, TZ, FakeReviewLLM())
        updated = await apply_candidate(session, user_id, today, TZ, 0, "ignore")

        assert updated.summary["issues"][0]["status"] == "ignored"
        assert await count_cards(session, user_id) == 0


class FakeExampleLLM:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.calls = 0
        self.messages: list[list[dict[str, str]]] = []

    async def complete(self, messages, **kwargs):
        self.calls += 1
        self.messages.append(messages)
        if self.fail:
            raise RuntimeError("boom")
        return '{"text": "We visited the museum last weekend.", "note": "last weekend 用过去式"}'


async def test_new_card_generates_example_once():
    user_id = await get_user_id()
    today = datetime.now(timezone.utc).date()
    await add_correction(user_id, "Yesterday I go to school.", datetime.now(timezone.utc))

    async with async_session_factory() as session:
        await generate_daily_review(session, user_id, today, TZ, FakeReviewLLM())
        llm = FakeExampleLLM()
        await apply_candidate(session, user_id, today, TZ, 0, "record", llm=llm)
        point = await get_card(session, user_id)
        assert point is not None
        assert point.example == {
            "text": "We visited the museum last weekend.",
            "note": "last weekend 用过去式",
        }
        assert llm.calls == 1

        # 同一规则再次记录：不重新生成，也不覆盖已有示范
        await apply_candidate(session, user_id, today, TZ, 0, "record", llm=llm)
        await session.refresh(point)
        assert llm.calls == 1
        assert point.example["text"] == "We visited the museum last weekend."


async def test_example_failure_does_not_block_record():
    user_id = await get_user_id()
    today = datetime.now(timezone.utc).date()
    await add_correction(user_id, "Yesterday I go to school.", datetime.now(timezone.utc))

    async with async_session_factory() as session:
        await generate_daily_review(session, user_id, today, TZ, FakeReviewLLM())
        updated = await apply_candidate(
            session, user_id, today, TZ, 0, "record", llm=FakeExampleLLM(fail=True)
        )
        point = await get_card(session, user_id)
        assert point is not None
        assert point.example is None
        assert updated.summary["issues"][0]["status"] == "recorded"


class SlowExampleLLM:
    async def complete(self, messages, **kwargs):
        await asyncio.sleep(0.5)
        return '{"text": "We visited the museum last weekend.", "note": "太慢"}'


async def test_example_timeout_does_not_block_record(monkeypatch):
    monkeypatch.setattr(
        "app.services.review_service.EXAMPLE_TIMEOUT_SECONDS", 0.05
    )
    user_id = await get_user_id()
    today = datetime.now(timezone.utc).date()
    await add_correction(user_id, "Yesterday I go to school.", datetime.now(timezone.utc))

    async with async_session_factory() as session:
        await generate_daily_review(session, user_id, today, TZ, FakeReviewLLM())
        updated = await apply_candidate(
            session, user_id, today, TZ, 0, "record", llm=SlowExampleLLM()
        )
        point = await get_card(session, user_id)
        assert updated.summary["issues"][0]["status"] == "recorded"
        assert point is not None
        assert point.instance_count == 1
        assert point.example is None


async def test_record_via_api_without_llm_config(monkeypatch, client):
    from app.services import llm_client as module

    class Settings:
        LLM_MODE = ""
        LLM_BASE_URL = ""
        LLM_API_KEY = ""

    monkeypatch.setattr(module, "get_settings", lambda: Settings())

    user_id = await get_user_id()
    today = datetime.now(timezone.utc).date()
    await add_correction(user_id, "Yesterday I go home.", datetime.now(timezone.utc))
    async with async_session_factory() as session:
        await generate_daily_review(session, user_id, today, TZ, FakeReviewLLM())

    login = await client.post(
        "/api/v1/auth/login", json={"username": "demo", "password": "demo1234"}
    )
    token = login.json()["token"]
    response = await client.post(
        "/api/v1/reviews/daily/candidate",
        json={"date": today.isoformat(), "timezone": TZ, "index": 0, "action": "record"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 200
    assert response.json()["review"]["issues"][0]["status"] == "recorded"


async def test_daily_summary_commit_failure_rolls_back_card_and_mistakes(monkeypatch):
    import pytest

    user_id = await get_user_id()
    today = datetime.now(timezone.utc).date()
    await add_correction(user_id, "Yesterday I go to school.", datetime.now(timezone.utc))

    async with async_session_factory() as session:
        review, _c, _e = await generate_daily_review(
            session, user_id, today, TZ, FakeReviewLLM()
        )
        before_summary = dict(review.summary)
        before_updated_at = review.updated_at

        def boom(self, *args, **kwargs):
            raise RuntimeError("summary commit failure")

        monkeypatch.setattr(ReviewSummary, "model_dump", boom)
        with pytest.raises(RuntimeError, match="summary commit failure"):
            await apply_candidate(session, user_id, today, TZ, 0, "record")

        card = await get_card(session, user_id)
        assert card is None
        mistakes = (
            await session.execute(
                select(func.count(Mistake.id)).where(Mistake.user_id == user_id)
            )
        ).scalar()
        assert mistakes == 0
        row = await session.scalar(
            select(DailyReview).where(
                DailyReview.user_id == user_id,
                DailyReview.review_date == today,
                DailyReview.timezone == TZ,
            )
        )
        assert row is not None
        await session.refresh(row)
        assert row.summary == before_summary
        assert row.updated_at == before_updated_at
        assert row.summary["issues"][0]["status"] == "pending"
