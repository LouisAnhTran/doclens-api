import base64
import hashlib

import pytest
from joserfc.jwk import RSAKey
from sqlalchemy import text

from app.auth import SESSION_COOKIE, hash_token
from app.db import get_engine
from tests.conftest import begin_login, claims_for


async def test_login_creates_a_session(sign_in):
    browser = await sign_in("alice")
    me = (await browser.get("/me")).json()
    assert (me["email"], me["name"]) == ("alice@example.com", "Alice")


async def test_second_login_reuses_the_user(sign_in):
    first, second = await sign_in("alice"), await sign_in("alice")
    assert (await first.get("/me")).json()["id"] == (await second.get("/me")).json()["id"]


async def test_login_request_uses_pkce_and_only_basic_scopes(new_browser, google):
    browser = new_browser()
    sent = await begin_login(browser)
    assert sent["scope"] == "openid email profile"
    google.claims = claims_for("alice", sent["nonce"])
    await browser.get("/auth/google/callback", params={"code": "c", "state": sent["state"]})
    verifier = google.token_request["code_verifier"]
    digest = hashlib.sha256(verifier.encode()).digest()
    assert base64.urlsafe_b64encode(digest).rstrip(b"=").decode() == sent["code_challenge"]


async def test_cookie_is_protected_and_only_its_hash_is_stored(new_browser, google):
    browser = new_browser()
    sent = await begin_login(browser)
    google.claims = claims_for("alice", sent["nonce"])
    response = await browser.get(
        "/auth/google/callback", params={"code": "c", "state": sent["state"]}
    )
    cookie = next(c for c in response.headers.get_list("set-cookie") if SESSION_COOKIE in c)
    assert "httponly" in cookie.lower() and "samesite=lax" in cookie.lower()
    token = browser.cookies[SESSION_COOKIE]
    async with get_engine().connect() as connection:
        stored = await connection.scalar(text("SELECT token_hash FROM sessions"))
    assert stored == hash_token(token) != token


@pytest.mark.parametrize(
    "changes",
    [
        {"nonce": "wrong"},
        {"aud": "another-app"},
        {"iss": "https://evil.example"},
        {"exp": 1},
    ],
)
async def test_bad_id_tokens_are_refused(new_browser, google, changes):
    browser = new_browser()
    sent = await begin_login(browser)
    google.claims = claims_for("alice", sent["nonce"]) | changes
    response = await browser.get(
        "/auth/google/callback", params={"code": "c", "state": sent["state"]}
    )
    assert response.headers["location"].endswith("?login=failed")
    assert (await browser.get("/me")).status_code == 401


async def test_id_token_signed_by_someone_else_is_refused(new_browser, google):
    browser = new_browser()
    sent = await begin_login(browser)
    google.claims = claims_for("alice", sent["nonce"])
    original = google.handle
    attacker = RSAKey.generate_key(2048, {"kid": "one"})

    def handle(request):
        real = google.key
        if not request.url.path.endswith("/certs"):
            google.key = attacker
        try:
            return original(request)
        finally:
            google.key = real

    browser._transport.app.state.google._http._transport.handler = handle
    response = await browser.get(
        "/auth/google/callback", params={"code": "c", "state": sent["state"]}
    )
    assert response.headers["location"].endswith("?login=failed")


async def test_login_fails_with_wrong_state_or_from_another_browser(new_browser, google):
    browser, other = new_browser(), new_browser()
    sent = await begin_login(browser)
    google.claims = claims_for("alice", sent["nonce"])
    wrong = await browser.get("/auth/google/callback", params={"code": "c", "state": "wrong"})
    stolen = await other.get("/auth/google/callback", params={"code": "c", "state": sent["state"]})
    assert wrong.headers["location"].endswith("?login=failed")
    assert stolen.headers["location"].endswith("?login=failed")


async def test_google_changing_its_keys_does_not_break_login(new_browser, google):
    for kid in ("one", "two"):
        google.key = RSAKey.generate_key(2048, {"kid": kid})
        browser = new_browser()
        sent = await begin_login(browser)
        google.claims = claims_for("alice", sent["nonce"])
        await browser.get("/auth/google/callback", params={"code": "c", "state": sent["state"]})
        assert (await browser.get("/me")).status_code == 200


async def test_logout_ends_the_session_on_the_server(sign_in, new_browser):
    browser = await sign_in()
    token = browser.cookies[SESSION_COOKIE]
    assert (await browser.post("/auth/logout")).status_code == 204
    copy = new_browser()
    copy.cookies.set(SESSION_COOKIE, token)
    assert (await copy.get("/me")).status_code == 401


async def test_expired_session_is_refused(sign_in):
    browser = await sign_in()
    async with get_engine().begin() as connection:
        await connection.execute(text("UPDATE sessions SET expires_at = now() - interval '1s'"))
    assert (await browser.get("/me")).status_code == 401
