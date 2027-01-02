"""Tests use the real Postgres, RabbitMQ and MinIO from doclens-infra. Only Google is faked."""

import io
import os
import time
from urllib.parse import parse_qs, urlparse

import aio_pika
import httpx
import pytest
from dotenv import dotenv_values
from joserfc import jwt
from joserfc.jwk import RSAKey
from PIL import Image
from pypdf import PdfWriter

local = {**dotenv_values(".env"), **os.environ}
os.environ.update(
    DATABASE_URL=local["DATABASE_URL"].rsplit("/", 1)[0] + "/doclens_test",
    RABBITMQ_URL=local["RABBITMQ_URL"].rsplit("/", 1)[0] + "/doclens_test",
    S3_ENDPOINT=local["S3_ENDPOINT"],
    S3_ACCESS_KEY=local["S3_ACCESS_KEY"],
    S3_SECRET_KEY=local["S3_SECRET_KEY"],
    S3_BUCKET="doclens-test",
    PUBLIC_URL="http://app.test",
    COOKIE_SECURE="false",
    LOGIN_SECRET="test-login-secret-that-is-long-enough",
    GOOGLE_CLIENT_ID="test-client",
    GOOGLE_CLIENT_SECRET="test-secret",
    INTERNAL_API_TOKEN="test-internal-token",
    DAILY_DOCUMENT_LIMIT="50",
)

from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app.auth import GoogleClient  # noqa: E402
from app.db import get_engine  # noqa: E402
from app.main import app  # noqa: E402


class FakeGoogle:
    """Stands in for Google's token and key endpoints, and signs real ID tokens."""

    def __init__(self):
        self.key = RSAKey.generate_key(2048, {"kid": "one"})
        self.claims: dict = {}
        self.token_request: dict = {}

    def handle(self, request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/certs"):
            return httpx.Response(200, json={"keys": [self.key.as_dict(private=False)]})
        self.token_request = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        token = jwt.encode({"alg": "RS256", "kid": self.key.kid}, self.claims, self.key)
        return httpx.Response(200, json={"id_token": token, "access_token": "unused"})


@pytest.fixture(scope="session", autouse=True)
def database():
    config = Config("alembic.ini")
    command.downgrade(config, "base")
    command.upgrade(config, "head")


@pytest.fixture(scope="session")
async def running_app(database):
    async with app.router.lifespan_context(app):
        yield app


@pytest.fixture
def google(running_app):
    fake = FakeGoogle()
    http = httpx.AsyncClient(transport=httpx.MockTransport(fake.handle))
    original, running_app.state.google = running_app.state.google, GoogleClient(http)
    yield fake
    running_app.state.google = original


@pytest.fixture(scope="session")
async def jobs_queue():
    connection = await aio_pika.connect(os.environ["RABBITMQ_URL"])
    channel = await connection.channel()
    yield await channel.get_queue("extraction.jobs", ensure=True)
    await connection.close()


@pytest.fixture(autouse=True)
async def clean(running_app, jobs_queue):
    running_app.dependency_overrides.clear()
    async with get_engine().begin() as connection:
        await connection.execute(text("TRUNCATE users CASCADE"))
    await jobs_queue.purge()


@pytest.fixture
def new_browser(running_app):
    def make() -> httpx.AsyncClient:
        transport = httpx.ASGITransport(app=running_app)
        return httpx.AsyncClient(transport=transport, base_url="http://app.test")

    return make


async def begin_login(browser: httpx.AsyncClient) -> dict:
    response = await browser.get("/auth/google/login")
    assert response.status_code == 302
    return {k: v[0] for k, v in parse_qs(urlparse(response.headers["location"]).query).items()}


def claims_for(name: str, nonce: str) -> dict:
    now = int(time.time())
    return {
        "iss": "https://accounts.google.com",
        "aud": "test-client",
        "sub": f"google-{name}",
        "email": f"{name}@example.com",
        "name": name.title(),
        "nonce": nonce,
        "iat": now,
        "exp": now + 600,
    }


@pytest.fixture
def sign_in(new_browser, google):
    async def run(name: str = "alice") -> httpx.AsyncClient:
        browser = new_browser()
        sent = await begin_login(browser)
        google.claims = claims_for(name, sent["nonce"])
        response = await browser.get(
            "/auth/google/callback", params={"code": "one-time", "state": sent["state"]}
        )
        assert response.headers["location"] == "http://app.test"
        return browser

    return run


def make_pdf(pages: int = 1, password: str | None = None) -> bytes:
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(200, 200)
    if password:
        writer.encrypt(password)
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def make_png() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (40, 40), "white").save(buffer, "PNG")
    return buffer.getvalue()
