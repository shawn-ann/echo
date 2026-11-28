import json
import uuid
from datetime import date, datetime, timezone

from sqlalchemy import select

from app.db import async_session_factory
from app.models.correction import Correction
from app.models.review import KnowledgePoint
from app.models.user import User
from app.services.review_service import (
    apply_candidate,
    generate_daily_review,
    get_daily_review,
)

TODAY = date.today()


class FakeReviewLLM:
    def __init__(self) -> None:
        self.calls = 0

    async def complete(self, messages, **kwargs):
        self.calls += 1
        data = json.loads(
            messages[1]["content"].split("---BEGIN DATA---", 1)[1].split("---END DATA---", 1)[0]
        )
        sources = [item["source"] for item in data["corrections"]]
        return json.dumps(
            {
                "overview": "今天主要问题是时态。",
                "issues": [
                    {
                        "pattern_key": "tense:past-time-base-verb",
                        "type": "时态错误",
                        "title": "过去时间要用过去式",
                        "rule": "出现 yesterday 等过去时间词时，谓语用过去式。",
                        "count": len(sources),
                        "advice": "复习过去时间词后的动词形式。",
                        "examples": [
                            {"source": source, "fragment": "go", "fix": "went"}
                            for source in sources[:3]
                        ],
                    }
                ],
                "suggestions": ["练习过去式"],
            },
            ensure_ascii=False,
        )


async def _user_id() -> uuid.UUID:
    async with async_session_factory() as session:
        user = await session.scalar(select(User).where(User.username == "demo"))
        assert user is not None
        return user.id


async def _add_correction(user_id: uuid.UUID, source: str, created_at: datetime):
    async with async_session_factory() as session:
        session.add(
            Correction(
                user_id=user_id,
                mode="correction",
                source_text=source,
                report={
                    "schema_version": 1,
                    "errors": [
                        {
                            "severity": "Major",
                            "fragment": "go",
                            "type": "时态错误",
                            "reason": "过去时间用过去式",
                            "fix": "went",
                        }
                    ],
                    "rewrites": [],
                },
                schema_version=1,
                duration_ms=1000,
                created_at=created_at,
            )
        )
        await session.commit()


async def test_generate_review_cache_and_stale():
    user_id = await _user_id()
    now = datetime.now(timezone.utc)
    await _add_correction(user_id, "Yesterday I go to school.", now)
    await _add_correction(user_id, "Last week I go to the park.", now)

    async with async_session_factory() as session:
        llm = FakeReviewLLM()
        review, count, errors = await generate_daily_review(
            session, user_id, TODAY, "Asia/Shanghai", llm
        )
        assert count == 2
        assert errors == 2
        assert len(review.summary["issues"]) == 1
        assert review.summary["issues"][0]["count"] == 2
        assert review.summary["issues"][0]["status"] == "pending"

        cached, count2, _errors, stale = await get_daily_review(
            session, user_id, TODAY, "Asia/Shanghai"
        )
        assert cached is not None
        assert count2 == 2
        assert stale is False

        await _add_correction(user_id, "Yesterday I go home.", now)
        _cached, count3, _errors, stale2 = await get_daily_review(
            session, user_id, TODAY, "Asia/Shanghai"
        )
        assert count3 == 3
        assert stale2 is True


async def test_add_candidate_to_knowledge_base_and_mistakes():
    user_id = await _user_id()
    await _add_correction(
        user_id, "Yesterday I go to school.", datetime.now(timezone.utc)
    )
    async with async_session_factory() as session:
        review, _count, _errors = await generate_daily_review(
            session, user_id, TODAY, "Asia/Shanghai", FakeReviewLLM()
        )
        updated = await apply_candidate(
            session, user_id, TODAY, "Asia/Shanghai", 0, "knowledge"
        )
        assert updated.summary["issues"][0]["status"] == "added"
        point = await session.scalar(
            select(KnowledgePoint).where(
                KnowledgePoint.user_id == user_id,
                KnowledgePoint.pattern_key == "tense:past-time-base-verb",
            )
        )
        assert point is not None
        assert point.occurrence_count == 1

    async with async_session_factory() as session:
        review = await apply_candidate(
            session, user_id, TODAY, "Asia/Shanghai", 0, "mistakes"
        )
        assert review.summary["issues"][0]["status"] == "mistakes"
