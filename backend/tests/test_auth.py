"""Sessão de login e `current_user` (spec, seção 6.3; T-AUTH e T-SEC em 11.1)."""

import hashlib
import re

from sqlalchemy import delete, select
from starlette.responses import Response

from app.db.models import AuthSession
from app.security import (
    COOKIE_NAME,
    clear_session_cookie,
    create_auth_session,
    hash_token,
    new_session_token,
    set_session_cookie,
)

from .conftest import make_settings

UNAUTHENTICATED = {
    "error": {"code": "unauthenticated", "message": "Faça login para continuar."}
}
ISO_UTC = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")


# Rota protegida de exemplo: GET /api/users/me


async def test_logged_client_acessa_a_rota_protegida(make_user, logged_client):
    user = await make_user("mariaeduarda", full_name="Maria Eduarda Farias Gomes")
    client = await logged_client(user)

    response = await client.get("/api/users/me")

    assert response.status_code == 200
    body = response.json()["user"]
    assert body == {
        "id": str(user.id),
        "full_name": "Maria Eduarda Farias Gomes",
        "username": "mariaeduarda",
        "email": "mariaeduarda@example.com",
        "bio": None,
        "avatar_url": None,
        "created_at": body["created_at"],
    }
    assert ISO_UTC.match(body["created_at"])


async def test_resposta_do_perfil_nunca_traz_o_hash_da_senha(make_user, logged_client):
    user = await make_user(password_hash="$argon2id$v=19$segredo")
    client = await logged_client(user)

    response = await client.get("/api/users/me")

    assert "password_hash" not in response.text
    assert "segredo" not in response.text


async def test_sem_cookie_responde_401(client):
    response = await client.get("/api/users/me")

    assert response.status_code == 401
    assert response.json() == UNAUTHENTICATED


async def test_cookie_desconhecido_responde_401(client):
    response = await client.get(
        "/api/users/me", cookies={COOKIE_NAME: new_session_token()}
    )

    assert response.status_code == 401
    assert response.json() == UNAUTHENTICATED


async def test_sessao_expirada_responde_401(make_user, logged_client, clock):
    client = await logged_client(await make_user())
    assert (await client.get("/api/users/me")).status_code == 200

    clock.advance(hours=12)  # expires_at > now() deixa de valer no instante exato

    response = await client.get("/api/users/me")
    assert response.status_code == 401
    assert response.json() == UNAUTHENTICATED


async def test_sessao_vale_ate_um_segundo_antes_de_expirar(
    make_user, logged_client, clock
):
    client = await logged_client(await make_user())
    clock.advance(hours=12, seconds=-1)

    assert (await client.get("/api/users/me")).status_code == 200


async def test_sessao_apagada_responde_401(make_user, logged_client, db):
    user = await make_user()
    client = await logged_client(user)

    await db.execute(delete(AuthSession).where(AuthSession.user_id == user.id))
    await db.commit()

    assert (await client.get("/api/users/me")).status_code == 401


async def test_cada_cookie_enxerga_o_proprio_usuario(make_user, logged_client):
    ana = await logged_client(await make_user("ana"))
    bia = await logged_client(await make_user("bia"))

    assert (await ana.get("/api/users/me")).json()["user"]["username"] == "ana"
    assert (await bia.get("/api/users/me")).json()["user"]["username"] == "bia"


# Token e sessão no banco


def test_token_tem_256_bits_e_e_sempre_novo():
    tokens = {new_session_token() for _ in range(100)}

    assert len(tokens) == 100
    # 32 bytes em base64 url-safe sem padding = 43 caracteres
    assert all(len(token) == 43 for token in tokens)


async def test_banco_guarda_so_o_sha256_do_token(make_user, db, clock):
    user = await make_user()
    settings = make_settings(auth_session_ttl_h=2)

    token = await create_auth_session(db, user.id, settings, clock())
    await db.commit()

    session = await db.scalar(select(AuthSession).where(AuthSession.user_id == user.id))
    assert session.token_hash == hashlib.sha256(token.encode()).hexdigest()
    assert session.token_hash == hash_token(token)
    assert token not in session.token_hash
    assert session.created_at == clock()
    assert (session.expires_at - session.created_at).total_seconds() == 2 * 3600


# Cookie (6.3, item 2)


def _cookie_header(**overrides) -> str:
    response = Response()
    set_session_cookie(response, "tok", make_settings(**overrides))
    return response.headers["set-cookie"]


def test_cookie_tem_httponly_samesite_lax_path_api_e_max_age():
    cookie = _cookie_header()

    assert cookie.startswith(f"{COOKIE_NAME}=tok;")
    assert "HttpOnly" in cookie
    assert "SameSite=lax" in cookie
    assert "Path=/api" in cookie
    assert "Max-Age=43200" in cookie  # 12 h


def test_cookie_tem_secure_conforme_cookie_secure():
    assert "Secure" in _cookie_header(cookie_secure=True)
    assert "Secure" not in _cookie_header(cookie_secure=False)


def test_cookie_segue_auth_session_ttl_h():
    assert "Max-Age=7200" in _cookie_header(auth_session_ttl_h=2)


def test_logout_apaga_o_cookie_com_max_age_zero():
    response = Response()
    clear_session_cookie(response, make_settings())

    cookie = response.headers["set-cookie"]
    assert cookie.startswith(f'{COOKIE_NAME}="";')
    assert "Max-Age=0" in cookie
    assert "Path=/api" in cookie
