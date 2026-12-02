"""Dependências compartilhadas das rotas do stub."""

from fastapi import Depends, Query, Request

from stub.errors import invalid_request
from stub.state import COOKIE_NAME, SESSION_TTL_S, StoredUser, StubState

def get_state(request: Request) -> StubState:
    return request.app.state.stub


def session_token(request: Request) -> str | None:
    return request.cookies.get(COOKIE_NAME)


def current_user(
    request: Request, state: StubState = Depends(get_state)
) -> StoredUser:
    return state.user_by_token(session_token(request))


def paging(
    limit: int = Query(50, description="De 1 a 100."),
    offset: int = Query(0, description="A partir de 0."),
) -> tuple[int, int]:
    if not 1 <= limit <= 100:
        raise invalid_request("limit deve estar entre 1 e 100.")
    if offset < 0:
        raise invalid_request("offset deve ser maior ou igual a 0.")
    return limit, offset


def set_session_cookie(response, token: str) -> None:
    response.set_cookie(
        COOKIE_NAME,
        token,
        max_age=SESSION_TTL_S,
        path="/api",
        httponly=True,
        samesite="lax",
    )


def clear_session_cookie(response) -> None:
    response.delete_cookie(COOKIE_NAME, path="/api", httponly=True, samesite="lax")

