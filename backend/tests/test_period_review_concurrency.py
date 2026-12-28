import asyncio
import copy
import json
from datetime import date, datetime, timezone

import pytest
from sqlalchemy import select

from app.db import async_session_factory
from app.models.review import WeeklyReview
from app.services.period_review_service import (
    apply_period_candidate,
    generate_period_review,
)
from tests.review_helpers import add_correction, get_card, get_user_id

TZ = "Asia/Shanghai"
WEEK_START = date(2026, 12, 28)
SOURCE = "Monday I go to school and see a cat."


def _data(messages):
    return json.loads(
        messages[1]["content"]
        .split("---BEGIN DATA---", 1)[1]
        .split("---END DATA---", 1)[0]
    )


def _issue(pattern_key, fragment, fix):
    return {
        "pattern_key": pattern_key,
        "type": "时态错误",
        "title": "过去时间要用过去式",
        "rule": "出现过去时间词时谓语用过去式。",
        "count": 1,
        "advice": "复习过去式。",
        "examples": [
            {"source": SOURCE, "fragment": fragment, "fix": fix},
        ],
    }


def _summary(issues):
    return json.dumps(
        {
            "overview": "本周期主要问题是时态。",
            "issues": issues,
            "suggestions": ["练习过去式"],
        },
        ensure_ascii=False,
    )


def _two_keys(messages):
    return _summary(
        [
            _issue("tense:go", "go", "goed"),
            _issue("tense:see", "see", "seed"),
        ]
    )


def _one_new_key(messages):
    return _summary([_issue("tense:new", "go", "goed")])


class FakeLLM:
    def __init__(self, responder):
        self.responder = responder

    async def complete(self, messages, **kwargs):
        return self.responder(messages)


class GatedLLM:
    def __init__(self, responder, entered: asyncio.Event, release: asyncio.Event, fail=False):
        self.responder = responder
        self.entered = entered
        self.release = release
        self.fail = fail

    async def complete(self, messages, **kwargs):
        self.entered.set()
        await self.release.wait()
        if self.fail:
            raise RuntimeError("llm failed")
        return self.responder(messages)


async def _row(user_id):
    async with async_session_factory() as session:
        return await session.scalar(
            select(WeeklyReview).where(
                WeeklyReview.user_id == user_id,
                WeeklyReview.week_start == WEEK_START,
                WeeklyReview.timezone == TZ,
            )
        )


async def test_candidate_actions_during_generation_are_preserved():
    user_id = await get_user_id()
    await add_correction(
        user_id,
        SOURCE,
        datetime(2026, 12, 28, 2, 0, tzinfo=timezone.utc),
        fragments=("go", "see"),
    )
    async with async_session_factory() as session:
        await generate_period_review(
            session, user_id, "week", WEEK_START, TZ, FakeLLM(_two_keys)
        )

    entered = asyncio.Event()
    release = asyncio.Event()
    gated = GatedLLM(_two_keys, entered, release)

    async def run_generation():
        async with async_session_factory() as session:
            return await generate_period_review(
                session, user_id, "week", WEEK_START, TZ, gated
            )

    task = asyncio.create_task(run_generation())
    await asyncio.wait_for(entered.wait(), timeout=5)
    try:
        async with async_session_factory() as session:
            recorded = await apply_period_candidate(
                session,
                user_id,
                "week",
                WEEK_START,
                TZ,
                pattern_key="tense:go",
                action="record",
            )
            assert recorded.summary["issues"][0]["review_action"] == "recorded"
            ignored = await apply_period_candidate(
                session,
                user_id,
                "week",
                WEEK_START,
                TZ,
                pattern_key="tense:see",
                action="ignore",
            )
            assert ignored.summary["issues"][1]["review_action"] == "ignored"
    finally:
        release.set()

    regenerated, _count, _errors, _days = await task
    by_key = {item["pattern_key"]: item for item in regenerated.summary["issues"]}
    assert by_key["tense:go"]["review_action"] == "recorded"
    assert by_key["tense:go"]["knowledge_exists"] is True
    assert by_key["tense:go"]["knowledge_point_id"] is not None
    assert by_key["tense:see"]["review_action"] == "ignored"
    assert by_key["tense:see"]["knowledge_exists"] is False
    async with async_session_factory() as session:
        card = await get_card(session, user_id, "tense:go")
        assert card is not None


async def test_candidate_after_generation_reads_fresh_snapshot():
    user_id = await get_user_id()
    await add_correction(
        user_id,
        SOURCE,
        datetime(2026, 12, 28, 2, 0, tzinfo=timezone.utc),
        fragments=("go", "see"),
    )
    async with async_session_factory() as session:
        await generate_period_review(
            session, user_id, "week", WEEK_START, TZ, FakeLLM(_two_keys)
        )

    async with async_session_factory() as stale_session:
        stale_row = await stale_session.scalar(
            select(WeeklyReview).where(
                WeeklyReview.user_id == user_id,
                WeeklyReview.week_start == WEEK_START,
                WeeklyReview.timezone == TZ,
            )
        )
        assert stale_row is not None
        assert {item["pattern_key"] for item in stale_row.summary["issues"]} == {
            "tense:go",
            "tense:see",
        }

        async with async_session_factory() as gen_session:
            await generate_period_review(
                gen_session, user_id, "week", WEEK_START, TZ, FakeLLM(_one_new_key)
            )

        updated = await apply_period_candidate(
            stale_session,
            user_id,
            "week",
            WEEK_START,
            TZ,
            pattern_key="tense:new",
            action="record",
        )
        issue = updated.summary["issues"][0]
        assert issue["pattern_key"] == "tense:new"
        assert issue["review_action"] == "recorded"
        assert issue["knowledge_point_id"] is not None


async def test_generation_failure_preserves_candidate_committed_during_window():
    user_id = await get_user_id()
    await add_correction(
        user_id,
        SOURCE,
        datetime(2026, 12, 28, 2, 0, tzinfo=timezone.utc),
        fragments=("go", "see"),
    )
    async with async_session_factory() as session:
        initial, _c, _e, _d = await generate_period_review(
            session, user_id, "week", WEEK_START, TZ, FakeLLM(_two_keys)
        )
        old_generated_at = initial.generated_at
        old_snapshot = copy.deepcopy(initial.summary)

    entered = asyncio.Event()
    release = asyncio.Event()
    gated = GatedLLM(_two_keys, entered, release, fail=True)

    async def run_generation():
        async with async_session_factory() as session:
            return await generate_period_review(
                session, user_id, "week", WEEK_START, TZ, gated
            )

    task = asyncio.create_task(run_generation())
    await asyncio.wait_for(entered.wait(), timeout=5)
    try:
        async with async_session_factory() as session:
            await apply_period_candidate(
                session,
                user_id,
                "week",
                WEEK_START,
                TZ,
                pattern_key="tense:go",
                action="record",
            )
    finally:
        release.set()

    with pytest.raises(RuntimeError, match="llm failed"):
        await task

    row = await _row(user_id)
    assert row is not None
    assert row.generated_at == old_generated_at
    expected = copy.deepcopy(old_snapshot)
    for item in expected["issues"]:
        if item["pattern_key"] == "tense:go":
            item["review_action"] = "recorded"
            item["knowledge_exists"] = True
            item["knowledge_point_id"] = next(
                issue["knowledge_point_id"]
                for issue in row.summary["issues"]
                if issue["pattern_key"] == "tense:go"
            )
    assert row.summary == expected
    async with async_session_factory() as session:
        card = await get_card(session, user_id, "tense:go")
        assert card is not None
