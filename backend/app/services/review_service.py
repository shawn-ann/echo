import asyncio
import json
import logging
import uuid
from datetime import date, datetime, time, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.correction import Correction
from app.models.review import DailyReview, KnowledgePoint, Mistake
from app.prompts.knowledge_prompt import build_example_messages
from app.prompts.review_prompt import build_review_messages
from app.schemas.review import ReviewIssue, ReviewSummary
from app.services.llm_client import LLMClient

logger = logging.getLogger(__name__)

# 示范句是可选增强，不能拖住记录写入
EXAMPLE_TIMEOUT_SECONDS = 15


def day_range(day: date, tz_name: str) -> tuple[datetime, datetime]:
    tz = ZoneInfo(tz_name)
    start = datetime.combine(day, time.min, tzinfo=tz).astimezone(timezone.utc)
    end = datetime.combine(day, time.max, tzinfo=tz).astimezone(timezone.utc)
    return start, end


def _compact(corrections: list[Correction]) -> list[dict]:
    payload = []
    for correction in corrections:
        errors = (correction.report or {}).get("errors") or []
        payload.append(
            {
                "source": correction.source_text,
                "errors": [
                    {
                        "severity": error.get("severity", ""),
                        "type": error.get("type", ""),
                        "fragment": error.get("fragment", ""),
                        "fix": error.get("fix", ""),
                        "reason": error.get("reason", ""),
                    }
                    for error in errors
                ],
            }
        )
    return payload


async def _day_stats(
    session: AsyncSession, user_id: uuid.UUID, start: datetime, end: datetime
) -> tuple[list[Correction], int, int, datetime | None]:
    corrections = list(
        (
            await session.execute(
                select(Correction)
                .where(
                    Correction.user_id == user_id,
                    Correction.created_at >= start,
                    Correction.created_at <= end,
                )
                .order_by(Correction.created_at.asc())
            )
        ).scalars()
    )
    error_count = sum(
        len((correction.report or {}).get("errors") or []) for correction in corrections
    )
    last_at = corrections[-1].created_at if corrections else None
    return corrections, len(corrections), error_count, last_at


async def get_daily_review(
    session: AsyncSession, user_id: uuid.UUID, day: date, tz_name: str
) -> tuple[DailyReview | None, int, int, bool]:
    start, end = day_range(day, tz_name)
    _corrections, count, error_count, last_at = await _day_stats(
        session, user_id, start, end
    )
    review = await session.scalar(
        select(DailyReview).where(
            DailyReview.user_id == user_id,
            DailyReview.review_date == day,
            DailyReview.timezone == tz_name,
        )
    )
    stale = bool(
        review
        and (
            review.correction_count != count
            or review.error_count != error_count
            or (last_at and review.source_last_at and last_at > review.source_last_at)
        )
    )
    return review, count, error_count, stale


def _attach_correction_ids(
    summary: ReviewSummary, corrections: list[Correction]
) -> ReviewSummary:
    by_source = {correction.source_text: correction.id for correction in corrections}
    for issue in summary.issues:
        examples = []
        seen = set()
        for example in issue.examples:
            key = (example.source, example.fragment, example.fix)
            if key in seen or example.source not in by_source:
                continue
            seen.add(key)
            example.correction_id = by_source[example.source]
            examples.append(example)
            if len(examples) >= 3:
                break
        issue.examples = examples
    return summary


async def generate_daily_review(
    session: AsyncSession,
    user_id: uuid.UUID,
    day: date,
    tz_name: str,
    llm: LLMClient,
) -> tuple[DailyReview, int, int]:
    start, end = day_range(day, tz_name)
    corrections, count, error_count, last_at = await _day_stats(
        session, user_id, start, end
    )
    if not corrections:
        raise ValueError("当天没有纠错记录")

    raw = await llm.complete(
        build_review_messages(day.isoformat(), _compact(corrections)),
        thinking=False,
        json_mode=True,
        reasoning_effort="low",
    )
    text = raw.strip()
    if text.startswith("```"):
        text = text.strip("`").strip()
        if text.startswith("json"):
            text = text[4:].lstrip()
    summary = ReviewSummary.model_validate(json.loads(text))
    summary = _attach_correction_ids(summary, corrections)

    keys = [issue.pattern_key for issue in summary.issues]
    existing = {}
    if keys:
        rows = (
            await session.execute(
                select(KnowledgePoint).where(
                    KnowledgePoint.user_id == user_id,
                    KnowledgePoint.pattern_key.in_(keys),
                )
            )
        ).scalars()
        existing = {row.pattern_key: row for row in rows}
    for issue in summary.issues:
        point = existing.get(issue.pattern_key)
        if point:
            issue.status = "existing"
            issue.knowledge_point_id = point.id
        else:
            issue.status = "pending"

    review = await session.scalar(
        select(DailyReview).where(
            DailyReview.user_id == user_id,
            DailyReview.review_date == day,
            DailyReview.timezone == tz_name,
        )
    )
    summary_data = summary.model_dump(mode="json")
    if review is None:
        review = DailyReview(
            user_id=user_id,
            review_date=day,
            timezone=tz_name,
            summary=summary_data,
        )
        session.add(review)
    else:
        review.summary = summary_data
    review.correction_count = count
    review.error_count = error_count
    review.source_last_at = last_at
    review.model = None
    await session.commit()
    await session.refresh(review)
    return review, count, error_count


async def generate_example(
    llm: LLMClient | None, title: str, rule: str
) -> dict[str, str] | None:
    """生成一次 AI 示范句；失败返回 None，不阻塞记录。"""
    if llm is None:
        return None
    try:
        raw = await llm.complete(
            build_example_messages(title, rule),
            thinking=False,
            json_mode=True,
        )
        text = raw.strip()
        if text.startswith("```"):
            text = text.strip("`").strip()
            if text.startswith("json"):
                text = text[4:].lstrip()
        data = json.loads(text)
        sentence = str(data.get("text") or "").strip()
        if not sentence:
            return None
        return {"text": sentence, "note": str(data.get("note") or "").strip()}
    except Exception:
        logger.exception("knowledge_example_failed")
        return None


async def _reason_map(
    session: AsyncSession, correction_ids: list[uuid.UUID]
) -> dict[tuple[uuid.UUID, str], str]:
    """按 (correction_id, fragment) 从原始纠错报告取错误原因。"""
    if not correction_ids:
        return {}
    rows = (
        await session.execute(
            select(Correction).where(Correction.id.in_(set(correction_ids)))
        )
    ).scalars()
    reasons: dict[tuple[uuid.UUID, str], str] = {}
    for correction in rows:
        for error in (correction.report or {}).get("errors") or []:
            reasons[(correction.id, error.get("fragment", ""))] = error.get("reason", "")
    return reasons


async def record_issue_to_knowledge(
    session: AsyncSession,
    user_id: uuid.UUID,
    issue: ReviewIssue,
) -> tuple[KnowledgePoint, bool]:
    """把候选问题沉淀为知识卡片与 mistake 实例（幂等，不提交事务）。

    返回 (point, created_new)；调用方负责在同一事务中更新复盘候选状态并提交。
    """
    now = datetime.now(timezone.utc)
    point = await session.scalar(
        select(KnowledgePoint).where(
            KnowledgePoint.user_id == user_id,
            KnowledgePoint.pattern_key == issue.pattern_key,
        )
    )
    created_new = False
    if point is None:
        point = KnowledgePoint(
            user_id=user_id,
            pattern_key=issue.pattern_key,
            title=issue.title,
            rule=issue.rule,
            error_type=issue.type,
            occurrence_count=0,
            instance_count=0,
            first_seen_at=now,
            last_seen_at=now,
        )
        session.add(point)
        await session.flush()
        created_new = True
    else:
        point.title = issue.title
        point.rule = issue.rule

    existing_ids = set(
        (
            await session.execute(
                select(Mistake.correction_id).where(
                    Mistake.knowledge_point_id == point.id
                )
            )
        ).scalars()
    )
    reasons = await _reason_map(
        session,
        [example.correction_id for example in issue.examples if example.correction_id],
    )

    inserted = 0
    new_ids: set[uuid.UUID] = set()
    for example in issue.examples:
        # NULL 与普通值走不同的部分唯一索引，冲突目标必须分别指定
        if example.correction_id is None:
            conflict_target = {
                "index_elements": ["knowledge_point_id", "fragment"],
                "index_where": text("correction_id IS NULL"),
            }
        else:
            conflict_target = {
                "index_elements": [
                    "knowledge_point_id",
                    "correction_id",
                    "fragment",
                ],
                "index_where": text("correction_id IS NOT NULL"),
            }
        stmt = (
            pg_insert(Mistake)
            .values(
                user_id=user_id,
                knowledge_point_id=point.id,
                correction_id=example.correction_id,
                error_type=issue.type,
                source_text=example.source,
                fragment=example.fragment,
                fix=example.fix,
                reason=reasons.get(
                    (example.correction_id, example.fragment), ""
                )
                if example.correction_id
                else "",
                created_at=now,
            )
            .on_conflict_do_nothing(**conflict_target)
            .returning(Mistake.id)
        )
        if (await session.execute(stmt)).scalar() is not None:
            inserted += 1
            if example.correction_id and example.correction_id not in existing_ids:
                new_ids.add(example.correction_id)

    point.instance_count += inserted
    point.occurrence_count += len(new_ids)
    if inserted:
        point.last_seen_at = now
    await session.flush()
    return point, created_new


async def maybe_generate_example(
    session: AsyncSession,
    point_id: uuid.UUID,
    issue: ReviewIssue,
    created_new: bool,
    llm: LLMClient | None,
) -> KnowledgePoint | None:
    """在候选记录事务提交之后生成 AI 示范句；失败/超时不影响已提交记录。"""
    point = await session.get(KnowledgePoint, point_id)
    if not (created_new and llm is not None) or point is None:
        return point
    try:
        example = await asyncio.wait_for(
            generate_example(llm, issue.title, issue.rule),
            timeout=EXAMPLE_TIMEOUT_SECONDS,
        )
    except Exception:
        example = None
    if example:
        try:
            stored = await session.get(KnowledgePoint, point_id)
            if stored is not None:
                stored.example = example
                await session.commit()
                point = stored
        except Exception:
            await session.rollback()
            logger.exception("knowledge_example_commit_failed")
            point = await session.get(KnowledgePoint, point_id)
    return point


async def apply_candidate(
    session: AsyncSession,
    user_id: uuid.UUID,
    day: date,
    tz_name: str,
    index: int,
    action: str,
    llm: LLMClient | None = None,
) -> DailyReview:
    try:
        review = await session.scalar(
            select(DailyReview).where(
                DailyReview.user_id == user_id,
                DailyReview.review_date == day,
                DailyReview.timezone == tz_name,
            )
        )
        if review is None:
            raise ValueError("复盘不存在")
        summary = ReviewSummary.model_validate(review.summary)
        if index >= len(summary.issues):
            raise ValueError("知识点候选不存在")
        issue = summary.issues[index]

        created_new = False
        point_id: uuid.UUID | None = None
        if action == "ignore":
            issue.status = "ignored"
        elif action == "record":
            point, created_new = await record_issue_to_knowledge(
                session, user_id, issue
            )
            point_id = point.id
            issue.knowledge_point_id = point.id
            issue.status = "recorded"
        else:
            raise ValueError("不支持的操作")

        review.summary = summary.model_dump(mode="json")
        await session.commit()
    except BaseException:
        await session.rollback()
        raise
    if action == "record" and point_id is not None:
        await maybe_generate_example(session, point_id, issue, created_new, llm)
    await session.refresh(review)
    return review


def serialize_review(review: DailyReview | None, *, generated_at=None):
    if review is None:
        return None
    return ReviewSummary.model_validate(review.summary)
