import logging

from fastapi import APIRouter, Cookie, Depends, Request, Response
from fastapi.responses import RedirectResponse
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from app import auth
from app.config import get_settings
from app.db import get_db
from app.schemas import UserOut
from app.tables import Session, User

log = logging.getLogger(__name__)
router = APIRouter()


def _set_cookie(response: Response, name: str, value: str, seconds: int) -> None:
    response.set_cookie(
        name,
        value,
        max_age=seconds,
        httponly=True,
        secure=get_settings().cookie_secure,
        samesite="lax",
        path="/",
    )


@router.get("/auth/google/login")
async def login():
    url, cookie = auth.start_login()
    response = RedirectResponse(url, 302)
    _set_cookie(response, auth.LOGIN_COOKIE, cookie, auth.LOGIN_SECONDS)
    return response


@router.get("/auth/google/callback")
async def callback(
    request: Request,
    code: str = "",
    state: str = "",
    cookie: str = Cookie(default="", alias=auth.LOGIN_COOKIE),
    db: AsyncSession = Depends(get_db),
):
    home = get_settings().public_url
    try:
        if not (code and state and cookie):
            raise auth.LoginError("code, state or login cookie is missing")
        claims = await request.app.state.google.finish_login(code, state, cookie)
    except auth.LoginError as error:
        log.warning("login failed: %s", error)
        response = RedirectResponse(f"{home}/?login=failed", 302)
    else:
        token = await auth.create_session(db, claims)
        response = RedirectResponse(home, 302)
        _set_cookie(response, auth.SESSION_COOKIE, token, get_settings().session_days * 86400)
    response.delete_cookie(auth.LOGIN_COOKIE, path="/")
    return response


@router.post("/auth/logout", status_code=204)
async def logout(
    db: AsyncSession = Depends(get_db),
    token: str = Cookie(default="", alias=auth.SESSION_COOKIE),
):
    await db.execute(delete(Session).where(Session.token_hash == auth.hash_token(token)))
    await db.commit()
    response = Response(status_code=204)
    response.delete_cookie(auth.SESSION_COOKIE, path="/")
    return response


@router.get("/me", response_model=UserOut)
async def me(user: User = Depends(auth.current_user)):
    return user
