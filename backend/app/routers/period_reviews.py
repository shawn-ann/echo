import json
from datetime import date, datetime
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Query
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.db import get_db
from app.models.user import User
from app.schemas.review import (
    PeriodCandidateRequest,
    PeriodHistoryResponse,
    PeriodReviewRequest,
    PeriodReviewResponse,
)
from app.services.auth_service import get_current_user
from app.services.llm_client import (
    LLMClient,
    LLMTimeoutError,
    LLMUnavailableError,
    get_llm_client,
    get_optional_llm_client,
)
from app.services.period_review_service import (
    PeriodReviewInProgressError,
    PeriodReviewInvalidResponseError,
    apply_period_candidate,
    generate_period_review,
    get_period_history,
    get_period_review,
    serialize_period_review,
)
from app.services.review_period import (
    VALID_PERIODS,
    normalize_period_start,
    normalize_timezone,
    period_end_date,
)

router = APIRouter(prefix="/api/v1/reviews/periods", tags=["reviews"])


def _validate_period(period: str) -> None:
    if period not in VALID_PERIODS:
        raise AppError(400, "INVALID_PERIOD", "周期类型不合法")


async def _build_response(
    period: str,
    period_start: date,
    timezone_name: str,
    review,
    count: int,
    error_count: int,
    stale: bool,
    days,
) -> PeriodReviewResponse:
    tz = normalize_timezone(timezone_name)
    normalized_start = normalize_period_start(period, period_start)
    return PeriodReviewResponse(
        period=period,
        period_start=normalized_start,
        period_end=period_end_date(period, normalized_start),
        timezone=tz,
        correction_count=count,
        error_count=error_count,
        days_with_corrections=len(days),
        days=days,
        review=await serialize_period_review(review),
        stale=stale,
        generated_at=review.generated_at if review is not None else None,
    )


@router.get("/{period}", response_model=PeriodReviewResponse)
async def read_period_review(
    period: str,
    period_start: date = Query(...),
    timezone: str = Query(default="Asia/Shanghai"),
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
):
    _validate_period(period)
    try:
        review, count, error_count, stale, days = await get_period_review(
            session, user.id, period, period_start, timezone
        )
    except ValueError as exc:
        raise AppError(400, "INVALID_PERIOD", "日期或周期不合法") from exc
    return await _build_response(
        period, period_start, timezone, review, count, error_count, stale, days
    )


@router.post("/{period}/generate", response_model=PeriodReviewResponse)
async def generate_review(
    period: str,
    payload: PeriodReviewRequest,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
    llm: LLMClient = Depends(get_llm_client),
):
    _validate_period(period)
    try:
        review, count, error_count, days = await generate_period_review(
            session, user.id, period, payload.period_start, payload.timezone, llm
        )
    except PeriodReviewInProgressError as exc:
        raise AppError(409, "REVIEW_IN_PROGRESS", str(exc)) from exc
    except PeriodReviewInvalidResponseError as exc:
        raise AppError(502, "LLM_INVALID_RESPONSE", str(exc)) from exc
    except (json.JSONDecodeError, ValidationError) as exc:
        raise AppError(502, "LLM_INVALID_RESPONSE", "复盘结果格式不合法") from exc
    except (LLMTimeoutError, TimeoutError) as exc:
        raise AppError(504, "LLM_TIMEOUT", "AI 服务超时，请稍后重试") from exc
    except LLMUnavailableError as exc:
        raise AppError(502, "LLM_UNAVAILABLE", "AI 服务暂时不可用，请稍后重试") from exc
    except ValueError as exc:
        raise AppError(400, "REVIEW_EMPTY", str(exc)) from exc
    return await _build_response(
        period,
        payload.period_start,
        payload.timezone,
        review,
        count,
        error_count,
        False,
        days,
    )


@router.post("/{period}/candidate", response_model=PeriodReviewResponse)
async def update_candidate(
    period: str,
    payload: PeriodCandidateRequest,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
    llm: LLMClient | None = Depends(get_optional_llm_client),
):
    _validate_period(period)
    try:
        await apply_period_candidate(
            session,
            user.id,
            period,
            payload.period_start,
            payload.timezone,
            payload.pattern_key,
            payload.action,
            llm=llm,
        )
    except ValueError as exc:
        raise AppError(400, "REVIEW_CANDIDATE_INVALID", str(exc)) from exc
    review, count, error_count, stale, days = await get_period_review(
        session, user.id, period, payload.period_start, payload.timezone
    )
    return await _build_response(
        period,
        payload.period_start,
        payload.timezone,
        review,
        count,
        error_count,
        stale,
        days,
    )


@router.get("/{period}/history", response_model=PeriodHistoryResponse)
async def read_period_history(
    period: str,
    timezone: str = Query(default="Asia/Shanghai"),
    limit: int = Query(default=10, ge=1, le=50),
    offset: int = Query(default=0, ge=0),
    today: date | None = Query(default=None),
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
):
    _validate_period(period)
    tz = normalize_timezone(timezone)
    local_today = today or datetime.now(ZoneInfo(tz)).date()
    items, has_more = await get_period_history(
        session, user.id, period, tz, local_today, limit=limit, offset=offset
    )
    return PeriodHistoryResponse(
        items=items,
        has_more=has_more,
        next_offset=offset + len(items) if has_more else None,
    )
