"""Cadastro, login e logout (spec, seções 6.3 e 7.2).

Cadastro e login abrem uma sessão nova e devolvem o cookie `tca_session`.
Estas rotas fazem o commit por conta própria, antes de mexer no arquivo da
foto e de montar a resposta com o cookie (seção 6.2).
"""

import asyncio
import logging
from uuid import uuid4

from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import delete, or_, select
from sqlalchemy.exc import IntegrityError

from app.auth.deps import now
from app.auth.passwords import hash_password, needs_rehash, verify_password
from app.config import Settings
from app.db.models import AuthSession, User
from app.db.session import DbSession
from app.errors import ApiError, avatar_too_large, validation_error
from app.schemas import ErrorOut, UserEnvelope, UserOut
from app.security import (
    COOKIE_NAME,
    LoginThrottle,
    clear_session_cookie,
    client_ip,
    create_auth_session,
    hash_token,
    set_session_cookie,
)
from app.users import validation
from app.users.avatar import delete_avatar_file, process_avatar, save_avatar
from app.users.validation import FieldError

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/auth", tags=["autenticação"])

READ_CHUNK = 64 * 1024


def _settings(request: Request) -> Settings:
    return request.app.state.settings


def _throttle(request: Request) -> LoginThrottle:
    return request.app.state.login_throttle


def short(value: object) -> str:
    """Só os 8 primeiros caracteres de um ID no log (seção 6.9)."""
    return str(value)[:8]


async def read_limited(upload: UploadFile, max_bytes: int) -> bytes:
    """Lê o arquivo em blocos e para logo depois do limite (413)."""
    parts: list[bytes] = []
    size = 0
    while chunk := await upload.read(READ_CHUNK):
        size += len(chunk)
        if size > max_bytes:
            raise avatar_too_large()
        parts.append(chunk)
    return b"".join(parts)


def _conflict_from(error: IntegrityError) -> ApiError:
    """Username ou email repetido que passou pela checagem e esbarrou no
    UNIQUE do banco (dois cadastros iguais ao mesmo tempo)."""
    text = str(error.orig)
    if "uq_users_username" in text:
        return ApiError("username_taken")
    if "uq_users_email" in text:
        return ApiError("email_taken")
    raise error


def _with_session_cookie(
    status_code: int, user: User, token: str, settings: Settings
) -> JSONResponse:
    body = UserEnvelope(user=UserOut.from_model(user)).model_dump(mode="json")
    response = JSONResponse(body, status_code=status_code)
    set_session_cookie(response, token, settings)
    return response


@router.post(
    "/register",
    status_code=201,
    response_model=UserEnvelope,
    summary="Cadastro e login automático",
    responses={
        403: {"model": ErrorOut, "description": "forbidden_origin"},
        409: {"model": ErrorOut, "description": "username_taken ou email_taken"},
        413: {"model": ErrorOut, "description": "file_too_large (foto acima de 2 MB)"},
        415: {"model": ErrorOut, "description": "unsupported_image"},
        422: {"model": ErrorOut, "description": "invalid_request, com fields"},
    },
)
async def register(
    request: Request,
    db: DbSession,
    full_name: str | None = Form(None),
    username: str | None = Form(None),
    email: str | None = Form(None),
    password: str | None = Form(None),
    bio: str | None = Form(None),
    avatar: UploadFile | None = File(None),
) -> JSONResponse:
    settings = _settings(request)

    # 1. Campos (7.2): junta todos os erros para o front mostrar de uma vez.
    fields: dict[str, str] = {}
    values: dict[str, str | None] = {}
    for name, check, raw in (
        ("full_name", validation.full_name, full_name),
        ("username", validation.username, username),
        ("email", validation.email, email),
        ("bio", validation.bio, bio),
    ):
        try:
            values[name] = check(raw)
        except FieldError as error:
            fields[name] = str(error)
    try:
        validation.password(
            password,
            username=values.get("username") or "",
            email=values.get("email") or "",
        )
    except FieldError as error:
        fields["password"] = str(error)
    if fields:
        raise validation_error(_in_form_order(fields))
    assert password is not None

    # 2. Unicidade, sem diferenciar maiúsculas: os dois já estão em minúsculas.
    taken = await db.execute(
        select(User.username, User.email).where(
            or_(User.username == values["username"], User.email == values["email"])
        )
    )
    rows = taken.all()
    if any(row.username == values["username"] for row in rows):
        raise ApiError("username_taken")
    if rows:
        raise ApiError("email_taken")

    # 3. Foto: validada antes de qualquer gravação. Foto inválida, nada gravado.
    webp: bytes | None = None
    if avatar is not None and (avatar.filename or avatar.size):
        data = await read_limited(avatar, settings.avatar_max_bytes)
        webp = await asyncio.to_thread(process_avatar, data)

    # 4. Usuário, foto e sessão; commit antes de responder.
    user = User(
        id=uuid4(),
        full_name=values["full_name"],
        username=values["username"],
        email=values["email"],
        password_hash=await hash_password(password),
        bio=values["bio"],
        created_at=now(request),
        updated_at=now(request),
    )
    db.add(user)
    avatar_path: str | None = None
    try:
        if webp is not None:
            avatar_path = save_avatar(settings.upload_dir, user.id, webp)
            user.avatar_path = avatar_path
        token = await create_auth_session(db, user.id, settings, now(request))
        await db.commit()
    except IntegrityError as error:
        delete_avatar_file(settings.upload_dir, avatar_path)
        await db.rollback()
        raise _conflict_from(error) from None
    except BaseException:
        delete_avatar_file(settings.upload_dir, avatar_path)
        raise

    logger.info("user_registered user=%s avatar=%s", short(user.id), webp is not None)
    return _with_session_cookie(201, user, token, settings)


def _in_form_order(fields: dict[str, str]) -> dict[str, str]:
    """`fields` na ordem do formulário, para a `message` descrever o primeiro."""
    order = ["full_name", "username", "email", "password", "bio"]
    return {name: fields[name] for name in order if name in fields}


class LoginIn(BaseModel):
    login: str | None = Field(default=None, max_length=254)
    password: str | None = Field(default=None, max_length=1024)


@router.post(
    "/login",
    response_model=UserEnvelope,
    summary="Login por username ou email",
    responses={
        401: {"model": ErrorOut, "description": "invalid_credentials"},
        403: {"model": ErrorOut, "description": "forbidden_origin"},
        422: {"model": ErrorOut, "description": "invalid_request, com fields"},
        429: {"model": ErrorOut, "description": "too_many_attempts, com Retry-After"},
    },
)
async def login(request: Request, body: LoginIn, db: DbSession) -> JSONResponse:
    settings = _settings(request)
    throttle = _throttle(request)

    fields: dict[str, str] = {}
    if not body.login or not body.login.strip():
        fields["login"] = validation.MESSAGES["required"]
    if not body.password:
        fields["password"] = validation.MESSAGES["required"]
    if fields:
        raise validation_error(fields)
    assert body.login is not None and body.password is not None

    ip = client_ip(request)
    key = throttle.key(ip, body.login)
    wait = throttle.retry_after(key)
    if wait:
        # Bloqueado: nem confere a senha, e a tentativa não prolonga o bloqueio.
        logger.warning("login_locked ip=%s retry_after=%d", ip, wait)
        raise ApiError("too_many_attempts", headers={"Retry-After": str(wait)})

    login_value = body.login.strip().lower()
    user = await db.scalar(
        select(User).where(or_(User.username == login_value, User.email == login_value))
    )
    # Sem usuário, confere contra um hash fixo: o tempo é o mesmo nos dois casos.
    ok = await verify_password(user.password_hash if user else None, body.password)
    if not ok or user is None:
        locked = throttle.register_failure(key)
        logger.warning("login_failed ip=%s locked=%s", ip, locked)
        raise ApiError("invalid_credentials")

    throttle.reset(key)
    if needs_rehash(user.password_hash):
        user.password_hash = await hash_password(body.password)
    token = await create_auth_session(db, user.id, settings, now(request))
    await db.commit()
    logger.info("login_ok user=%s", short(user.id))
    return _with_session_cookie(200, user, token, settings)


@router.post(
    "/logout",
    status_code=204,
    summary="Logout (204 mesmo sem sessão)",
    responses={403: {"model": ErrorOut, "description": "forbidden_origin"}},
)
async def logout(request: Request, db: DbSession) -> Response:
    token = request.cookies.get(COOKIE_NAME)
    if token:
        await db.execute(delete(AuthSession).where(AuthSession.token_hash == hash_token(token)))
        await db.commit()
    response = Response(status_code=204)
    clear_session_cookie(response, _settings(request))
    return response
