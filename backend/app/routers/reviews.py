from datetime import date

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.db import get_db
from app.models.user import User
from app.schemas.review import (
    CandidateActionRequest,
    DailyReviewRequest,
    DailyReviewResponse,
)
from app.services.auth_service import get_current_user
from app.services.llm_client import LLMClient, get_llm_client, get_optional_llm_client
from app.services.review_service import (
    apply_candidate,
    generate_daily_review,
    get_daily_review,
    serialize_review,
)

router = APIRouter(prefix="/api/v1", tags=["reviews"])


@router.get("/reviews/daily", response_model=DailyReviewResponse)
async def read_daily_review(
    day: date = Query(alias="date"),
    timezone: str = Query(default="Asia/Shanghai"),
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
):
    try:
        review, count, error_count, stale = await get_daily_review(
            session, user.id, day, timezone
        )
    except Exception as exc:
        raise AppError(400, "INVALID_DATE", "日期或时区不合法") from exc
    return DailyReviewResponse(
        date=day,
        timezone=timezone,
        correction_count=count,
        error_count=error_count,
        review=serialize_review(review),
        stale=stale,
        generated_at=review.updated_at if review else None,
    )


@router.post("/reviews/daily/generate", response_model=DailyReviewResponse)
async def generate_review(
    payload: DailyReviewRequest,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
    llm: LLMClient = Depends(get_llm_client),
):
    try:
        review, count, error_count = await generate_daily_review(
            session, user.id, payload.date, payload.timezone, llm
        )
    except ValueError as exc:
        raise AppError(400, "REVIEW_EMPTY", str(exc)) from exc
    return DailyReviewResponse(
        date=payload.date,
        timezone=payload.timezone,
        correction_count=count,
        error_count=error_count,
        review=serialize_review(review),
        stale=False,
        generated_at=review.updated_at,
    )


@router.post("/reviews/daily/candidate", response_model=DailyReviewResponse)
async def update_candidate(
    payload: CandidateActionRequest,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
    llm: LLMClient | None = Depends(get_optional_llm_client),
):
    try:
        review = await apply_candidate(
            session,
            user.id,
            payload.date,
            payload.timezone,
            payload.index,
            payload.action,
            llm=llm,
        )
    except ValueError as exc:
        raise AppError(400, "REVIEW_CANDIDATE_INVALID", str(exc)) from exc
    return DailyReviewResponse(
        date=payload.date,
        timezone=payload.timezone,
        correction_count=review.correction_count,
        error_count=review.error_count,
        review=serialize_review(review),
        stale=False,
        generated_at=review.updated_at,
    )
