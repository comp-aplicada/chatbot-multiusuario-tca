"""Sessão de login, CSRF e bloqueio de tentativas (spec, seção 6.3).

O cookie `tca_session` leva um token aleatório de 256 bits; o banco guarda só
o SHA-256 dele, então quem lê o banco não consegue se passar pelo usuário. O
hash de senha (Argon2id) fica em `app/auth/passwords.py`.
"""

import hashlib
import logging
import math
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


# IP do cliente e bloqueio de tentativas de login (6.3)


def client_ip(request: Request) -> str:
    """IP do `X-Real-IP` que o Nginx define. A API não tem porta publicada,
    então só o Nginx manda esse header; sem ele (testes, uvicorn local), vale
    o IP da conexão."""
    real_ip = request.headers.get("x-real-ip", "").strip()
    if real_ip:
        return real_ip
    return request.client.host if request.client else "desconhecido"


class LoginThrottle:
    """Bloqueio de login por (ip, login em minúsculas), em memória.

    Possível porque a API roda com 1 worker (seção 3.1). Para cada chave,
    guarda os instantes das falhas dos últimos `lockout` (janela deslizante).
    Ao chegar a `max_failures`, a chave fica bloqueada por `lockout` a partir
    da última falha. Durante o bloqueio, a rota responde 429 sem conferir a
    senha, e a tentativa não prolonga o bloqueio. Um login certo zera a chave.
    """

    def __init__(
        self,
        *,
        max_failures: int,
        lockout: timedelta,
        clock: Callable[[], datetime],
    ) -> None:
        self._max_failures = max_failures
        self._lockout = lockout
        self._clock = clock
        self._failures: dict[tuple[str, str], list[datetime]] = {}
        self._locked_until: dict[tuple[str, str], datetime] = {}

    @staticmethod
    def key(ip: str, login: str) -> tuple[str, str]:
        return ip, login.strip().lower()

    def retry_after(self, key: tuple[str, str]) -> int:
        """Segundos que faltam do bloqueio, arredondados para cima; 0 se livre."""
        until = self._locked_until.get(key)
        if until is None:
            return 0
        remaining = (until - self._clock()).total_seconds()
        if remaining <= 0:
            del self._locked_until[key]
            return 0
        return math.ceil(remaining)

    def register_failure(self, key: tuple[str, str]) -> bool:
        """Registra uma falha; devolve True se a chave acabou de ser bloqueada."""
        now = self._clock()
        recent = [t for t in self._failures.get(key, []) if now - t < self._lockout]
        recent.append(now)
        self._failures[key] = recent
        if len(recent) >= self._max_failures:
            self._locked_until[key] = now + self._lockout
            self._failures.pop(key, None)
            return True
        return False

    def reset(self, key: tuple[str, str]) -> None:
        self._failures.pop(key, None)
        self._locked_until.pop(key, None)

    def prune(self) -> int:
        """Remove as chaves sem falha na janela e sem bloqueio em vigor.
        Roda na limpeza horária; devolve quantas chaves saíram."""
        now = self._clock()
        removed = 0
        for key in list(self._failures):
            if all(now - t >= self._lockout for t in self._failures[key]):
                del self._failures[key]
                removed += 1
        for key in list(self._locked_until):
            if self._locked_until[key] <= now:
                del self._locked_until[key]
                removed += 1
        return removed

    def __len__(self) -> int:
        return len(self._failures.keys() | self._locked_until.keys())
