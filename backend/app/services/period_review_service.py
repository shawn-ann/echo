"""周 / 月复盘生成、缓存与过期判定服务。"""

import json
import logging
import uuid
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from pydantic import ValidationError
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.correction import Correction
from app.models.review import KnowledgePoint, MonthlyReview, WeeklyReview
from app.prompts.review_prompt import (
    build_period_merge_messages,
    build_period_review_messages,
)
from app.schemas.review import (
    PeriodDayStat,
    PeriodHistoryItem,
    PeriodReviewSummary,
    ReviewIssue,
)
from app.services.llm_client import LLMClient
from app.services.review_period import (
    PERIOD_MONTH,
    PERIOD_WEEK,
    normalize_period_start,
    normalize_timezone,
    period_bounds,
    period_end_date,
)
from app.services.review_service import (
    _compact,
    maybe_generate_example,
    record_issue_to_knowledge,
)

logger = logging.getLogger(__name__)

PERIOD_REVIEW_CHUNK_SIZE = 60


class PeriodReviewInProgressError(Exception):
    """同一周期的复盘正在生成中。"""


class PeriodReviewInvalidResponseError(ValueError):
    """LLM 返回的周期复盘内容结构不合法。"""


def _review_model(period: str):
    if period == PERIOD_WEEK:
        return WeeklyReview, "week_start"
    if period == PERIOD_MONTH:
        return MonthlyReview, "month_start"
    raise ValueError(f"未知周期类型: {period}")


async def _period_corrections(
    session: AsyncSession, user_id: uuid.UUID, start: datetime, end: datetime
) -> list[Correction]:
    return list(
        (
            await session.execute(
                select(Correction)
                .where(
                    Correction.user_id == user_id,
                    Correction.created_at >= start,
                    Correction.created_at < end,
                )
                .order_by(Correction.created_at.asc(), Correction.id.asc())
            )
        ).scalars()
    )


async def _period_stats(
    session: AsyncSession, user_id: uuid.UUID, start: datetime, end: datetime
) -> tuple[list[Correction], int, int, datetime | None, uuid.UUID | None]:
    corrections = await _period_corrections(session, user_id, start, end)
    error_count = sum(
        len((correction.report or {}).get("errors") or []) for correction in corrections
    )
    last_at = corrections[-1].created_at if corrections else None
    max_correction_id = max((correction.id for correction in corrections), default=None)
    return corrections, len(corrections), error_count, last_at, max_correction_id


def _day_stats(corrections: list[Correction], tz_name: str) -> list[PeriodDayStat]:
    tz = ZoneInfo(tz_name)
    buckets: dict[date, tuple[int, int]] = {}
    for correction in corrections:
        local_day = correction.created_at.astimezone(tz).date()
        count, errors = buckets.get(local_day, (0, 0))
        error_count = len((correction.report or {}).get("errors") or [])
        buckets[local_day] = (count + 1, errors + error_count)
    return [
        PeriodDayStat(date=day, correction_count=count, error_count=errors)
        for day, (count, errors) in sorted(buckets.items())
    ]


async def _get_review_row(
    session: AsyncSession,
    user_id: uuid.UUID,
    period: str,
    period_start: date,
    tz_name: str,
    *,
    for_update: bool = False,
    refresh: bool = False,
):
    model, key_attr = _review_model(period)
    stmt = select(model).where(
        model.user_id == user_id,
        getattr(model, key_attr) == period_start,
        model.timezone == tz_name,
    )
    if for_update:
        stmt = stmt.with_for_update()
    if for_update or refresh:
        stmt = stmt.execution_options(populate_existing=True)
    return await session.scalar(stmt)


def _summary_actions(review) -> dict[str, str]:
    if review is None:
        return {}
    summary = review.summary or {}
    actions: dict[str, str] = {}
    for item in summary.get("issues") or []:
        if isinstance(item, dict) and item.get("pattern_key"):
            action = item.get("review_action")
            if action in ("recorded", "ignored"):
                actions[str(item["pattern_key"])] = action
    return actions


def _compact_period(corrections: list[Correction]) -> list[dict]:
    payload = _compact(corrections)
    for item, correction in zip(payload, corrections):
        item["correction_id"] = str(correction.id)
    return payload


async def get_period_review(
    session: AsyncSession,
    user_id: uuid.UUID,
    period: str,
    period_start: date,
    tz_name: str,
) -> tuple[
    WeeklyReview | MonthlyReview | None,
    int,
    int,
    bool,
    list[PeriodDayStat],
]:
    tz = normalize_timezone(tz_name)
    normalized_start = normalize_period_start(period, period_start)
    start, end = period_bounds(period, normalized_start, tz)
    corrections, count, error_count, last_at, max_correction_id = await _period_stats(
        session, user_id, start, end
    )
    review = await _get_review_row(session, user_id, period, normalized_start, tz)
    stale = bool(
        review is not None
        and (
            review.correction_count != count
            or review.error_count != error_count
            or review.source_last_at != last_at
            or review.source_max_correction_id != max_correction_id
        )
    )
    return review, count, error_count, stale, _day_stats(corrections, tz)


def _parse_summary(raw: str) -> PeriodReviewSummary:
    text = raw.strip()
    if text.startswith("```"):
        text = text.strip("`").strip()
        if text.startswith("json"):
            text = text[4:].lstrip()
    try:
        summary = PeriodReviewSummary.model_validate(json.loads(text))
    except (json.JSONDecodeError, ValidationError) as exc:
        raise PeriodReviewInvalidResponseError("复盘结果格式不合法") from exc
    keys = [issue.pattern_key for issue in summary.issues]
    if len(keys) != len(set(keys)):
        raise PeriodReviewInvalidResponseError("重复的 pattern_key")
    return summary


def _attach_period_correction_ids(
    summary: PeriodReviewSummary, corrections: list[Correction]
) -> PeriodReviewSummary:
    by_id = {correction.id: correction for correction in corrections}

    def matches(correction: Correction, example) -> bool:
        if correction.source_text != example.source:
            return False
        for error in (correction.report or {}).get("errors") or []:
            if (
                error.get("fragment", "") == example.fragment
                and error.get("fix", "") == example.fix
            ):
                return True
        return False

    lookup: dict[tuple[str, str, str], list[uuid.UUID]] = {}
    for correction in corrections:
        for error in (correction.report or {}).get("errors") or []:
            key = (
                correction.source_text,
                error.get("fragment", ""),
                error.get("fix", ""),
            )
            ids = lookup.setdefault(key, [])
            if correction.id not in ids:
                ids.append(correction.id)

    used: dict[tuple[str, str, str], set[uuid.UUID]] = {}

    def next_unused(key: tuple[str, str, str]) -> uuid.UUID | None:
        used_set = used.setdefault(key, set())
        for correction_id in lookup.get(key, []):
            if correction_id not in used_set:
                used_set.add(correction_id)
                return correction_id
        return None

    for issue in summary.issues:
        examples = []
        for example in issue.examples:
            key = (example.source, example.fragment, example.fix)
            if key not in lookup:
                continue
            used_set = used.setdefault(key, set())
            chosen: uuid.UUID | None = None
            echoed = example.correction_id
            if echoed is not None:
                candidate = by_id.get(echoed)
                if (
                    candidate is not None
                    and candidate.id not in used_set
                    and matches(candidate, example)
                ):
                    chosen = candidate.id
                    used_set.add(chosen)
            if chosen is None:
                chosen = next_unused(key)
            if chosen is None:
                continue
            example.correction_id = chosen
            examples.append(example)
            if len(examples) >= 3:
                break
        issue.examples = examples
    return summary


def _chunk_corrections(
    corrections: list[Correction], tz_name: str, chunk_size: int
) -> list[list[Correction]]:
    tz = ZoneInfo(tz_name)
    by_day: dict[date, list[Correction]] = {}
    for correction in corrections:
        local_day = correction.created_at.astimezone(tz).date()
        by_day.setdefault(local_day, []).append(correction)
    size = max(1, chunk_size)
    chunks: list[list[Correction]] = []
    for day in sorted(by_day):
        items = by_day[day]
        for index in range(0, len(items), size):
            chunks.append(items[index : index + size])
    return chunks


async def _build_summary(
    session: AsyncSession,
    user_id: uuid.UUID,
    period: str,
    period_start: date,
    tz_name: str,
    corrections: list[Correction],
    llm: LLMClient,
) -> PeriodReviewSummary:
    period_end = period_end_date(period, period_start)
    if len(corrections) <= PERIOD_REVIEW_CHUNK_SIZE:
        raw = await llm.complete(
            build_period_review_messages(
                period, period_start, period_end, _compact_period(corrections)
            ),
            thinking=False,
            json_mode=True,
            reasoning_effort="low",
        )
        return _parse_summary(raw)

    partials: list[dict] = []
    for chunk in _chunk_corrections(corrections, tz_name, PERIOD_REVIEW_CHUNK_SIZE):
        raw = await llm.complete(
            build_period_review_messages(
                period, period_start, period_end, _compact_period(chunk)
            ),
            thinking=False,
            json_mode=True,
            reasoning_effort="low",
        )
        partials.append(_parse_summary(raw).model_dump(mode="json"))
    raw = await llm.complete(
        build_period_merge_messages(period, period_start, period_end, partials),
        thinking=False,
        json_mode=True,
        reasoning_effort="low",
    )
    return _parse_summary(raw)


async def generate_period_review(
    session: AsyncSession,
    user_id: uuid.UUID,
    period: str,
    period_start: date,
    tz_name: str,
    llm: LLMClient,
) -> tuple[WeeklyReview | MonthlyReview, int, int, list[PeriodDayStat]]:
    tz = normalize_timezone(tz_name)
    normalized_start = normalize_period_start(period, period_start)
    start, end = period_bounds(period, normalized_start, tz)
    corrections, count, error_count, last_at, max_correction_id = await _period_stats(
        session, user_id, start, end
    )
    if not corrections:
        raise ValueError("该周期没有纠错记录")

    existing_before = await _get_review_row(
        session, user_id, period, normalized_start, tz, refresh=True
    )
    prior_actions = _summary_actions(existing_before)

    lock_key = f"{user_id}:{period}:{normalized_start.isoformat()}:{tz}"
    async with session.bind.connect() as lock_conn:
        acquired = bool(
            (
                await lock_conn.execute(
                    text("SELECT pg_try_advisory_lock(hashtext(:key))"),
                    {"key": lock_key},
                )
            ).scalar()
        )
        if not acquired:
            raise PeriodReviewInProgressError("该周期复盘正在生成中")
        try:
            # advisory lock 是会话级的：提交释放事务但保持连接，锁仍在同一连接上
            await lock_conn.commit()
            try:
                summary = await _build_summary(
                    session,
                    user_id,
                    period,
                    normalized_start,
                    tz,
                    corrections,
                    llm,
                )
                summary = _attach_period_correction_ids(summary, corrections)

                # 生成期间候选操作可能已提交：拿到行锁后重新读取最新快照再合并
                existing = await _get_review_row(
                    session,
                    user_id,
                    period,
                    normalized_start,
                    tz,
                    for_update=True,
                )
                current_actions = _summary_actions(existing)

                keys = [issue.pattern_key for issue in summary.issues]
                points: dict[str, KnowledgePoint] = {}
                if keys:
                    rows = (
                        await session.execute(
                            select(KnowledgePoint).where(
                                KnowledgePoint.user_id == user_id,
                                KnowledgePoint.pattern_key.in_(keys),
                            )
                        )
                    ).scalars()
                    points = {row.pattern_key: row for row in rows}

                for issue in summary.issues:
                    point = points.get(issue.pattern_key)
                    issue.knowledge_exists = point is not None
                    issue.knowledge_point_id = point.id if point is not None else None
                    current_action = current_actions.get(issue.pattern_key, "none")
                    prior_action = prior_actions.get(issue.pattern_key, "none")
                    if current_action == "recorded":
                        issue.review_action = "recorded"
                    elif current_action == "ignored" and prior_action != "ignored":
                        # 生成窗口内用户刚做的忽略保留；旧的忽略按重新生成规则重置
                        issue.review_action = "ignored"
                    else:
                        issue.review_action = "none"

                now = datetime.now(timezone.utc)
                summary_data = summary.model_dump(mode="json")
                if existing is None:
                    model, key_attr = _review_model(period)
                    review = model(
                        user_id=user_id,
                        timezone=tz,
                        summary=summary_data,
                        generated_at=now,
                    )
                    setattr(review, key_attr, normalized_start)
                    session.add(review)
                else:
                    review = existing
                    review.summary = summary_data
                review.correction_count = count
                review.error_count = error_count
                review.source_last_at = last_at
                review.source_max_correction_id = max_correction_id
                review.model = None
                review.generated_at = now
                await session.commit()
                await session.refresh(review)
                result = (review, count, error_count, _day_stats(corrections, tz))
            except BaseException:
                await session.rollback()
                raise
        finally:
            try:
                await lock_conn.execute(
                    text("SELECT pg_advisory_unlock(hashtext(:key))"),
                    {"key": lock_key},
                )
                await lock_conn.commit()
            except BaseException:
                logger.exception("period_review_unlock_failed")
                try:
                    await lock_conn.invalidate()
                except BaseException:
                    pass
    return result


async def apply_period_candidate(
    session: AsyncSession,
    user_id: uuid.UUID,
    period: str,
    period_start: date,
    tz_name: str,
    pattern_key: str,
    action: str,
    llm: LLMClient | None = None,
) -> WeeklyReview | MonthlyReview:
    """对周期复盘候选执行记录/忽略；只改 summary JSON，不动生成时间与统计快照。"""
    issue_model: ReviewIssue | None = None
    created_new = False
    point_id: uuid.UUID | None = None
    try:
        tz = normalize_timezone(tz_name)
        normalized_start = normalize_period_start(period, period_start)
        # 行锁串行化同一周期的候选操作与生成提交，并强制读取最新摘要
        review = await _get_review_row(
            session, user_id, period, normalized_start, tz, for_update=True
        )
        if review is None:
            raise ValueError("复盘不存在")
        summary = PeriodReviewSummary.model_validate(review.summary)
        issue = next(
            (item for item in summary.issues if item.pattern_key == pattern_key),
            None,
        )
        if issue is None:
            raise ValueError("知识点候选不存在")

        if action == "ignore":
            issue.review_action = "ignored"
        elif action == "record":
            issue_model = ReviewIssue.model_validate(issue.model_dump())
            point, created_new = await record_issue_to_knowledge(
                session, user_id, issue_model
            )
            point_id = point.id
            issue.knowledge_exists = True
            issue.knowledge_point_id = point.id
            issue.review_action = "recorded"
        else:
            raise ValueError("不支持的操作")

        review.summary = summary.model_dump(mode="json")
        await session.commit()
    except BaseException:
        await session.rollback()
        raise
    if action == "record" and point_id is not None and issue_model is not None:
        await maybe_generate_example(
            session, point_id, issue_model, created_new, llm
        )
    await session.refresh(review)
    return review


async def serialize_period_review(
    review: WeeklyReview | MonthlyReview | None,
) -> PeriodReviewSummary | None:
    if review is None:
        return None
    return PeriodReviewSummary.model_validate(review.summary)


def _previous_period_start(period: str, start: date) -> date:
    if period == PERIOD_WEEK:
        return start - timedelta(days=7)
    if period == PERIOD_MONTH:
        if start.month == 1:
            return date(start.year - 1, 12, 1)
        return date(start.year, start.month - 1, 1)
    raise ValueError(f"未知周期类型: {period}")


async def get_period_history(
    session: AsyncSession,
    user_id: uuid.UUID,
    period: str,
    tz_name: str,
    today: date,
    limit: int = 10,
    offset: int = 0,
) -> tuple[list[PeriodHistoryItem], bool]:
    """返回按周期倒序排列的历史复盘条目以及是否还有下一页。"""
    tz = normalize_timezone(tz_name)
    current_start = normalize_period_start(period, today)
    earliest_utc = await session.scalar(
        select(func.min(Correction.created_at)).where(Correction.user_id == user_id)
    )

    if earliest_utc is None:
        starts = [current_start]
    else:
        earliest_local = earliest_utc.astimezone(ZoneInfo(tz)).date()
        earliest_start = normalize_period_start(period, earliest_local)
        # 未来日期的纠错不得让历史列表出现未来周期
        top = current_start
        bottom = min(current_start, earliest_start)
        starts = []
        cursor = top
        while cursor >= bottom:
            starts.append(cursor)
            cursor = _previous_period_start(period, cursor)

    page = starts[offset : offset + limit]
    has_more = len(starts) > offset + limit
    items: list[PeriodHistoryItem] = []
    for period_start in page:
        review, count, error_count, stale, _days = await get_period_review(
            session, user_id, period, period_start, tz
        )
        if count == 0:
            status = "no_corrections"
        elif review is None:
            status = "not_reviewed"
        elif stale:
            status = "stale"
        else:
            status = "reviewed"
        summary = await serialize_period_review(review)
        issues = summary.issues if summary is not None else []
        sedimented = sum(
            1
            for issue in issues
            if issue.knowledge_exists or issue.review_action == "recorded"
        )
        items.append(
            PeriodHistoryItem(
                period_start=period_start,
                period_end=period_end_date(period, period_start),
                status=status,
                correction_count=count,
                error_count=error_count,
                generated_at=review.generated_at if review is not None else None,
                sedimented=sedimented,
                candidate_total=len(issues),
            )
        )
    return items, has_more
