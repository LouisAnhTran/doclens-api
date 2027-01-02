import logging
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app import telemetry
from app.auth import GoogleClient
from app.config import get_settings
from app.queue import get_publisher
from app.routes import documents, health, internal, login, models
from app.storage import get_storage

log = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    await get_storage().ensure_bucket()
    async with httpx.AsyncClient(timeout=10) as http:
        app.state.google = GoogleClient(http)
        yield
    await get_publisher().close()


app = FastAPI(title="DocLens API", lifespan=lifespan)
telemetry.set_up(app)


@app.middleware("http")
async def limit_and_protect(request: Request, call_next):
    # Refuse oversized uploads before reading them. 64 KB covers the multipart wrapping.
    length = request.headers.get("content-length", "0")
    if not length.isdigit() or int(length) > get_settings().max_file_bytes + 65536:
        return JSONResponse({"detail": "The file is too large."}, 413)
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Cache-Control"] = "private, no-store"
    return response


for module in (login, models, documents, internal, health):
    app.include_router(module.router)
