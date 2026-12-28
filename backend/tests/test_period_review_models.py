from datetime import date

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.db import async_session_factory
from app.models import MonthlyReview, WeeklyReview
from app.models.user import User


async def _demo_user_id():
    async with async_session_factory() as session:
        user = await session.scalar(select(User).where(User.username == "demo"))
        assert user is not None
        return user.id


async def test_weekly_review_persists_unique_per_week():
    user_id = await _demo_user_id()

    async with async_session_factory() as session:
        review = WeeklyReview(
            user_id=user_id,
            week_start=date(2026, 12, 28),
            timezone="Asia/Shanghai",
            summary={"overview": "x", "issues": [], "suggestions": []},
        )
        session.add(review)
        await session.commit()

    async with async_session_factory() as session:
        persisted = await session.scalar(
            select(WeeklyReview).where(
                WeeklyReview.user_id == user_id,
                WeeklyReview.week_start == date(2026, 12, 28),
            )
        )
        assert persisted is not None
        assert persisted.generated_at is not None

    async with async_session_factory() as session:
        duplicate = WeeklyReview(
            user_id=user_id,
            week_start=date(2026, 12, 28),
            timezone="Asia/Shanghai",
            summary={"overview": "x", "issues": [], "suggestions": []},
        )
        session.add(duplicate)
        with pytest.raises(IntegrityError):
            await session.commit()


async def test_monthly_review_persists_unique_per_month():
    user_id = await _demo_user_id()

    async with async_session_factory() as session:
        review = MonthlyReview(
            user_id=user_id,
            month_start=date(2026, 12, 1),
            timezone="Asia/Shanghai",
            summary={"overview": "x", "issues": [], "suggestions": []},
        )
        session.add(review)
        await session.commit()

    async with async_session_factory() as session:
        persisted = await session.scalar(
            select(MonthlyReview).where(
                MonthlyReview.user_id == user_id,
                MonthlyReview.month_start == date(2026, 12, 1),
            )
        )
        assert persisted is not None
        assert persisted.generated_at is not None

    async with async_session_factory() as session:
        duplicate = MonthlyReview(
            user_id=user_id,
            month_start=date(2026, 12, 1),
            timezone="Asia/Shanghai",
            summary={"overview": "x", "issues": [], "suggestions": []},
        )
        session.add(duplicate)
        with pytest.raises(IntegrityError):
            await session.commit()
