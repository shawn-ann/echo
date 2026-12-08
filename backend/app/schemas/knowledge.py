import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict


class ExampleOut(BaseModel):
    text: str
    note: str = ""


class KnowledgePointOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    pattern_key: str
    title: str
    rule: str
    error_type: str
    example: ExampleOut | None = None
    occurrence_count: int
    instance_count: int
    first_seen_at: datetime
    last_seen_at: datetime


class KnowledgePointsResponse(BaseModel):
    items: list[KnowledgePointOut]
    total: int


class MistakeOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    source_text: str
    fragment: str
    fix: str
    reason: str
    correction_id: uuid.UUID | None
    created_at: datetime


class MistakesResponse(BaseModel):
    items: list[MistakeOut]
    total: int
