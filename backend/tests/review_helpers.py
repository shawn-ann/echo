import json
import uuid
from datetime import datetime

from sqlalchemy import func, select

from app.db import async_session_factory
from app.models.correction import Correction
from app.models.review import KnowledgePoint
from app.models.user import User


class FakeReviewLLM:
    """始终返回同一个 pattern_key，便于验证聚合与去重。"""

    def __init__(self, fragments: tuple[str, ...] = ("go",)) -> None:
        self.fragments = fragments
        self.calls = 0

    async def complete(self, messages, **kwargs):
        self.calls += 1
        data = json.loads(
            messages[1]["content"]
            .split("---BEGIN DATA---", 1)[1]
            .split("---END DATA---", 1)[0]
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
                            {
                                "source": source,
                                "fragment": fragment,
                                "fix": f"{fragment}ed",
                            }
                            for source in sources[:3]
                            for fragment in self.fragments
                        ],
                    }
                ],
                "suggestions": ["练习过去式"],
            },
            ensure_ascii=False,
        )


async def get_user_id(username: str = "demo") -> uuid.UUID:
    async with async_session_factory() as session:
        user = await session.scalar(select(User).where(User.username == username))
        assert user is not None
        return user.id


async def add_correction(
    user_id: uuid.UUID,
    source: str,
    created_at: datetime,
    fragments: tuple[str, ...] = ("go",),
) -> uuid.UUID:
    async with async_session_factory() as session:
        correction = Correction(
            user_id=user_id,
            mode="correction",
            source_text=source,
            report={
                "schema_version": 1,
                "errors": [
                    {
                        "severity": "Major",
                        "fragment": fragment,
                        "type": "时态错误",
                        "reason": f"{fragment} 应用过去式",
                        "fix": f"{fragment}ed",
                    }
                    for fragment in fragments
                ],
                "rewrites": [],
            },
            schema_version=1,
            duration_ms=1000,
            created_at=created_at,
        )
        session.add(correction)
        await session.commit()
        return correction.id


async def get_card(
    session, user_id: uuid.UUID, pattern_key: str = "tense:past-time-base-verb"
) -> KnowledgePoint | None:
    return await session.scalar(
        select(KnowledgePoint).where(
            KnowledgePoint.user_id == user_id,
            KnowledgePoint.pattern_key == pattern_key,
        )
    )


async def count_cards(session, user_id: uuid.UUID) -> int:
    return (
        await session.scalar(
            select(func.count()).select_from(KnowledgePoint).where(
                KnowledgePoint.user_id == user_id
            )
        )
    ) or 0
