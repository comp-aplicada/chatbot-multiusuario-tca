"""Perfil, senha, foto e dashboard (seções 7.3 e 7.6)."""

from fastapi import APIRouter, Depends, File, Request, Response, UploadFile
from fastapi.responses import JSONResponse

from stub.deps import current_user, get_state, session_token
from stub.errors import api_error, validation_error
from stub.routes.auth import avatar_from
from stub.schemas import (
    DashboardOut,
    ErrorOut,
    PasswordChangeIn,
    ProfileUpdateIn,
    UserEnvelope,
)
from stub.state import USER_QUOTA_BYTES, StoredUser, StubState
from stub.validation import (
    AUSENTE,
    FIELD_MESSAGES,
    normalize_bio,
    normalize_email,
    normalize_full_name,
    password_problem,
)

router = APIRouter(prefix="/api", tags=["usuário"])


@router.get(
    "/users/me",
    response_model=UserEnvelope,
    summary="Usuário da sessão",
    responses={401: {"model": ErrorOut, "description": "unauthenticated"}},
)
async def get_me(
    user: StoredUser = Depends(current_user), state: StubState = Depends(get_state)
) -> dict:
    return {"user": state.user_json(user)}


@router.patch(
    "/users/me",
    response_model=UserEnvelope,
    summary="Alterar nome, email ou descrição",
    responses={
        401: {"model": ErrorOut, "description": "unauthenticated"},
        409: {"model": ErrorOut, "description": "email_taken"},
        422: {"model": ErrorOut, "description": "invalid_request ou wrong_password"},
    },
)
async def update_me(
    body: ProfileUpdateIn,
    user: StoredUser = Depends(current_user),
    state: StubState = Depends(get_state),
) -> dict:
    enviados = body.model_dump(exclude_unset=True)
    fields: dict[str, str] = {}
    nome, endereco, descricao = user.full_name, user.email, user.bio

    if "full_name" in enviados:
        valor = normalize_full_name(enviados["full_name"] or "")
        if valor is None:
            fields["full_name"] = FIELD_MESSAGES["full_name"]
        else:
            nome = valor
    if "email" in enviados:
        valor = normalize_email(enviados["email"] or "")
        if valor is None:
            fields["email"] = FIELD_MESSAGES["email"]
        else:
            endereco = valor
    if "bio" in enviados:
        valor = normalize_bio(enviados["bio"])
        if valor is AUSENTE:
            fields["bio"] = FIELD_MESSAGES["bio"]
        else:
            descricao = valor
    if fields:
        raise validation_error(fields)

    # Trocar de email pede a senha atual e não pode colidir com outra conta.
    if endereco != user.email:
        if enviados.get("current_password") != user.password:
            raise api_error(422, "wrong_password")
        if state.email_taken(endereco, user.id):
            raise api_error(409, "email_taken")

    user.full_name = nome
    user.email = endereco
    user.bio = descricao
    user.updated_at = state.now()
    return {"user": state.user_json(user)}


@router.put(
    "/users/me/password",
    status_code=204,
    summary="Trocar a senha e encerrar as outras sessões",
    responses={
        401: {"model": ErrorOut, "description": "unauthenticated"},
        422: {"model": ErrorOut, "description": "wrong_password ou invalid_request"},
    },
)
async def change_password(
    request: Request,
    body: PasswordChangeIn,
    user: StoredUser = Depends(current_user),
    state: StubState = Depends(get_state),
) -> Response:
    if body.current_password != user.password:
        raise api_error(422, "wrong_password")
    problema = password_problem(body.new_password, user.username, user.email)
    if problema:
        raise validation_error({"new_password": problema})
    user.password = body.new_password
    user.updated_at = state.now()
    state.close_other_sessions(user.id, session_token(request))
    return Response(status_code=204)


@router.put(
    "/users/me/avatar",
    response_model=UserEnvelope,
    summary="Enviar a foto de perfil",
    responses={
        401: {"model": ErrorOut, "description": "unauthenticated"},
        413: {"model": ErrorOut, "description": "file_too_large"},
        415: {"model": ErrorOut, "description": "unsupported_image"},
        422: {"model": ErrorOut, "description": "invalid_request"},
    },
)
async def put_avatar(
    avatar: UploadFile | None = File(None),
    user: StoredUser = Depends(current_user),
    state: StubState = Depends(get_state),
) -> dict:
    if avatar is None:
        raise validation_error({"avatar": "Escolha uma imagem."})
    user.avatar = avatar_from(await avatar.read())
    user.updated_at = state.now()
    return {"user": state.user_json(user)}


@router.get(
    "/users/me/avatar",
    summary="Baixar a foto de perfil",
    response_class=Response,
    responses={
        200: {"content": {"image/*": {}}, "description": "A imagem enviada."},
        401: {"model": ErrorOut, "description": "unauthenticated"},
        404: {"model": ErrorOut, "description": "avatar_not_found"},
    },
)
async def get_avatar(user: StoredUser = Depends(current_user)) -> Response:
    if user.avatar is None:
        raise api_error(404, "avatar_not_found")
    data, tipo = user.avatar
    return Response(
        content=data,
        media_type=tipo,
        headers={
            "Cache-Control": "private, no-cache",
            "ETag": f'"{user.id}-{int(user.updated_at)}"',
        },
    )


@router.delete(
    "/users/me/avatar",
    status_code=204,
    summary="Remover a foto de perfil",
    responses={401: {"model": ErrorOut, "description": "unauthenticated"}},
)
async def delete_avatar(
    user: StoredUser = Depends(current_user), state: StubState = Depends(get_state)
) -> Response:
    user.avatar = None
    user.updated_at = state.now()
    return Response(status_code=204)


@router.get(
    "/dashboard",
    response_model=DashboardOut,
    summary="Números e itens recentes da conta",
    responses={401: {"model": ErrorOut, "description": "unauthenticated"}},
)
async def dashboard(
    user: StoredUser = Depends(current_user), state: StubState = Depends(get_state)
) -> dict:
    documentos = state.user_documents(user.id)
    resumos = state.user_summaries(user.id)
    return {
        "user": {
            "full_name": user.full_name,
            "username": user.username,
            "avatar_url": state.user_json(user)["avatar_url"],
        },
        "stats": {
            "documents": len(documentos),
            "summaries_done": len([s for s in resumos if s.status == "done"]),
            "storage_used_bytes": state.storage_used(user.id),
            "storage_quota_bytes": USER_QUOTA_BYTES,
        },
        "recent_documents": [state.document_json(d) for d in documentos[:5]],
        "recent_summaries": [state.summary_json(s, False) for s in resumos[:5]],
    }
