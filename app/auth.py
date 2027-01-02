"""Google login (OpenID Connect with PKCE) and session cookies."""

import base64
import hashlib
import secrets
import time
import uuid
from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode

import httpx
from fastapi import Cookie, Depends, HTTPException
from joserfc import jwt
from joserfc.errors import JoseError
from joserfc.jwk import KeySet, OctKey
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db import get_db
from app.tables import Session, User

SESSION_COOKIE = "doclens_session"
LOGIN_COOKIE = "doclens_login"
LOGIN_SECONDS = 600
JWKS_SECONDS = 3600


class LoginError(Exception):
    """Login could not be completed. The message is for logs, not for the user."""


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _login_key() -> OctKey:
    return OctKey.import_key(get_settings().login_secret.get_secret_value())


def start_login() -> tuple[str, str]:
    """Returns the Google address to redirect to, and the value of the login cookie."""
    s = get_settings()
    state, nonce, verifier = (secrets.token_urlsafe(32) for _ in range(3))
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=")
    url = f"{s.google_auth_url}?" + urlencode(
        {
            "client_id": s.google_client_id,
            "redirect_uri": s.google_redirect_uri,
            "response_type": "code",
            "scope": "openid email profile",
            "state": state,
            "nonce": nonce,
            "code_challenge": challenge.decode(),
            "code_challenge_method": "S256",
        }
    )
    claims = {
        "state": state,
        "nonce": nonce,
        "verifier": verifier,
        "exp": int(time.time()) + LOGIN_SECONDS,
    }
    return url, jwt.encode({"alg": "HS256"}, claims, _login_key())


class GoogleClient:
    def __init__(self, http: httpx.AsyncClient):
        self._http = http
        self._keys: KeySet | None = None
        self._keys_at = 0.0

    async def _get_keys(self, refresh: bool = False) -> KeySet:
        if refresh or self._keys is None or time.monotonic() - self._keys_at > JWKS_SECONDS:
            response = await self._http.get(get_settings().google_jwks_url)
            response.raise_for_status()
            self._keys = KeySet.import_key_set(response.json())
            self._keys_at = time.monotonic()
        return self._keys

    async def _decode(self, id_token: str) -> dict:
        try:
            return jwt.decode(id_token, await self._get_keys(), algorithms=["RS256"]).claims
        except (JoseError, ValueError):
            # Google may have changed its keys since they were cached.
            keys = await self._get_keys(refresh=True)
            return jwt.decode(id_token, keys, algorithms=["RS256"]).claims

    async def finish_login(self, code: str, state: str, cookie: str) -> dict:
        s = get_settings()
        try:
            login = jwt.decode(cookie, _login_key(), algorithms=["HS256"]).claims
            jwt.JWTClaimsRegistry(exp={"essential": True}).validate(login)
        except (JoseError, ValueError) as error:
            raise LoginError("login cookie is invalid or expired") from error
        if not secrets.compare_digest(login["state"], state):
            raise LoginError("state does not match")

        try:
            response = await self._http.post(
                s.google_token_url,
                data={
                    "grant_type": "authorization_code",
                    "code": code,
                    "client_id": s.google_client_id,
                    "client_secret": s.google_client_secret.get_secret_value(),
                    "redirect_uri": s.google_redirect_uri,
                    "code_verifier": login["verifier"],
                },
            )
            response.raise_for_status()
            claims = await self._decode(response.json()["id_token"])
            jwt.JWTClaimsRegistry(
                leeway=60,
                iss={"essential": True, "value": s.google_issuer},
                aud={"essential": True, "value": s.google_client_id},
                exp={"essential": True},
                sub={"essential": True},
                nonce={"essential": True, "value": login["nonce"]},
            ).validate(claims)
        except (httpx.HTTPError, JoseError, KeyError, ValueError) as error:
            raise LoginError(f"Google login failed: {type(error).__name__}") from error
        return claims


async def create_session(db: AsyncSession, claims: dict) -> str:
    """Finds or creates the user, and returns a new session token."""
    profile = {"email": claims.get("email", ""), "name": claims.get("name", "")}
    user_id = await db.scalar(
        insert(User)
        .values(id=uuid.uuid4(), google_id=claims["sub"], **profile)
        .on_conflict_do_update(index_elements=[User.google_id], set_=profile)
        .returning(User.id)
    )
    now = datetime.now(UTC)
    await db.execute(delete(Session).where(Session.user_id == user_id, Session.expires_at < now))
    token = secrets.token_urlsafe(32)
    expires_at = now + timedelta(days=get_settings().session_days)
    db.add(Session(token_hash=hash_token(token), user_id=user_id, expires_at=expires_at))
    await db.commit()
    return token


async def current_user(
    db: AsyncSession = Depends(get_db),
    token: str | None = Cookie(default=None, alias=SESSION_COOKIE),
) -> User:
    if token:
        user = await db.scalar(
            select(User)
            .join(Session, Session.user_id == User.id)
            .where(Session.token_hash == hash_token(token), Session.expires_at > datetime.now(UTC))
        )
        if user:
            return user
    raise HTTPException(401, "Please sign in.")
