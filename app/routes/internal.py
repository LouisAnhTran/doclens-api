"""For DocLens Ops only. The frontend proxy and the ingress must not forward /internal."""

import secrets

from fastapi import APIRouter, Depends, Header, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db import get_db
from app.jobs import queue_job, reset_failed
from app.queue import Publisher, get_publisher
from app.schemas import RetryIn, RetryOut
from app.tables import Job


async def require_service(authorization: str = Header(default="")) -> None:
    expected = get_settings().internal_api_token.get_secret_value()
    if not expected:
        raise HTTPException(404)
    if not secrets.compare_digest(authorization.encode(), f"Bearer {expected}".encode()):
        raise HTTPException(401)


router = APIRouter(
    prefix="/internal", dependencies=[Depends(require_service)], include_in_schema=False
)


@router.post("/jobs/retry", response_model=RetryOut)
async def retry_failed_jobs(
    body: RetryIn,
    db: AsyncSession = Depends(get_db),
    publisher: Publisher = Depends(get_publisher),
):
    chosen = select(Job.id).where(Job.status == "failed")
    if body.job_ids:
        chosen = chosen.where(Job.id.in_(body.job_ids))
    chosen = chosen.order_by(Job.queued_at).limit(body.limit).with_for_update(skip_locked=True)
    ids = list(await db.scalars(reset_failed(Job.id.in_(chosen))))
    await db.commit()
    result = RetryOut(retried=[], failed_to_queue=[])
    for job_id in ids:
        queued = await queue_job(db, publisher, job_id)
        (result.retried if queued else result.failed_to_queue).append(job_id)
    return result
