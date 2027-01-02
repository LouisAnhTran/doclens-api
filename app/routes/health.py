import asyncio
import logging

from fastapi import APIRouter, Depends, Response
from sqlalchemy import text

from app.db import get_engine
from app.queue import Publisher, get_publisher
from app.storage import Storage, get_storage

log = logging.getLogger(__name__)
router = APIRouter()
TIMEOUT = 5


async def _check_database() -> None:
    async with get_engine().connect() as connection:
        await connection.execute(text("SELECT 1"))


@router.get("/health")
async def health(
    response: Response,
    storage: Storage = Depends(get_storage),
    publisher: Publisher = Depends(get_publisher),
):
    async def run(name, check) -> tuple[str, str]:
        try:
            async with asyncio.timeout(TIMEOUT):
                await check
            return name, "ok"
        except Exception as error:
            log.warning("health check failed: %s: %s", name, type(error).__name__)
            return name, "unavailable"

    checks = dict(
        await asyncio.gather(
            run("postgres", _check_database()),
            run("rabbitmq", publisher.check()),
            run("storage", storage.check()),
        )
    )
    healthy = all(v == "ok" for v in checks.values())
    response.status_code = 200 if healthy else 503
    return {"status": "ok" if healthy else "unavailable", "checks": checks}
