import uuid
from urllib.parse import quote

from anyio import to_thread
from fastapi import APIRouter, Depends, HTTPException, Query, Response, UploadFile
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.auth import current_user
from app.config import get_settings
from app.db import get_db
from app.files import EXTENSIONS, count_pages, read_upload
from app.jobs import queue_job, reset_failed, use_daily_allowance
from app.queue import Publisher, get_publisher
from app.routes.models import own_model
from app.schemas import FieldOut, JobDetail, JobOut, JobStatus
from app.storage import Storage, get_storage
from app.tables import Document, Job, Model, User

router = APIRouter()


def job_values(job: Job, document: Document, model: Model) -> dict:
    return {
        "id": job.id,
        "document_id": document.id,
        "model_id": model.id,
        "model_name": model.name,
        "file_name": document.file_name,
        "mime_type": document.mime_type,
        "page_count": document.page_count,
        "status": job.status,
        "attempts": job.attempts,
        "error_code": job.error_code,
        "error_message": job.error_message,
        "queued_at": job.queued_at,
        "started_at": job.started_at,
        "finished_at": job.finished_at,
    }


def own_jobs(user: User):
    return (
        select(Job, Document, Model)
        .join(Document, Job.document_id == Document.id)
        .join(Model, Document.model_id == Model.id)
        .where(Model.user_id == user.id)
    )


async def load_job(db: AsyncSession, user: User, job_id: uuid.UUID) -> JobDetail:
    row = (
        await db.execute(
            own_jobs(user)
            .where(Job.id == job_id)
            .options(selectinload(Model.fields))
            .execution_options(populate_existing=True)
        )
    ).one_or_none()
    if row is None:
        raise HTTPException(404, "Job not found.")
    job, document, model = row
    return JobDetail(
        **job_values(job, document, model),
        fields=[FieldOut.model_validate(f) for f in model.fields],
        result=job.result,
    )


@router.post("/models/{model_id}/documents", response_model=JobDetail, status_code=201)
async def upload_document(
    file: UploadFile,
    model: Model = Depends(own_model),
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
    storage: Storage = Depends(get_storage),
    publisher: Publisher = Depends(get_publisher),
):
    data, mime_type = await read_upload(file)
    try:
        pages = await to_thread.run_sync(count_pages, data, mime_type)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    max_pages = get_settings().max_pages
    if not 1 <= pages <= max_pages:
        raise HTTPException(422, f"Documents can have 1 to {max_pages} pages. This has {pages}.")

    document = Document(
        id=uuid.uuid4(),
        model_id=model.id,
        file_name=(file.filename or "document")[:200],
        mime_type=mime_type,
        size_bytes=len(data),
        page_count=pages,
    )
    document.file_key = f"models/{model.id}/documents/{document.id}.{EXTENSIONS[mime_type]}"
    job = Job(id=uuid.uuid4(), document_id=document.id)

    await use_daily_allowance(db, user.id)
    await storage.put(document.file_key, data, mime_type)
    db.add(document)
    await db.flush()
    db.add(job)
    await db.commit()
    await queue_job(db, publisher, job.id)
    return await load_job(db, user, job.id)


@router.get("/documents/{document_id}/file")
async def view_file(
    document_id: uuid.UUID,
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
    storage: Storage = Depends(get_storage),
):
    document = await db.scalar(
        select(Document).join(Model).where(Document.id == document_id, Model.user_id == user.id)
    )
    if document is None:
        raise HTTPException(404, "Document not found.")
    return Response(
        await storage.get(document.file_key),
        media_type=document.mime_type,
        headers={"Content-Disposition": f"inline; filename*=UTF-8''{quote(document.file_name)}"},
    )


@router.get("/jobs", response_model=list[JobOut])
async def list_jobs(
    model_id: uuid.UUID | None = None,
    status: JobStatus | None = None,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
):
    query = own_jobs(user)
    if model_id:
        query = query.where(Model.id == model_id)
    if status:
        query = query.where(Job.status == status)
    rows = await db.execute(
        query.order_by(Document.created_at.desc(), Job.id).limit(limit).offset(offset)
    )
    return [job_values(*row) for row in rows]


@router.get("/jobs/{job_id}", response_model=JobDetail)
async def get_job(
    job_id: uuid.UUID, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)
):
    return await load_job(db, user, job_id)


@router.post("/jobs/{job_id}/retry", response_model=JobDetail)
async def retry_job(
    job_id: uuid.UUID,
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
    publisher: Publisher = Depends(get_publisher),
):
    await load_job(db, user, job_id)  # 404 unless it is theirs
    if await db.scalar(reset_failed(Job.id == job_id)) is None:
        raise HTTPException(409, "Only failed jobs can be retried.")
    await use_daily_allowance(db, user.id)  # raising here also undoes the reset
    await db.commit()
    await queue_job(db, publisher, job_id)
    return await load_job(db, user, job_id)
