"""Rotas de `/api/users/me` (spec, seção 7.3).

Por enquanto só o `GET`, que é a rota protegida que o front usa para saber se
há sessão. Edição de perfil, senha e foto entram na #60.
"""

from fastapi import APIRouter

from app.auth.deps import CurrentUser
from app.schemas import ErrorOut, UserEnvelope, UserOut

router = APIRouter(prefix="/api/users", tags=["usuário"])


@router.get(
    "/me",
    response_model=UserEnvelope,
    summary="Perfil do usuário logado",
    responses={401: {"model": ErrorOut, "description": "unauthenticated"}},
)
async def get_me(user: CurrentUser) -> UserEnvelope:
    return UserEnvelope(user=UserOut.from_model(user))
