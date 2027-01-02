import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, StringConstraints, field_validator
from pydantic import Field as Limit

FieldType = Literal["text", "number", "date", "boolean"]
JobStatus = Literal["queued", "processing", "completed", "failed"]


def _text(low: int, high: int):
    return Annotated[str, StringConstraints(strip_whitespace=True, min_length=low, max_length=high)]


class Out(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class FieldIn(BaseModel):
    name: _text(1, 60)
    type: FieldType
    description: _text(0, 300) = ""


class ModelIn(BaseModel):
    name: _text(1, 100)
    fields: Annotated[list[FieldIn], Limit(min_length=1, max_length=8)] | None = None

    @field_validator("fields")
    @classmethod
    def names_are_unique(cls, fields):
        names = [f.name.lower() for f in fields or []]
        if len(names) != len(set(names)):
            raise ValueError("Field names must be different from each other.")
        return fields


class RetryIn(BaseModel):
    """Without job_ids, the oldest failed jobs are retried."""

    job_ids: Annotated[list[uuid.UUID], Limit(min_length=1, max_length=100)] | None = None
    limit: Annotated[int, Limit(ge=1, le=100)] = 100


class UserOut(Out):
    id: uuid.UUID
    email: str
    name: str


class FieldOut(Out):
    name: str
    type: FieldType
    description: str


class ModelOut(Out):
    id: uuid.UUID
    name: str
    created_at: datetime
    has_sample: bool
    fields: list[FieldOut]


class JobOut(Out):
    id: uuid.UUID
    document_id: uuid.UUID
    model_id: uuid.UUID
    model_name: str
    file_name: str
    mime_type: str
    page_count: int
    status: JobStatus
    attempts: int
    error_code: str | None
    error_message: str | None
    queued_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class JobDetail(JobOut):
    fields: list[FieldOut]
    result: dict | None


class RetryOut(BaseModel):
    retried: list[uuid.UUID]
    failed_to_queue: list[uuid.UUID]
