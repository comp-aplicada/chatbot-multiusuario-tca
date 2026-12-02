"""Rotas de `/api/users/me` (spec, seções 6.4 e 7.3).

Perfil, troca de senha e foto. Todas agem só sobre o usuário do cookie: não há
rota que receba o ID de outro usuário.
"""

import asyncio
import hashlib
import logging
from typing import Annotated

from fastapi import APIRouter, File, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError

from app.auth.deps import CurrentUser, now
from app.auth.passwords import hash_password, verify_password
from app.auth.routes import read_limited, short
from app.config import Settings
from app.db.models import AuthSession, User
from app.db.session import DbSession
from app.errors import ApiError, validation_error
from app.schemas import ErrorOut, UserEnvelope, UserOut
from app.security import COOKIE_NAME, hash_token
from app.users import validation
from app.users.avatar import delete_avatar_file, process_avatar, save_avatar
from app.users.validation import FieldError

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/users", tags=["usuário"])

UNAUTHENTICATED = {401: {"model": ErrorOut, "description": "unauthenticated"}}
FORBIDDEN_ORIGIN = {403: {"model": ErrorOut, "description": "forbidden_origin"}}


def _settings(request: Request) -> Settings:
    return request.app.state.settings


@router.get(
    "/me",
    response_model=UserEnvelope,
    summary="Perfil do usuário logado",
    responses=UNAUTHENTICATED,
)
async def get_me(user: CurrentUser) -> UserEnvelope:
    return UserEnvelope(user=UserOut.from_model(user))


# Perfil (7.3)


class ProfileUpdate(BaseModel):
    """Todos opcionais: campo ausente não muda. `bio: null` ou `""` apaga a
    descrição; `full_name` e `email` não aceitam null."""

    full_name: str | None = Field(default=None, max_length=1000)
    email: str | None = Field(default=None, max_length=1000)
    bio: str | None = Field(default=None, max_length=5000)
    current_password: str | None = Field(default=None, max_length=1024)


@router.patch(
    "/me",
    response_model=UserEnvelope,
    summary="Editar nome, email e descrição",
    responses={
        **UNAUTHENTICATED,
        **FORBIDDEN_ORIGIN,
        409: {"model": ErrorOut, "description": "email_taken"},
        422: {"model": ErrorOut, "description": "invalid_request ou wrong_password"},
    },
)
async def update_me(
    request: Request, body: ProfileUpdate, user: CurrentUser, db: DbSession
) -> UserEnvelope:
    sent = body.model_fields_set
    fields: dict[str, str] = {}
    changes: dict[str, str | None] = {}

    for name, check in (("full_name", validation.full_name), ("email", validation.email)):
        if name in sent:
            try:
                # null cai no "Campo obrigatório." da regra do cadastro
                changes[name] = check(getattr(body, name))
            except FieldError as error:
                fields[name] = str(error)
    if "bio" in sent:
        try:
            changes["bio"] = validation.bio(body.bio)
        except FieldError as error:
            fields["bio"] = str(error)
    if fields:
        raise validation_error(fields)

    # Trocar o email exige a senha atual no mesmo corpo (6.4). O mesmo email,
    # com outra caixa, não é troca: ele já chega em minúsculas.
    new_email = changes.get("email")
    if new_email is not None and new_email != user.email:
        if not body.current_password or not await verify_password(
            user.password_hash, body.current_password
        ):
            raise ApiError("wrong_password")
        taken = await db.scalar(
            select(User.id).where(User.email == new_email, User.id != user.id)
        )
        if taken is not None:
            raise ApiError("email_taken")
    else:
        changes.pop("email", None)

    for name, value in changes.items():
        setattr(user, name, value)
    if changes:
        user.updated_at = now(request)
        try:
            await db.commit()
        except IntegrityError:
            # Outro usuário gravou o mesmo email entre a checagem e o commit.
            await db.rollback()
            raise ApiError("email_taken") from None
        logger.info("profile_updated user=%s fields=%s", short(user.id), ",".join(sorted(changes)))
    return UserEnvelope(user=UserOut.from_model(user))


# Senha (6.3, item 6)


class PasswordChange(BaseModel):
    current_password: str | None = Field(default=None, max_length=1024)
    new_password: str | None = Field(default=None, max_length=1024)


@router.put(
    "/me/password",
    status_code=204,
    summary="Trocar a senha; as outras sessões são encerradas",
    responses={
        **UNAUTHENTICATED,
        **FORBIDDEN_ORIGIN,
        422: {"model": ErrorOut, "description": "wrong_password ou invalid_request"},
    },
)
async def change_password(
    request: Request, body: PasswordChange, user: CurrentUser, db: DbSession
) -> Response:
    if not body.current_password or not await verify_password(
        user.password_hash, body.current_password
    ):
        raise ApiError("wrong_password")
    try:
        new_password = validation.password(
            body.new_password, username=user.username, email=user.email
        )
    except FieldError as error:
        raise validation_error({"new_password": str(error)}) from None

    user.password_hash = await hash_password(new_password)
    user.updated_at = now(request)
    # Mantém só a sessão desta requisição: quem tinha a senha antiga em outro
    # navegador perde o acesso na hora.
    current = hash_token(request.cookies[COOKIE_NAME])
    result = await db.execute(
        delete(AuthSession).where(
            AuthSession.user_id == user.id, AuthSession.token_hash != current
        )
    )
    await db.commit()
    logger.info("password_changed user=%s other_sessions=%d", short(user.id), result.rowcount)
    return Response(status_code=204)


# Foto (6.4)


@router.put(
    "/me/avatar",
    response_model=UserEnvelope,
    summary="Enviar a foto de perfil",
    responses={
        **UNAUTHENTICATED,
        **FORBIDDEN_ORIGIN,
        413: {"model": ErrorOut, "description": "file_too_large (acima de 2 MB)"},
        415: {"model": ErrorOut, "description": "unsupported_image"},
        422: {"model": ErrorOut, "description": "invalid_request (sem o campo avatar)"},
    },
)
async def put_avatar(
    request: Request,
    user: CurrentUser,
    db: DbSession,
    avatar: Annotated[UploadFile | None, File()] = None,
) -> UserEnvelope:
    settings = _settings(request)
    if avatar is None:
        raise validation_error({"avatar": validation.MESSAGES["required"]})
    data = await read_limited(avatar, settings.avatar_max_bytes)
    webp = await asyncio.to_thread(process_avatar, data)

    had_avatar = user.avatar_path is not None
    # O nome do arquivo é o ID do usuário: a foto nova substitui a antiga.
    user.avatar_path = save_avatar(settings.upload_dir, user.id, webp)
    user.updated_at = now(request)
    try:
        await db.commit()
    except BaseException:
        if not had_avatar:
            delete_avatar_file(settings.upload_dir, user.avatar_path)
        raise
    logger.info("avatar_updated user=%s bytes=%d", short(user.id), len(webp))
    return UserEnvelope(user=UserOut.from_model(user))


@router.get(
    "/me/avatar",
    summary="Imagem da foto de perfil",
    response_class=Response,
    responses={
        200: {"content": {"image/webp": {}}, "description": "Foto em WebP"},
        304: {"description": "A foto não mudou (If-None-Match)"},
        **UNAUTHENTICATED,
        404: {"model": ErrorOut, "description": "avatar_not_found"},
    },
)
async def get_avatar(request: Request, user: CurrentUser) -> Response:
    if user.avatar_path is None:
        raise ApiError("avatar_not_found")
    path = _settings(request).upload_dir / user.avatar_path
    try:
        data = await asyncio.to_thread(path.read_bytes)
    except FileNotFoundError:
        logger.error("avatar_file_missing user=%s", short(user.id))
        raise ApiError("avatar_not_found") from None

    # ETag pelo conteúdo: muda quando a foto muda, e só então o navegador baixa.
    etag = f'"{hashlib.sha256(data).hexdigest()[:32]}"'
    headers = {
        "ETag": etag,
        "Cache-Control": "private, no-cache",
        "X-Content-Type-Options": "nosniff",
    }
    if etag in _if_none_match(request):
        return Response(status_code=304, headers=headers)
    return Response(content=data, media_type="image/webp", headers=headers)


def _if_none_match(request: Request) -> set[str]:
    header = request.headers.get("if-none-match", "")
    return {tag.strip().removeprefix("W/") for tag in header.split(",") if tag.strip()}


@router.delete(
    "/me/avatar",
    status_code=204,
    summary="Remover a foto de perfil",
    responses={**UNAUTHENTICATED, **FORBIDDEN_ORIGIN},
)
async def delete_avatar(request: Request, user: CurrentUser, db: DbSession) -> Response:
    old_path = user.avatar_path
    if old_path is not None:
        user.avatar_path = None
        user.updated_at = now(request)
        await db.commit()
        # O arquivo só sai depois do commit (6.2).
        delete_avatar_file(_settings(request).upload_dir, old_path)
        logger.info("avatar_deleted user=%s", short(user.id))
    return Response(status_code=204)
