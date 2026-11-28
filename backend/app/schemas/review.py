import uuid
from datetime import date, datetime

from pydantic import BaseModel, Field


class ReviewExample(BaseModel):
    source: str
    fragment: str = ""
    fix: str = ""
    correction_id: uuid.UUID | None = None


class ReviewIssue(BaseModel):
    pattern_key: str
    type: str
    title: str
    rule: str
    count: int = Field(ge=1)
    advice: str
    examples: list[ReviewExample]
    status: str = "pending"
    knowledge_point_id: uuid.UUID | None = None


class ReviewSummary(BaseModel):
    overview: str
    issues: list[ReviewIssue]
    suggestions: list[str]


class DailyReviewRequest(BaseModel):
    date: date
    timezone: str = "Asia/Shanghai"


class CandidateActionRequest(DailyReviewRequest):
    index: int = Field(ge=0)
    action: str = Field(pattern="^(knowledge|mistakes|ignore)$")


class DailyReviewResponse(BaseModel):
    date: date
    timezone: str
    correction_count: int
    error_count: int
    review: ReviewSummary | None
    stale: bool
    generated_at: datetime | None = None
