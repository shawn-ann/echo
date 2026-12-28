import copy
import json
from datetime import date, datetime, timezone

import pytest
from sqlalchemy import func, select

from app.db import async_session_factory
from app.models.review import KnowledgePoint, Mistake, MonthlyReview, WeeklyReview
from app.services.period_review_service import (
    apply_period_candidate,
    generate_period_review,
)
from tests.review_helpers import add_correction, get_card, get_user_id

TZ = "Asia/Shanghai"
WEEK_START = date(2026, 12, 28)
MONTH_START = date(2026, 12, 1)


def _data(messages):
    return json.loads(
        messages[1]["content"]
        .split("---BEGIN DATA---", 1)[1]
        .split("---END DATA---", 1)[0]
    )


def _issue(pattern_key, source, fragment="go", fix="goed", count=1):
    return {
        "pattern_key": pattern_key,
        "type": "时态错误",
        "title": "过去时间要用过去式",
        "rule": "出现过去时间词时谓语用过去式。",
        "count": count,
        "advice": "复习过去式。",
        "examples": [{"source": source, "fragment": fragment, "fix": fix}],
    }


def _summary(issues):
    return json.dumps(
        {"overview": "本周期主要问题是时态。", "issues": issues, "suggestions": ["练习过去式"]},
        ensure_ascii=False,
    )


class FakePeriodLLM:
    def __init__(self, responder=None):
        self.responder = responder

    async def complete(self, messages, **kwargs):
        if self.responder is not None:
            return self.responder(messages)
        data = _data(messages)
        corrections = data.get("corrections", [])
        issues = []
        if corrections:
            first = corrections[0]
            error = (first.get("errors") or [{}])[0]
            issues = [
                _issue(
                    "tense:past-time-base-verb",
                    first["source"],
                    fragment=error.get("fragment", ""),
                    fix=error.get("fix", ""),
                    count=len(corrections),
                )
            ]
        return _summary(issues)


async def test_candidate_record_creates_card_and_mistakes_idempotently():
    user_id = await get_user_id()
    await add_correction(
        user_id,
        "Yesterday I go to school.",
        datetime(2026, 12, 28, 2, 0, tzinfo=timezone.utc),
    )

    async with async_session_factory() as session:
        review, _count, _errors, _days = await generate_period_review(
            session, user_id, "week", WEEK_START, TZ, FakePeriodLLM()
        )
        generated_at = review.generated_at
        correction_count = review.correction_count
        error_count = review.error_count

        updated = await apply_period_candidate(
            session,
            user_id,
            "week",
            WEEK_START,
            TZ,
            pattern_key="tense:past-time-base-verb",
            action="record",
        )
        point = await get_card(session, user_id)
        assert point is not None
        assert point.instance_count == 1
        assert point.occurrence_count == 1
        issue = updated.summary["issues"][0]
        assert issue["review_action"] == "recorded"
        assert issue["knowledge_exists"] is True
        assert issue["knowledge_point_id"] == str(point.id)
        assert updated.generated_at == generated_at
        assert updated.correction_count == correction_count
        assert updated.error_count == error_count
        point_id = point.id

        # 重复记录不产生重复 mistake 实例
        await apply_period_candidate(
            session,
            user_id,
            "week",
            WEEK_START,
            TZ,
            pattern_key="tense:past-time-base-verb",
            action="record",
        )
        stored = (
            await session.execute(
                select(func.count(Mistake.id)).where(
                    Mistake.knowledge_point_id == point_id
                )
            )
        ).scalar()
        assert stored == 1
        await session.refresh(point)
        assert point.instance_count == 1
        assert point.occurrence_count == 1
        await session.refresh(updated)
        assert updated.generated_at == generated_at

        with pytest.raises(ValueError):
            await apply_period_candidate(
                session,
                user_id,
                "week",
                WEEK_START,
                TZ,
                pattern_key="unknown:key",
                action="record",
            )


class FakeTwoKeysLLM:
    def __init__(self, source):
        self.source = source

    async def complete(self, messages, **kwargs):
        if "TASK: PERIOD_REVIEW_MERGE" in messages[0]["content"]:
            data = _data(messages)
            issues = []
            for partial in data["partial_summaries"]:
                issues.extend(partial.get("issues", []))
            return _summary(issues)
        return _summary(
            [
                _issue("tense:go", self.source, fragment="go", fix="goed"),
                _issue("tense:see", self.source, fragment="see", fix="seeed"),
            ]
        )


async def test_candidate_ignore_and_regenerate_reset():
    user_id = await get_user_id()
    source = "Monday I go to school and see a cat."
    await add_correction(
        user_id,
        source,
        datetime(2026, 12, 28, 2, 0, tzinfo=timezone.utc),
        fragments=("go", "see"),
    )

    async with async_session_factory() as session:
        await generate_period_review(
            session, user_id, "week", WEEK_START, TZ, FakeTwoKeysLLM(source)
        )
        await apply_period_candidate(
            session,
            user_id,
            "week",
            WEEK_START,
            TZ,
            pattern_key="tense:go",
            action="record",
        )
        ignored = await apply_period_candidate(
            session,
            user_id,
            "week",
            WEEK_START,
            TZ,
            pattern_key="tense:see",
            action="ignore",
        )
        by_key = {item["pattern_key"]: item for item in ignored.summary["issues"]}
        assert by_key["tense:see"]["review_action"] == "ignored"
        assert by_key["tense:see"]["knowledge_exists"] is False
        assert await get_card(session, user_id, "tense:see") is None

        regenerated, _count, _errors, _days = await generate_period_review(
            session, user_id, "week", WEEK_START, TZ, FakeTwoKeysLLM(source)
        )
        by_key = {item["pattern_key"]: item for item in regenerated.summary["issues"]}
        assert by_key["tense:go"]["review_action"] == "recorded"
        assert by_key["tense:go"]["knowledge_exists"] is True
        assert by_key["tense:go"]["knowledge_point_id"] is not None
        assert by_key["tense:see"]["review_action"] == "none"
        assert by_key["tense:see"]["knowledge_exists"] is False


async def test_weekly_candidate_does_not_touch_monthly():
    user_id = await get_user_id()
    await add_correction(
        user_id,
        "December Monday I go to school.",
        datetime(2026, 12, 28, 2, 0, tzinfo=timezone.utc),
    )

    async with async_session_factory() as session:
        await generate_period_review(
            session, user_id, "week", WEEK_START, TZ, FakePeriodLLM()
        )
        await generate_period_review(
            session, user_id, "month", MONTH_START, TZ, FakePeriodLLM()
        )
        monthly = await session.scalar(
            select(MonthlyReview).where(
                MonthlyReview.user_id == user_id,
                MonthlyReview.month_start == MONTH_START,
                MonthlyReview.timezone == TZ,
            )
        )
        assert monthly is not None
        before_summary = copy.deepcopy(monthly.summary)
        before_generated_at = monthly.generated_at
        before_counts = (monthly.correction_count, monthly.error_count)
        before_source = (monthly.source_last_at, monthly.source_max_correction_id)
        monthly_id = monthly.id

        await apply_period_candidate(
            session,
            user_id,
            "week",
            WEEK_START,
            TZ,
            pattern_key="tense:past-time-base-verb",
            action="record",
        )

        await session.refresh(monthly)
        assert monthly.id == monthly_id
        assert monthly.summary == before_summary
        assert monthly.generated_at == before_generated_at
        assert (monthly.correction_count, monthly.error_count) == before_counts
        assert (monthly.source_last_at, monthly.source_max_correction_id) == before_source


async def test_unknown_action_and_missing_row_raise():
    user_id = await get_user_id()
    async with async_session_factory() as session:
        with pytest.raises(ValueError):
            await apply_period_candidate(
                session,
                user_id,
                "week",
                WEEK_START,
                TZ,
                pattern_key="tense:past-time-base-verb",
                action="record",
            )

    await add_correction(
        user_id,
        "Monday I go to school.",
        datetime(2026, 12, 28, 2, 0, tzinfo=timezone.utc),
    )
    async with async_session_factory() as session:
        await generate_period_review(
            session, user_id, "week", WEEK_START, TZ, FakePeriodLLM()
        )
        with pytest.raises(ValueError):
            await apply_period_candidate(
                session,
                user_id,
                "week",
                WEEK_START,
                TZ,
                pattern_key="tense:past-time-base-verb",
                action="unknown",
            )
        with pytest.raises(ValueError):
            await apply_period_candidate(
                session,
                user_id,
                "week",
                WEEK_START,
                TZ,
                pattern_key="missing:key",
                action="record",
            )
