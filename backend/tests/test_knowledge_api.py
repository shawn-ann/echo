import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError

from app.core.security import hash_password
from app.db import async_session_factory
from app.models.review import KnowledgePoint, Mistake
from app.models.user import User, UserStatus


async def _login(client) -> str:
    response = await client.post(
        "/api/v1/auth/login", json={"username": "demo", "password": "demo1234"}
    )
    assert response.status_code == 200
    return response.json()["token"]


async def _demo_user_id() -> uuid.UUID:
    async with async_session_factory() as session:
        user = await session.scalar(select(User).where(User.username == "demo"))
        assert user is not None
        return user.id


async def _seed_card(
    user_id: uuid.UUID,
    title: str,
    last_seen: datetime,
    *,
    rule: str = "规则说明",
    pattern_key: str | None = None,
) -> KnowledgePoint:
    async with async_session_factory() as session:
        point = KnowledgePoint(
            user_id=user_id,
            pattern_key=pattern_key or f"k:{title}",
            title=title,
            rule=rule,
            error_type="时态错误",
            occurrence_count=1,
            instance_count=1,
            first_seen_at=last_seen,
            last_seen_at=last_seen,
        )
        session.add(point)
        await session.commit()
        await session.refresh(point)
        return point


async def test_list_sorted_by_last_seen(client):
    token = await _login(client)
    user_id = await _demo_user_id()
    now = datetime.now(timezone.utc)
    await _seed_card(user_id, "更早的规则", now - timedelta(days=2))
    await _seed_card(user_id, "最近记录的规则", now)

    response = await client.get(
        "/api/v1/knowledge-points", headers={"Authorization": f"Bearer {token}"}
    )
    assert response.status_code == 200
    body = response.json()
    assert [item["title"] for item in body["items"]] == ["最近记录的规则", "更早的规则"]
    assert body["total"] == 2
    assert body["items"][0]["instance_count"] == 1


async def test_list_search_matches_title_and_rule(client):
    token = await _login(client)
    user_id = await _demo_user_id()
    now = datetime.now(timezone.utc)
    await _seed_card(user_id, "冠词规则", now, rule="可数名词单数前要加 a/an")
    await _seed_card(user_id, "时态规则", now, rule="过去时间用过去式")

    response = await client.get(
        "/api/v1/knowledge-points",
        params={"q": "过去式"},
        headers={"Authorization": f"Bearer {token}"},
    )
    body = response.json()
    assert [item["title"] for item in body["items"]] == ["时态规则"]
    assert body["total"] == 1


async def test_list_pagination_does_not_overlap(client):
    token = await _login(client)
    user_id = await _demo_user_id()
    now = datetime.now(timezone.utc)
    for index in range(3):
        await _seed_card(user_id, f"规则{index}", now - timedelta(hours=index))

    first = (
        await client.get(
            "/api/v1/knowledge-points",
            params={"limit": 2, "offset": 0},
            headers={"Authorization": f"Bearer {token}"},
        )
    ).json()
    second = (
        await client.get(
            "/api/v1/knowledge-points",
            params={"limit": 2, "offset": 2},
            headers={"Authorization": f"Bearer {token}"},
        )
    ).json()

    assert len(first["items"]) == 2
    assert len(second["items"]) == 1
    assert not {item["id"] for item in first["items"]} & {
        item["id"] for item in second["items"]
    }


async def test_detail_404_for_other_user(client):
    token = await _login(client)
    async with async_session_factory() as session:
        other = User(
            username="other_user",
            password_hash=hash_password("demo1234"),
            status=UserStatus.active,
        )
        session.add(other)
        await session.commit()
        await session.refresh(other)
        point = KnowledgePoint(
            user_id=other.id,
            pattern_key="tense:other",
            title="别人的规则",
            rule="不应该看到",
            error_type="时态错误",
            occurrence_count=0,
            instance_count=0,
        )
        session.add(point)
        await session.commit()
        point_id = point.id

    response = await client.get(
        f"/api/v1/knowledge-points/{point_id}",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 404

    response = await client.get(
        f"/api/v1/knowledge-points/{point_id}/mistakes",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 404

    listed = await client.get(
        "/api/v1/knowledge-points", headers={"Authorization": f"Bearer {token}"}
    )
    assert listed.json()["total"] == 0


async def test_instances_sorted_desc_and_scoped_to_card(client):
    token = await _login(client)
    user_id = await _demo_user_id()
    now = datetime.now(timezone.utc)
    point = await _seed_card(user_id, "时态规则", now)
    other = await _seed_card(user_id, "冠词规则", now)

    async with async_session_factory() as session:
        for hours, fragment in ((2, "go"), (1, "study")):
            session.add(
                Mistake(
                    user_id=user_id,
                    knowledge_point_id=point.id,
                    correction_id=None,
                    error_type="时态错误",
                    source_text=f"Yesterday I {fragment}.",
                    fragment=fragment,
                    fix=f"{fragment}ed",
                    reason="过去式",
                    created_at=now - timedelta(hours=hours),
                )
            )
        session.add(
            Mistake(
                user_id=user_id,
                knowledge_point_id=other.id,
                correction_id=None,
                error_type="冠词错误",
                source_text="I bought book.",
                fragment="book",
                fix="a book",
                reason="缺冠词",
                created_at=now,
            )
        )
        await session.commit()

    response = await client.get(
        f"/api/v1/knowledge-points/{point.id}/mistakes",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 2
    assert [item["fragment"] for item in body["items"]] == ["study", "go"]


async def test_deleting_card_cascades_instances():
    user_id = await _demo_user_id()
    now = datetime.now(timezone.utc)
    point = await _seed_card(user_id, "级联删除规则", now)

    async with async_session_factory() as session:
        session.add(
            Mistake(
                user_id=user_id,
                knowledge_point_id=point.id,
                correction_id=None,
                error_type="时态错误",
                source_text="Yesterday I go.",
                fragment="go",
                fix="went",
                reason="过去式",
            )
        )
        await session.commit()

    async with async_session_factory() as session:
        await session.execute(delete(KnowledgePoint).where(KnowledgePoint.id == point.id))
        await session.commit()

    async with async_session_factory() as session:
        remaining = await session.scalar(
            select(func.count()).select_from(Mistake).where(Mistake.user_id == user_id)
        )
    assert remaining == 0


async def test_null_correction_instances_are_unique():
    user_id = await _demo_user_id()
    now = datetime.now(timezone.utc)
    point = await _seed_card(user_id, "空来源规则", now)

    def build():
        return Mistake(
            user_id=user_id,
            knowledge_point_id=point.id,
            correction_id=None,
            error_type="时态错误",
            source_text="Yesterday I go.",
            fragment="go",
            fix="went",
            reason="过去式",
        )

    async with async_session_factory() as session:
        session.add(build())
        await session.commit()

    async with async_session_factory() as session:
        session.add(build())
        with pytest.raises(IntegrityError):
            await session.commit()


async def test_list_returns_example_when_present(client):
    token = await _login(client)
    user_id = await _demo_user_id()
    point = await _seed_card(user_id, "带示范的规则", datetime.now(timezone.utc))

    async with async_session_factory() as session:
        row = await session.get(KnowledgePoint, point.id)
        assert row is not None
        row.example = {"text": "We visited the museum last weekend.", "note": "last weekend 用过去式"}
        await session.commit()

    body = (
        await client.get(
            "/api/v1/knowledge-points", headers={"Authorization": f"Bearer {token}"}
        )
    ).json()
    assert body["items"][0]["example"]["text"] == "We visited the museum last weekend."
