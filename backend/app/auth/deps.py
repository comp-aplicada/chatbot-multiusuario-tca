"""Dependência `current_user` (spec, seção 6.3, item 3)."""

from datetime import datetime
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy import select

from app.db.models import AuthSession, User
from app.db.session import DbSession
from app.errors import ApiError
from app.security import COOKIE_NAME, hash_token


def now(request: Request) -> datetime:
    """Relógio da aplicação; os testes trocam por um relógio controlado."""
    return request.app.state.clock()


async def current_user(request: Request, db: DbSession) -> User:
    """Usuário dono do cookie `tca_session`.

    Sem cookie, com cookie desconhecido ou com a sessão expirada, responde
    401 `unauthenticated`, sem dizer qual dos três aconteceu.
    """
    token = request.cookies.get(COOKIE_NAME)
    if not token:
        raise ApiError("unauthenticated")
    user = await db.scalar(
        select(User)
        .join(AuthSession, AuthSession.user_id == User.id)
        .where(
            AuthSession.token_hash == hash_token(token),
            AuthSession.expires_at > now(request),
        )
    )
    if user is None:
        raise ApiError("unauthenticated")
    return user


CurrentUser = Annotated[User, Depends(current_user)]
