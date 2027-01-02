"""Shared steps for creating and retrying jobs."""

import logging
import uuid
from datetime import UTC, datetime

from fastapi import HTTPException
from sqlalchemy import func, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.queue import Publisher
from app.tables import DailyUsage, Job

log = logging.getLogger(__name__)


async def use_daily_allowance(db: AsyncSession, user_id: uuid.UUID) -> None:
    """Counts one extraction. A single statement, so parallel uploads cannot pass the limit."""
    limit = get_settings().daily_document_limit
    statement = insert(DailyUsage).values(user_id=user_id, day=datetime.now(UTC).date(), count=1)
    count = await db.scalar(
        statement.on_conflict_do_update(
            index_elements=[DailyUsage.user_id, DailyUsage.day],
            set_={"count": DailyUsage.count + 1},
            where=DailyUsage.count < limit,
        ).returning(DailyUsage.count)
    )
    if count is None or count > limit:
        raise HTTPException(429, f"You have reached the limit of {limit} documents per day.")


async def queue_job(db: AsyncSession, publisher: Publisher, job_id: uuid.UUID) -> bool:
    """Publishes a saved job. If that fails, the job is marked failed so it can be retried."""
    try:
        await publisher.publish(job_id)
        return True
    except Exception:
        log.exception("could not publish job", extra={"job_id": str(job_id)})
        await db.execute(
            update(Job)
            .where(Job.id == job_id, Job.status == "queued")
            .values(
                status="failed",
                error_code="queue_unavailable",
                error_message="The document could not be queued. Please retry.",
                finished_at=func.now(),
            )
        )
        await db.commit()
        return False


def reset_failed(*conditions):
    """Only failed jobs match, so two clicks on Retry queue the job once."""
    return (
        update(Job)
        .where(Job.status == "failed", *conditions)
        .values(
            status="queued",
            attempts=0,
            error_code=None,
            error_message=None,
            result=None,
            queued_at=func.now(),
            started_at=None,
            finished_at=None,
        )
        .returning(Job.id)
    )
