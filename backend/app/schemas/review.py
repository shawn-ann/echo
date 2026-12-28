import uuid
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator


class ReviewExample(BaseModel):
    source: str
    fragment: str = ""
    fix: str = ""
    correction_id: uuid.UUID | None = None

    @field_validator("correction_id", mode="before")
    @classmethod
    def _invalid_correction_id_to_none(cls, value):
        if value in (None, ""):
            return None
        if isinstance(value, uuid.UUID):
            return value
        try:
            return uuid.UUID(str(value))
        except (ValueError, TypeError, AttributeError):
            return None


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
    action: str = Field(pattern="^(record|ignore)$")


class DailyReviewResponse(BaseModel):
    date: date
    timezone: str
    correction_count: int
    error_count: int
    review: ReviewSummary | None
    stale: bool
    generated_at: datetime | None = None


class PeriodReviewRequest(BaseModel):
    period_start: date
    timezone: str = "Asia/Shanghai"


class PeriodCandidateRequest(PeriodReviewRequest):
    pattern_key: str
    action: Literal["record", "ignore"]


class PeriodDayStat(BaseModel):
    date: date
    correction_count: int
    error_count: int


class PeriodReviewIssue(BaseModel):
    pattern_key: str
    type: str
    title: str
    rule: str
    count: int = Field(ge=1)
    advice: str
    examples: list[ReviewExample]
    knowledge_point_id: uuid.UUID | None = None
    knowledge_exists: bool = False
    review_action: Literal["none", "recorded", "ignored"] = "none"


class PeriodReviewSummary(BaseModel):
    overview: str
    issues: list[PeriodReviewIssue]
    suggestions: list[str]


class PeriodReviewResponse(BaseModel):
    period: Literal["week", "month"]
    period_start: date
    period_end: date
    timezone: str
    correction_count: int
    error_count: int
    days_with_corrections: int
    days: list[PeriodDayStat]
    review: PeriodReviewSummary | None
    stale: bool
    generated_at: datetime | None


class PeriodHistoryItem(BaseModel):
    period_start: date
    period_end: date
    status: Literal["no_corrections", "not_reviewed", "reviewed", "stale"]
    correction_count: int
    error_count: int
    generated_at: datetime | None
    sedimented: int
    candidate_total: int


class PeriodHistoryResponse(BaseModel):
    items: list[PeriodHistoryItem]
    has_more: bool
    next_offset: int | None
