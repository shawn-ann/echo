import copy
import json
from datetime import date, datetime, timezone

import pytest
from sqlalchemy import func, select, text, update

from app.db import async_session_factory
from app.models.review import KnowledgePoint, Mistake, MonthlyReview, WeeklyReview
from app.services import period_review_service
from app.services.period_review_service import (
    PeriodReviewInProgressError,
    apply_period_candidate,
    generate_period_review,
    get_period_review,
    serialize_period_review,
)
from tests.review_helpers import add_correction, get_user_id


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


def _summary(issues, overview="本周期主要问题是时态。"):
    return json.dumps(
        {"overview": overview, "issues": issues, "suggestions": ["练习过去式"]},
        ensure_ascii=False,
    )


class FakePeriodLLM:
    def __init__(self, responder=None):
        self.responder = responder
        self.calls = []
        self.kwargs = []

    async def complete(self, messages, **kwargs):
        self.calls.append(messages)
        self.kwargs.append(kwargs)
        if self.responder is not None:
            return self.responder(messages)
        system = messages[0]["content"]
        data = _data(messages)
        if "TASK: PERIOD_REVIEW_MERGE" in system:
            issues = []
            for partial in data["partial_summaries"]:
                for issue in partial.get("issues", []):
                    issues.append(issue)
            return _summary(issues[:1] if issues else [])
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


async def _weekly_row(session, user_id, week_start, tz="Asia/Shanghai"):
    return await session.scalar(
        select(WeeklyReview).where(
            WeeklyReview.user_id == user_id,
            WeeklyReview.week_start == week_start,
            WeeklyReview.timezone == tz,
        )
    )


async def _monthly_row(session, user_id, month_start, tz="Asia/Shanghai"):
    return await session.scalar(
        select(MonthlyReview).where(
            MonthlyReview.user_id == user_id,
            MonthlyReview.month_start == month_start,
            MonthlyReview.timezone == tz,
        )
    )


async def test_week_generation_only_uses_week_corrections():
    user_id = await get_user_id()
    # 2026-12-27 15:59 UTC = 上海 12-27 23:59（上周日，周期外）
    await add_correction(
        user_id,
        "Outside Sunday.",
        datetime(2026, 12, 27, 15, 59, tzinfo=timezone.utc),
    )
    inside_id = await add_correction(
        user_id,
        "Inside Monday.",
        datetime(2026, 12, 27, 16, 0, tzinfo=timezone.utc),
    )
    inside_id_2 = await add_correction(
        user_id,
        "Inside Wednesday.",
        datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc),
    )

    async with async_session_factory() as session:
        llm = FakePeriodLLM()
        review, count, error_count, days = await generate_period_review(
            session, user_id, "week", date(2026, 12, 28), "Asia/Shanghai", llm
        )

        assert count == 2
        assert error_count == 2
        assert review.correction_count == 2
        assert review.error_count == 2
        assert review.source_last_at == datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc)
        assert [stat.date for stat in days] == [date(2026, 12, 28), date(2026, 12, 30)]
        assert [stat.correction_count for stat in days] == [1, 1]
        assert [stat.error_count for stat in days] == [1, 1]

        assert len(llm.calls) == 1
        assert llm.kwargs[0] == {
            "thinking": False,
            "json_mode": True,
            "reasoning_effort": "low",
        }
        prompt_data = _data(llm.calls[0])
        assert prompt_data["period"] == "week"
        assert prompt_data["period_start"] == "2026-12-28"
        assert prompt_data["period_end"] == "2027-01-03"
        assert [item["source"] for item in prompt_data["corrections"]] == [
            "Inside Monday.",
            "Inside Wednesday.",
        ]

        summary = await serialize_period_review(review)
        assert summary is not None
        issue = summary.issues[0]
        assert issue.pattern_key == "tense:past-time-base-verb"
        assert issue.knowledge_exists is False
        assert issue.knowledge_point_id is None
        assert issue.review_action == "none"
        assert issue.examples[0].correction_id == inside_id
        assert issue.examples[0].correction_id != inside_id_2


async def test_generation_cache_stale_and_generated_at():
    user_id = await get_user_id()
    await add_correction(
        user_id,
        "Monday I go to school.",
        datetime(2026, 12, 28, 2, 0, tzinfo=timezone.utc),
    )
    pinned = datetime(2026, 1, 1, tzinfo=timezone.utc)

    async with async_session_factory() as session:
        llm = FakePeriodLLM()
        review, count, _errors, _days = await generate_period_review(
            session, user_id, "week", date(2026, 12, 28), "Asia/Shanghai", llm
        )
        review_id = review.id
        assert count == 1
        assert len(llm.calls) == 1

        cached, cached_count, _errors, stale, _days = await get_period_review(
            session, user_id, "week", date(2026, 12, 28), "Asia/Shanghai"
        )
        assert cached is not None
        assert cached_count == 1
        assert stale is False
        assert len(llm.calls) == 1

    await add_correction(
        user_id,
        "Tuesday I go home.",
        datetime(2026, 12, 29, 2, 0, tzinfo=timezone.utc),
    )

    async with async_session_factory() as session:
        cached, cached_count, _errors, stale, _days = await get_period_review(
            session, user_id, "week", date(2026, 12, 28), "Asia/Shanghai"
        )
        assert cached is not None
        assert cached_count == 2
        assert stale is True
        assert len(llm.calls) == 1
        unchanged_generated_at = cached.generated_at

        await session.execute(
            update(WeeklyReview)
            .where(WeeklyReview.id == review_id)
            .values(generated_at=pinned)
        )
        await session.commit()
        await session.refresh(cached)
        assert cached.generated_at == pinned

        regenerated, new_count, _errors, _days = await generate_period_review(
            session, user_id, "week", date(2026, 12, 28), "Asia/Shanghai", llm
        )
        assert regenerated.id == review_id
        assert new_count == 2
        assert regenerated.generated_at > pinned
        assert regenerated.generated_at != unchanged_generated_at or regenerated.generated_at > pinned
        assert len(llm.calls) == 2

        cached2, _c, _e, stale2, _d = await get_period_review(
            session, user_id, "week", date(2026, 12, 28), "Asia/Shanghai"
        )
        assert cached2 is not None
        assert stale2 is False


async def test_zero_corrections_does_not_call_llm():
    user_id = await get_user_id()
    llm = FakePeriodLLM()
    async with async_session_factory() as session:
        with pytest.raises(ValueError, match="该周期没有纠错记录"):
            await generate_period_review(
                session, user_id, "week", date(2026, 12, 28), "Asia/Shanghai", llm
            )
        assert llm.calls == []
        review, count, error_count, stale, days = await get_period_review(
            session, user_id, "week", date(2026, 12, 28), "Asia/Shanghai"
        )
        assert review is None
        assert count == 0
        assert error_count == 0
        assert stale is False
        assert days == []


async def test_duplicate_pattern_key_rejected_atomically():
    user_id = await get_user_id()
    await add_correction(
        user_id,
        "Monday I go to school.",
        datetime(2026, 12, 28, 2, 0, tzinfo=timezone.utc),
    )

    def duplicate_summary(_messages):
        return _summary(
            [
                _issue("duplicate:key", "Monday I go to school."),
                _issue("duplicate:key", "Monday I go to school.", count=2),
            ]
        )

    async with async_session_factory() as session:
        with pytest.raises(ValueError, match="重复的 pattern_key"):
            await generate_period_review(
                session,
                user_id,
                "week",
                date(2026, 12, 28),
                "Asia/Shanghai",
                FakePeriodLLM(duplicate_summary),
            )
        assert await _weekly_row(session, user_id, date(2026, 12, 28)) is None

        # 先生成一条有效复盘，再用重复 key 重新生成，旧行保持不变
        valid_llm = FakePeriodLLM()
        review, _count, _errors, _days = await generate_period_review(
            session, user_id, "week", date(2026, 12, 28), "Asia/Shanghai", valid_llm
        )
        old_summary = dict(review.summary)
        old_generated_at = review.generated_at

        with pytest.raises(ValueError, match="重复的 pattern_key"):
            await generate_period_review(
                session,
                user_id,
                "week",
                date(2026, 12, 28),
                "Asia/Shanghai",
                FakePeriodLLM(duplicate_summary),
            )

        row = await _weekly_row(session, user_id, date(2026, 12, 28))
        assert row is not None
        assert row.summary == old_summary
        assert row.correction_count == 1
        assert row.generated_at == old_generated_at


async def test_regenerate_preserves_recorded_resets_ignored_and_keeps_knowledge_exists():
    user_id = await get_user_id()
    # 两个错误片段 → 两个 pattern_key
    await add_correction(
        user_id,
        "Monday I go to school and see a cat.",
        datetime(2026, 12, 28, 2, 0, tzinfo=timezone.utc),
        fragments=("go", "see"),
    )
    source = "Monday I go to school and see a cat."

    def two_keys(_messages):
        return _summary(
            [
                _issue("tense:go", source, fragment="go", fix="goed"),
                _issue("tense:see", source, fragment="see", fix="seed"),
            ]
        )

    async with async_session_factory() as session:
        review, _count, _errors, _days = await generate_period_review(
            session,
            user_id,
            "week",
            date(2026, 12, 28),
            "Asia/Shanghai",
            FakePeriodLLM(two_keys),
        )

        card = KnowledgePoint(
            user_id=user_id,
            pattern_key="tense:go",
            title="go 规则",
            rule="go 的规则",
            error_type="时态错误",
            occurrence_count=0,
            instance_count=0,
        )
        session.add(card)
        await session.commit()
        card_id = card.id

        stored = copy.deepcopy(review.summary)
        for issue in stored["issues"]:
            if issue["pattern_key"] == "tense:go":
                issue["review_action"] = "recorded"
            elif issue["pattern_key"] == "tense:see":
                issue["review_action"] = "ignored"
        review.summary = stored
        await session.commit()
        review_id = review.id

        regenerated, _count, _errors, _days = await generate_period_review(
            session,
            user_id,
            "week",
            date(2026, 12, 28),
            "Asia/Shanghai",
            FakePeriodLLM(two_keys),
        )
        assert regenerated.id == review_id
        summary = await serialize_period_review(regenerated)
        assert summary is not None
        by_key = {issue.pattern_key: issue for issue in summary.issues}
        assert by_key["tense:go"].review_action == "recorded"
        assert by_key["tense:go"].knowledge_exists is True
        assert by_key["tense:go"].knowledge_point_id == card_id
        assert by_key["tense:see"].review_action == "none"
        assert by_key["tense:see"].knowledge_exists is False
        assert by_key["tense:see"].knowledge_point_id is None


async def test_chunking_large_period_merges_once_and_fails_atomically(monkeypatch):
    user_id = await get_user_id()
    await add_correction(
        user_id,
        "Monday one.",
        datetime(2026, 12, 28, 2, 0, tzinfo=timezone.utc),
    )
    await add_correction(
        user_id,
        "Monday two.",
        datetime(2026, 12, 28, 3, 0, tzinfo=timezone.utc),
    )
    await add_correction(
        user_id,
        "Monday three.",
        datetime(2026, 12, 28, 4, 0, tzinfo=timezone.utc),
    )
    await add_correction(
        user_id,
        "Tuesday one.",
        datetime(2026, 12, 29, 2, 0, tzinfo=timezone.utc),
    )
    await add_correction(
        user_id,
        "Tuesday two.",
        datetime(2026, 12, 29, 3, 0, tzinfo=timezone.utc),
    )
    monkeypatch.setattr(period_review_service, "PERIOD_REVIEW_CHUNK_SIZE", 2)

    def partial_or_merge(messages):
        system = messages[0]["content"]
        data = _data(messages)
        if "TASK: PERIOD_REVIEW_MERGE" in system:
            partials = data["partial_summaries"]
            assert len(partials) == 3
            return _summary(
                [
                    _issue(
                        "tense:past-time-base-verb",
                        "Monday one.",
                        count=5,
                    )
                ]
            )
        corrections = data["corrections"]
        assert len(corrections) <= 2
        return _summary(
            [
                _issue(
                    "tense:past-time-base-verb",
                    corrections[0]["source"],
                    count=len(corrections),
                )
            ]
        )

    async with async_session_factory() as session:
        llm = FakePeriodLLM(partial_or_merge)
        review, count, error_count, _days = await generate_period_review(
            session, user_id, "week", date(2026, 12, 28), "Asia/Shanghai", llm
        )
        assert count == 5
        assert error_count == 5
        # 3 个按天分批的 partial + 1 次最终 merge
        assert len(llm.calls) == 4
        assert "TASK: PERIOD_REVIEW_MERGE" in llm.calls[-1][0]["content"]
        row = await _weekly_row(session, user_id, date(2026, 12, 28))
        assert row is not None
        assert row.id == review.id
        old_summary = dict(row.summary)
        old_generated_at = row.generated_at

        def merge_fails(messages):
            if "TASK: PERIOD_REVIEW_MERGE" in messages[0]["content"]:
                raise RuntimeError("merge failed")
            return partial_or_merge(messages)

        failing = FakePeriodLLM(merge_fails)
        with pytest.raises(RuntimeError, match="merge failed"):
            await generate_period_review(
                session, user_id, "week", date(2026, 12, 28), "Asia/Shanghai", failing
            )
        assert len(failing.calls) == 4
        row = await _weekly_row(session, user_id, date(2026, 12, 28))
        assert row is not None
        assert row.summary == old_summary
        assert row.correction_count == 5
        assert row.generated_at == old_generated_at

        # 新周期 merge 失败时不产生任何行（需要超过 chunk 阈值才触发 merge）
        await add_correction(
            user_id,
            "Next week one.",
            datetime(2027, 1, 5, 2, 0, tzinfo=timezone.utc),
        )
        await add_correction(
            user_id,
            "Next week two.",
            datetime(2027, 1, 5, 3, 0, tzinfo=timezone.utc),
        )
        await add_correction(
            user_id,
            "Next week three.",
            datetime(2027, 1, 5, 4, 0, tzinfo=timezone.utc),
        )
        with pytest.raises(RuntimeError, match="merge failed"):
            await generate_period_review(
                session, user_id, "week", date(2027, 1, 4), "Asia/Shanghai", failing
            )
        assert await _weekly_row(session, user_id, date(2027, 1, 4)) is None


async def test_week_and_month_rows_are_independent():
    user_id = await get_user_id()
    await add_correction(
        user_id,
        "December correction.",
        datetime(2026, 12, 28, 2, 0, tzinfo=timezone.utc),
    )
    pinned = datetime(2026, 1, 1, tzinfo=timezone.utc)

    async with async_session_factory() as session:
        llm = FakePeriodLLM()
        weekly, _count, _errors, _days = await generate_period_review(
            session, user_id, "week", date(2026, 12, 28), "Asia/Shanghai", llm
        )
        weekly_id = weekly.id
        await session.execute(
            update(WeeklyReview)
            .where(WeeklyReview.id == weekly_id)
            .values(generated_at=pinned)
        )
        await session.commit()

        monthly, month_count, _errors, _days = await generate_period_review(
            session, user_id, "month", date(2026, 12, 15), "Asia/Shanghai", llm
        )
        assert month_count == 1
        assert monthly.month_start == date(2026, 12, 1)
        monthly_id = monthly.id
        monthly_generated_at = monthly.generated_at

        # 再生成月复盘
        monthly2, _count, _errors, _days = await generate_period_review(
            session, user_id, "month", date(2026, 12, 1), "Asia/Shanghai", llm
        )
        assert monthly2.id == monthly_id
        assert monthly2.generated_at >= monthly_generated_at

        weekly_row = await _weekly_row(session, user_id, date(2026, 12, 28))
        assert weekly_row is not None
        assert weekly_row.id == weekly_id
        assert weekly_row.correction_count == 1
        assert weekly_row.generated_at == pinned
        monthly_row = await _monthly_row(session, user_id, date(2026, 12, 1))
        assert monthly_row is not None
        assert monthly_row.id == monthly_id


async def test_advisory_lock_conflict_raises_in_progress():
    user_id = await get_user_id()
    await add_correction(
        user_id,
        "Monday lock test.",
        datetime(2026, 12, 28, 2, 0, tzinfo=timezone.utc),
    )
    lock_key = f"{user_id}:week:2026-12-28:Asia/Shanghai"
    async with async_session_factory() as holder:
        acquired = (
            await holder.execute(
                text("SELECT pg_try_advisory_lock(hashtext(:key))"),
                {"key": lock_key},
            )
        ).scalar()
        assert acquired is True
        try:
            async with async_session_factory() as session:
                llm = FakePeriodLLM()
                with pytest.raises(PeriodReviewInProgressError):
                    await generate_period_review(
                        session,
                        user_id,
                        "week",
                        date(2026, 12, 28),
                        "Asia/Shanghai",
                        llm,
                    )
                assert llm.calls == []
        finally:
            await holder.execute(
                text("SELECT pg_advisory_unlock(hashtext(:key))"),
                {"key": lock_key},
            )
            await holder.commit()


async def test_generated_at_not_changed_by_get():
    user_id = await get_user_id()
    await add_correction(
        user_id,
        "Monday get test.",
        datetime(2026, 12, 28, 2, 0, tzinfo=timezone.utc),
    )
    async with async_session_factory() as session:
        review, _c, _e, _d = await generate_period_review(
            session, user_id, "week", date(2026, 12, 28), "Asia/Shanghai", FakePeriodLLM()
        )
        generated_at = review.generated_at
        await get_period_review(
            session, user_id, "week", date(2026, 12, 28), "Asia/Shanghai"
        )
        row = await _weekly_row(session, user_id, date(2026, 12, 28))
        assert row is not None
        assert row.generated_at == generated_at


async def test_repeated_source_examples_map_distinct_correction_ids_on_record():
    user_id = await get_user_id()
    first_id = await add_correction(
        user_id,
        "Yesterday I go home.",
        datetime(2026, 12, 28, 2, 0, tzinfo=timezone.utc),
    )
    second_id = await add_correction(
        user_id,
        "Yesterday I go home.",
        datetime(2026, 12, 28, 3, 0, tzinfo=timezone.utc),
    )

    def duplicate_examples(_messages):
        return _summary(
            [
                {
                    "pattern_key": "tense:past-time-base-verb",
                    "type": "时态错误",
                    "title": "过去时间要用过去式",
                    "rule": "过去时间用过去式。",
                    "count": 2,
                    "advice": "复习过去式。",
                    "examples": [
                        {"source": "Yesterday I go home.", "fragment": "go", "fix": "goed"},
                        {"source": "Yesterday I go home.", "fragment": "go", "fix": "goed"},
                    ],
                }
            ]
        )

    async with async_session_factory() as session:
        review, _c, _e, _d = await generate_period_review(
            session,
            user_id,
            "week",
            date(2026, 12, 28),
            "Asia/Shanghai",
            FakePeriodLLM(duplicate_examples),
        )
        summary = await serialize_period_review(review)
        assert summary is not None
        example_ids = [ex.correction_id for ex in summary.issues[0].examples]
        assert example_ids == [first_id, second_id]
        assert len(set(example_ids)) == 2

        updated = await apply_period_candidate(
            session,
            user_id,
            "week",
            date(2026, 12, 28),
            "Asia/Shanghai",
            pattern_key="tense:past-time-base-verb",
            action="record",
        )
        card = await session.scalar(
            select(KnowledgePoint).where(
                KnowledgePoint.user_id == user_id,
                KnowledgePoint.pattern_key == "tense:past-time-base-verb",
            )
        )
        assert card is not None
        assert card.occurrence_count == 2
        assert card.instance_count == 2
        mistake_ids = set(
            (
                await session.execute(
                    select(Mistake.correction_id).where(
                        Mistake.knowledge_point_id == card.id
                    )
                )
            ).scalars()
        )
        assert mistake_ids == {first_id, second_id}
        assert updated.summary["issues"][0]["review_action"] == "recorded"


async def test_period_prompt_carries_correction_id_and_validates_echo():
    user_id = await get_user_id()
    first_id = await add_correction(
        user_id,
        "Yesterday I go home.",
        datetime(2026, 12, 28, 2, 0, tzinfo=timezone.utc),
    )
    second_id = await add_correction(
        user_id,
        "Yesterday I go home.",
        datetime(2026, 12, 28, 3, 0, tzinfo=timezone.utc),
    )

    def echoed_examples(_messages):
        return _summary(
            [
                {
                    "pattern_key": "tense:past-time-base-verb",
                    "type": "时态错误",
                    "title": "过去时间要用过去式",
                    "rule": "过去时间用过去式。",
                    "count": 2,
                    "advice": "复习过去式。",
                    "examples": [
                        {
                            "source": "Yesterday I go home.",
                            "fragment": "go",
                            "fix": "goed",
                            "correction_id": str(second_id),
                        },
                        {
                            "source": "Yesterday I go home.",
                            "fragment": "go",
                            "fix": "goed",
                            "correction_id": "not-a-uuid",
                        },
                    ],
                }
            ]
        )

    async with async_session_factory() as session:
        llm = FakePeriodLLM(echoed_examples)
        review, _c, _e, _d = await generate_period_review(
            session,
            user_id,
            "week",
            date(2026, 12, 28),
            "Asia/Shanghai",
            llm,
        )
        prompt_data = _data(llm.calls[0])
        assert [item["correction_id"] for item in prompt_data["corrections"]] == [
            str(first_id),
            str(second_id),
        ]
        assert "correction_id" in llm.calls[0][0]["content"]
        summary = await serialize_period_review(review)
        assert summary is not None
        example_ids = [ex.correction_id for ex in summary.issues[0].examples]
        assert example_ids == [second_id, first_id]
