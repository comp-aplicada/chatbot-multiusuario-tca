"""Cadastro, login e logout (seção 7.2).

Sem Argon2id e sem banco: a senha fica em memória, em texto, e o token da
sessão é guardado só como SHA-256. A versão de verdade é a issue #59.
"""

import logging
from uuid import uuid4

from fastapi import APIRouter, Depends, File, Form, Request, Response, UploadFile
from fastapi.responses import JSONResponse

from stub.deps import clear_session_cookie, get_state, session_token, set_session_cookie
from stub.errors import api_error, validation_error
from stub.schemas import ErrorOut, LoginIn, UserEnvelope
from stub.state import AVATAR_MAX_BYTES, StoredUser, StubState
from stub.validation import (
    AUSENTE,
    FIELD_MESSAGES,
    detect_image_type,
    normalize_bio,
    normalize_email,
    normalize_full_name,
    normalize_username,
    password_problem,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/auth", tags=["auth"])


def avatar_from(data: bytes) -> tuple[bytes, str]:
    """Valida a imagem pela assinatura. O corte para 512x512 e a regravação
    em WebP são da #59; aqui a imagem é guardada como veio."""
    if len(data) > AVATAR_MAX_BYTES:
        raise api_error(413, "avatar_too_large")
    tipo = detect_image_type(data)
    if tipo is None:
        raise api_error(415, "unsupported_image")
    return data, tipo


@router.post(
    "/register",
    status_code=201,
    response_model=UserEnvelope,
    summary="Cadastrar e já entrar",
    responses={
        409: {"model": ErrorOut, "description": "username_taken ou email_taken"},
        413: {"model": ErrorOut, "description": "file_too_large (foto)"},
        415: {"model": ErrorOut, "description": "unsupported_image"},
        422: {"model": ErrorOut, "description": "invalid_request, com fields"},
    },
)
async def register(
    full_name: str = Form(""),
    username: str = Form(""),
    email: str = Form(""),
    password: str = Form(""),
    bio: str | None = Form(None),
    avatar: UploadFile | None = File(None),
    state: StubState = Depends(get_state),
) -> JSONResponse:
    fields: dict[str, str] = {}
    nome = normalize_full_name(full_name)
    usuario = normalize_username(username)
    endereco = normalize_email(email)
    descricao = normalize_bio(bio)
    if nome is None:
        fields["full_name"] = FIELD_MESSAGES["full_name"]
    if usuario is None:
        fields["username"] = FIELD_MESSAGES["username"]
    if endereco is None:
        fields["email"] = FIELD_MESSAGES["email"]
    problema = password_problem(password, usuario or "", endereco or "")
    if problema:
        fields["password"] = problema
    if descricao is AUSENTE:
        fields["bio"] = FIELD_MESSAGES["bio"]
    if fields:
        raise validation_error(fields)
    assert nome and usuario and endereco

    if state.username_taken(usuario):
        raise api_error(409, "username_taken")
    if state.email_taken(endereco):
        raise api_error(409, "email_taken")

    # Cadastro com foto inválida não grava nada: a validação vem antes do insert.
    foto = avatar_from(await avatar.read()) if avatar is not None else None

    agora = state.now()
    user = StoredUser(
        id=str(uuid4()),
        full_name=nome,
        username=usuario,
        email=endereco,
        password=password,
        bio=descricao,
        created_at=agora,
        updated_at=agora,
        avatar=foto,
    )
    state.users[user.id] = user
    logger.info("user_registered user=%s", user.username)
    response = JSONResponse(status_code=201, content={"user": state.user_json(user)})
    set_session_cookie(response, state.open_session(user.id))
    return response


@router.post(
    "/login",
    response_model=UserEnvelope,
    summary="Entrar por username ou email",
    responses={
        401: {"model": ErrorOut, "description": "invalid_credentials"},
        429: {"model": ErrorOut, "description": "too_many_attempts"},
        422: {"model": ErrorOut, "description": "invalid_request, com fields"},
    },
)
async def login(
    request: Request, body: LoginIn, state: StubState = Depends(get_state)
) -> JSONResponse:
    fields: dict[str, str] = {}
    if not body.login.strip():
        fields["login"] = FIELD_MESSAGES["required"]
    if not body.password:
        fields["password"] = FIELD_MESSAGES["required"]
    if fields:
        raise validation_error(fields)

    # Bloqueio por (ip, login), como na seção 6.9.
    ip = request.headers.get("X-Real-IP", "local")
    chave = f"{ip}|{body.login.strip().lower()}"
    espera = state.locked_seconds(chave)
    if espera > 0:
        logger.info("login_locked ip=%s", ip)
        raise api_error(429, "too_many_attempts", {"Retry-After": str(espera)})

    user = state.user_by_login(body.login)
    if user is None or user.password != body.password:
        state.register_failure(chave)
        logger.info("login_failed ip=%s", ip)
        raise api_error(401, "invalid_credentials")

    state.login_failures.pop(chave, None)
    logger.info("login_ok user=%s", user.username)
    response = JSONResponse(status_code=200, content={"user": state.user_json(user)})
    set_session_cookie(response, state.open_session(user.id))
    return response


@router.post(
    "/logout",
    status_code=204,
    summary="Sair (204 mesmo sem sessão)",
)
async def logout(request: Request, state: StubState = Depends(get_state)) -> Response:
    state.close_session(session_token(request))
    response = Response(status_code=204)
    clear_session_cookie(response)
    return response
