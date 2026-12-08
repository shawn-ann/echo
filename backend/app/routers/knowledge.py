import uuid

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.db import get_db
from app.models.review import KnowledgePoint, Mistake
from app.models.user import User
from app.schemas.knowledge import (
    KnowledgePointOut,
    KnowledgePointsResponse,
    MistakeOut,
    MistakesResponse,
)
from app.services.auth_service import get_current_user

router = APIRouter(prefix="/api/v1", tags=["knowledge"])


async def _get_point(
    session: AsyncSession, user_id: uuid.UUID, point_id: uuid.UUID
) -> KnowledgePoint:
    point = await session.scalar(
        select(KnowledgePoint).where(
            KnowledgePoint.id == point_id,
            KnowledgePoint.user_id == user_id,
        )
    )
    if point is None:
        raise AppError(404, "KNOWLEDGE_POINT_NOT_FOUND", "知识点不存在")
    return point


@router.get("/knowledge-points", response_model=KnowledgePointsResponse)
async def list_knowledge_points(
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    q: str | None = Query(default=None),
):
    conditions = [KnowledgePoint.user_id == user.id]
    if q:
        pattern = f"%{q}%"
        conditions.append(
            or_(KnowledgePoint.title.ilike(pattern), KnowledgePoint.rule.ilike(pattern))
        )

    total = (
        await session.scalar(
            select(func.count()).select_from(KnowledgePoint).where(*conditions)
        )
    ) or 0
    rows = list(
        (
            await session.execute(
                select(KnowledgePoint)
                .where(*conditions)
                .order_by(KnowledgePoint.last_seen_at.desc(), KnowledgePoint.id.desc())
                .limit(limit)
                .offset(offset)
            )
        ).scalars()
    )
    return KnowledgePointsResponse(
        items=[KnowledgePointOut.model_validate(row) for row in rows],
        total=total,
    )


@router.get("/knowledge-points/{point_id}", response_model=KnowledgePointOut)
async def read_knowledge_point(
    point_id: uuid.UUID,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
):
    point = await _get_point(session, user.id, point_id)
    return KnowledgePointOut.model_validate(point)


@router.get(
    "/knowledge-points/{point_id}/mistakes", response_model=MistakesResponse
)
async def list_point_mistakes(
    point_id: uuid.UUID,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
):
    await _get_point(session, user.id, point_id)
    conditions = [Mistake.knowledge_point_id == point_id, Mistake.user_id == user.id]
    total = (
        await session.scalar(select(func.count()).select_from(Mistake).where(*conditions))
    ) or 0
    rows = list(
        (
            await session.execute(
                select(Mistake)
                .where(*conditions)
                .order_by(Mistake.created_at.desc(), Mistake.id.desc())
                .limit(limit)
                .offset(offset)
            )
        ).scalars()
    )
    return MistakesResponse(
        items=[MistakeOut.model_validate(row) for row in rows],
        total=total,
    )
