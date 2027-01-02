import asyncio
import json
from pathlib import Path

import jsonschema
import pytest
from sqlalchemy import text

from app.config import get_settings
from app.db import get_engine
from app.queue import get_publisher
from tests.conftest import make_pdf, make_png

CONTRACT = Path("tests/contracts/extraction-job.schema.json")
SOURCE = Path("../doclens-infra/contracts/extraction-job.schema.json")
SERVICE = {"Authorization": "Bearer test-internal-token"}


class BrokenPublisher:
    async def publish(self, job_id):
        raise ConnectionError("RabbitMQ is down")

    async def check(self):
        raise ConnectionError("RabbitMQ is down")


@pytest.fixture
async def browser(sign_in):
    return await sign_in()


@pytest.fixture
async def model(browser):
    return (await browser.post("/models", json={"name": "Invoices"})).json()


@pytest.fixture
def upload(browser, model):
    async def run(data=None, name="invoice.pdf"):
        files = {"file": (name, data if data is not None else make_pdf())}
        return await browser.post(f"/models/{model['id']}/documents", files=files)

    return run


async def mark_failed(*job_ids):
    async with get_engine().begin() as connection:
        await connection.execute(
            text(
                "UPDATE jobs SET status = 'failed', attempts = 3, error_code = 'vlm_timeout',"
                " error_message = 'x' WHERE id = ANY(CAST(:ids AS uuid[]))"
            ),
            {"ids": list(job_ids)},
        )


async def test_upload_queues_a_job_that_follows_the_contract(upload, jobs_queue):
    response = await upload()
    job = response.json()
    assert (response.status_code, job["status"], job["page_count"]) == (201, "queued", 1)
    message = await jobs_queue.get(timeout=5)
    await message.ack()
    body = json.loads(message.body)
    jsonschema.validate(body, json.loads(CONTRACT.read_text()))
    assert body["job_id"] == job["id"]
    assert body["traceparent"]


@pytest.mark.skipif(not SOURCE.exists(), reason="doclens-infra is not next to this repo")
def test_contract_copy_is_current():
    assert CONTRACT.read_text() == SOURCE.read_text()


async def test_file_type_comes_from_content_not_name(upload):
    assert (await upload(make_png(), "really-a-png.pdf")).json()["mime_type"] == "image/png"
    assert (await upload(b"<html>hi</html>", "page.pdf")).status_code == 415


@pytest.mark.parametrize(
    ("data", "status"),
    [
        (make_pdf(5), 201),
        (make_pdf(6), 422),
        (make_pdf(password="secret"), 422),
        (b"%PDF-1.7 broken", 422),
        (b"\x89PNG\r\n\x1a\n broken", 422),
        (b"", 415),
        (b"%PDF-" + b"0" * (10 * 1024 * 1024), 413),
    ],
    ids=["five pages", "six pages", "password", "bad pdf", "bad png", "empty", "too big"],
)
async def test_upload_limits(upload, jobs_queue, data, status):
    assert (await upload(data)).status_code == status
    queued = await jobs_queue.get(fail=False, timeout=1, no_ack=True)
    assert (queued is not None) == (status == 201)


async def test_original_file_is_returned_with_a_safe_name(browser, upload):
    data = make_pdf()
    job = (await upload(data, 'évil"\r\nX: 1.pdf')).json()
    response = await browser.get(f"/documents/{job['document_id']}/file")
    assert response.content == data
    assert response.headers["x-content-type-options"] == "nosniff"
    assert "x" not in response.headers


async def test_daily_limit_holds_for_parallel_uploads_and_after_deleting(
    browser, model, upload, monkeypatch
):
    monkeypatch.setattr(get_settings(), "daily_document_limit", 3)
    codes = [r.status_code for r in await asyncio.gather(*(upload() for _ in range(6)))]
    assert sorted(codes) == [201] * 3 + [429] * 3
    await browser.delete(f"/models/{model['id']}")
    other = (await browser.post("/models", json={"name": "Again"})).json()
    files = {"file": ("a.pdf", make_pdf())}
    assert (await browser.post(f"/models/{other['id']}/documents", files=files)).status_code == 429


async def test_job_is_marked_failed_when_the_queue_is_down(upload, running_app, browser):
    running_app.dependency_overrides[get_publisher] = BrokenPublisher
    job = (await upload()).json()
    assert (job["status"], job["error_code"]) == ("failed", "queue_unavailable")
    running_app.dependency_overrides.clear()
    assert (await browser.post(f"/jobs/{job['id']}/retry")).json()["status"] == "queued"


async def test_retry_works_only_for_failed_jobs_and_only_once(browser, upload, jobs_queue):
    job = (await upload()).json()
    path = f"/jobs/{job['id']}/retry"
    assert (await browser.post(path)).status_code == 409
    await jobs_queue.purge()
    await mark_failed(job["id"])
    codes = [r.status_code for r in await asyncio.gather(*(browser.post(path) for _ in range(4)))]
    assert sorted(codes) == [200, 409, 409, 409]
    fresh = (await browser.get(f"/jobs/{job['id']}")).json()
    assert (fresh["status"], fresh["attempts"], fresh["error_code"]) == ("queued", 0, None)
    await (await jobs_queue.get(timeout=5)).ack()
    assert await jobs_queue.get(fail=False, timeout=1) is None


async def test_retry_counts_towards_the_daily_limit(browser, upload, monkeypatch):
    monkeypatch.setattr(get_settings(), "daily_document_limit", 1)
    job = (await upload()).json()
    await mark_failed(job["id"])
    assert (await browser.post(f"/jobs/{job['id']}/retry")).status_code == 429
    assert (await browser.get(f"/jobs/{job['id']}")).json()["status"] == "failed"


async def test_jobs_can_be_filtered(browser, upload, model):
    first, second = (await upload()).json(), (await upload()).json()
    await mark_failed(first["id"])
    failed = (await browser.get("/jobs", params={"status": "failed"})).json()
    everything = (await browser.get("/jobs", params={"model_id": model["id"]})).json()
    assert [j["id"] for j in failed] == [first["id"]]
    assert [j["id"] for j in everything] == [second["id"], first["id"]]


async def test_internal_retry_needs_the_service_token(new_browser, browser, monkeypatch):
    path = "/internal/jobs/retry"
    assert (await browser.post(path, json={})).status_code == 401
    wrong = {"Authorization": "Bearer wrong"}
    assert (await new_browser().post(path, json={}, headers=wrong)).status_code == 401
    monkeypatch.setattr(
        get_settings(), "internal_api_token", type(get_settings().internal_api_token)("")
    )
    empty = {"Authorization": "Bearer "}
    assert (await new_browser().post(path, json={}, headers=empty)).status_code == 404


async def test_internal_retry_requeues_only_failed_jobs(new_browser, upload):
    ids = [(await upload()).json()["id"] for _ in range(3)]
    await mark_failed(ids[0], ids[1])
    ops = new_browser()
    one = await ops.post(
        "/internal/jobs/retry", json={"job_ids": [ids[1], ids[2]]}, headers=SERVICE
    )
    assert one.json() == {"retried": [ids[1]], "failed_to_queue": []}
    rest = await ops.post("/internal/jobs/retry", json={}, headers=SERVICE)
    assert rest.json()["retried"] == [ids[0]]


async def test_health(new_browser, running_app):
    browser = new_browser()
    assert (await browser.get("/health")).json()["status"] == "ok"
    running_app.dependency_overrides[get_publisher] = BrokenPublisher
    response = await browser.get("/health")
    assert response.status_code == 503
    assert response.json()["checks"] == {
        "postgres": "ok",
        "rabbitmq": "unavailable",
        "storage": "ok",
    }


async def test_worker_database_user_is_limited(database):
    async with get_engine().connect() as connection:
        allowed = (
            await connection.execute(
                text(
                    "SELECT has_table_privilege('doclens_worker', 'users', 'SELECT'),"
                    " has_table_privilege('doclens_worker', 'sessions', 'SELECT'),"
                    " has_column_privilege('doclens_worker', 'jobs', 'document_id', 'UPDATE'),"
                    " has_column_privilege('doclens_worker', 'jobs', 'status', 'UPDATE')"
                )
            )
        ).one()
    assert tuple(allowed) == (False, False, False, True)
