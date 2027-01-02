import logging
import uuid

from anyio import to_thread
from fastapi import APIRouter, Depends, HTTPException, Response, UploadFile
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.auth import current_user
from app.db import get_db
from app.defaults import DEFAULT_FIELDS
from app.files import EXTENSIONS, count_pages, read_upload
from app.schemas import FieldIn, FieldOut, ModelIn, ModelOut
from app.storage import Storage, get_storage
from app.tables import Field, Model, User

log = logging.getLogger(__name__)
router = APIRouter()


async def own_model(
    model_id: uuid.UUID,
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
) -> Model:
    model = await db.scalar(
        select(Model)
        .where(Model.id == model_id, Model.user_id == user.id)
        .options(selectinload(Model.fields))
    )
    if model is None:
        raise HTTPException(404, "Model not found.")
    return model


def to_out(model: Model) -> ModelOut:
    return ModelOut(
        id=model.id,
        name=model.name,
        created_at=model.created_at,
        has_sample=model.sample_file_key is not None,
        fields=[FieldOut.model_validate(f) for f in model.fields],
    )


@router.get("/default-fields", response_model=list[FieldOut])
async def default_fields(_: User = Depends(current_user)):
    return DEFAULT_FIELDS


@router.post("/models", response_model=ModelOut, status_code=201)
async def create_model(
    body: ModelIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)
):
    fields = body.fields or [FieldIn(**f) for f in DEFAULT_FIELDS]
    model = Model(
        user_id=user.id,
        name=body.name,
        fields=[Field(position=i, **f.model_dump()) for i, f in enumerate(fields, start=1)],
    )
    db.add(model)
    await db.commit()
    await db.refresh(model, ["created_at"])
    return to_out(model)


@router.get("/models", response_model=list[ModelOut])
async def list_models(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    models = await db.scalars(
        select(Model)
        .where(Model.user_id == user.id)
        .options(selectinload(Model.fields))
        .order_by(Model.created_at.desc())
    )
    return [to_out(m) for m in models]


@router.get("/models/{model_id}", response_model=ModelOut)
async def get_model(model: Model = Depends(own_model)):
    return to_out(model)


@router.delete("/models/{model_id}", status_code=204)
async def delete_model(
    model: Model = Depends(own_model),
    db: AsyncSession = Depends(get_db),
    storage: Storage = Depends(get_storage),
):
    await db.delete(model)
    await db.commit()
    try:
        await storage.delete_prefix(f"models/{model.id}/")
    except Exception:
        # The rows are gone, so nobody can reach the files. Leave a trace for clean-up.
        log.exception("files left behind", extra={"model_id": str(model.id)})


@router.put("/models/{model_id}/sample", response_model=ModelOut)
async def upload_sample(
    file: UploadFile,
    model: Model = Depends(own_model),
    db: AsyncSession = Depends(get_db),
    storage: Storage = Depends(get_storage),
):
    data, mime_type = await read_upload(file)
    try:
        await to_thread.run_sync(count_pages, data, mime_type)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    key = f"models/{model.id}/sample.{EXTENSIONS[mime_type]}"
    await storage.put(key, data, mime_type)
    model.sample_file_key, model.sample_mime_type = key, mime_type
    await db.commit()
    return to_out(model)


@router.get("/models/{model_id}/sample")
async def view_sample(model: Model = Depends(own_model), storage: Storage = Depends(get_storage)):
    if model.sample_file_key is None:
        raise HTTPException(404, "This model has no sample document.")
    return Response(await storage.get(model.sample_file_key), media_type=model.sample_mime_type)
