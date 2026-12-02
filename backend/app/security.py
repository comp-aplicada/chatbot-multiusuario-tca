"""Sessão de login e CSRF (spec, seção 6.3).

O cookie `tca_session` leva um token aleatório de 256 bits; o banco guarda só
o SHA-256 dele, então quem lê o banco não consegue se passar pelo usuário. O
hash de senha (Argon2id) e o bloqueio de tentativas de login entram na #59.
"""

import hashlib
import logging
import secrets
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from urllib.parse import urlsplit
from uuid import UUID

from fastapi import Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.db.models import AuthSession
from app.errors import ApiError, error_response

logger = logging.getLogger(__name__)

COOKIE_NAME = "tca_session"
COOKIE_PATH = "/api"
UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def new_session_token() -> str:
    """Token do cookie: 32 bytes aleatórios em base64 url-safe (256 bits)."""
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    """SHA-256 em hex, o que vai para `auth_sessions.token_hash`."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


async def create_auth_session(
    db: AsyncSession, user_id: UUID, settings: Settings, now: datetime
) -> str:
    """Grava uma sessão nova e devolve o token para o cookie.

    Todo login e cadastro chama esta função: o token é sempre novo, o que
    impede fixação de sessão (6.3, item 4).
    """
    token = new_session_token()
    db.add(
        AuthSession(
            user_id=user_id,
            token_hash=hash_token(token),
            created_at=now,
            expires_at=now + timedelta(hours=settings.auth_session_ttl_h),
        )
    )
    await db.flush()
    return token


def set_session_cookie(response: Response, token: str, settings: Settings) -> None:
    response.set_cookie(
        COOKIE_NAME,
        token,
        max_age=settings.auth_session_ttl_s,
        path=COOKIE_PATH,
        httponly=True,
        samesite="lax",
        secure=settings.cookie_secure,
    )


def clear_session_cookie(response: Response, settings: Settings) -> None:
    response.delete_cookie(
        COOKIE_NAME,
        path=COOKIE_PATH,
        httponly=True,
        samesite="lax",
        secure=settings.cookie_secure,
    )


# CSRF: checagem de Origin (6.3)


def request_origin(request: Request) -> str | None:
    """`Origin` da requisição ou, sem ele, a origem do `Referer`."""
    origin = request.headers.get("origin")
    if origin:
        return origin
    referer = request.headers.get("referer")
    if referer:
        parts = urlsplit(referer)
        if parts.scheme and parts.netloc:
            return f"{parts.scheme}://{parts.netloc}"
    return None


def normalize_origin(origin: str) -> str:
    return origin.strip().rstrip("/").lower()


def make_origin_middleware(
    app_origin: str,
) -> Callable[[Request, Callable[[Request], Awaitable[Response]]], Awaitable[Response]]:
    """Middleware que recusa com 403 `forbidden_origin` os métodos que mudam
    estado em `/api/*` cuja origem não seja `APP_ORIGIN`.

    O `SameSite=Lax` do cookie já impede outro site de mandar o cookie num
    POST; esta é a segunda barreira. Sem `Origin` e sem `Referer`, recusa.
    """
    allowed = normalize_origin(app_origin)

    async def check_origin(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        if request.method in UNSAFE_METHODS and request.url.path.startswith("/api/"):
            origin = request_origin(request)
            if origin is None or normalize_origin(origin) != allowed:
                logger.warning(
                    "forbidden_origin method=%s origin=%r", request.method, origin
                )
                return error_response(ApiError("forbidden_origin"))
        return await call_next(request)

    return check_origin
