"""Cadastro, login e logout (spec, seções 6.3 e 7.2; T-AUTH e T-SEC em 11.1)."""

import asyncio
import logging
import stat
from io import BytesIO

import pytest
from argon2 import PasswordHasher
from PIL import Image
from sqlalchemy import func, select

from app.auth.passwords import hash_password
from app.db.models import AuthSession, User
from app.main import cleanup
from app.security import COOKIE_NAME, hash_token

from .conftest import http_client

SENHA = "senha-forte-123"
DADOS = {
    "full_name": "Maria Eduarda Farias Gomes",
    "username": "mariaeduarda",
    "email": "maria@exemplo.com",
    "password": SENHA,
}
INVALID_CREDENTIALS = {
    "error": {"code": "invalid_credentials", "message": "Usuário ou senha inválidos."}
}


def multipart(fields: dict[str, str], avatar: tuple[str, bytes, str] | None = None):
    """Corpo multipart como o do front (campos sem nome de arquivo)."""
    parts = [(name, (None, value)) for name, value in fields.items()]
    if avatar is not None:
        parts.append(("avatar", avatar))
    return parts


async def register(client, avatar=None, **overrides):
    return await client.post(
        "/api/auth/register", files=multipart({**DADOS, **overrides}, avatar)
    )


async def login(client, login=DADOS["username"], password=SENHA, **headers):
    return await client.post(
        "/api/auth/login", json={"login": login, "password": password}, headers=headers
    )


def png(width=600, height=400, color=(30, 120, 200)) -> bytes:
    buffer = BytesIO()
    Image.new("RGB", (width, height), color).save(buffer, "PNG")
    return buffer.getvalue()


async def count_users(db) -> int:
    return await db.scalar(select(func.count()).select_from(User))


@pytest.fixture
async def maria(db) -> User:
    """Usuária gravada com hash Argon2id de verdade, para os testes de login."""
    user = User(
        full_name=DADOS["full_name"],
        username=DADOS["username"],
        email=DADOS["email"],
        password_hash=await hash_password(SENHA),
    )
    db.add(user)
    await db.commit()
    return user


# Cadastro


async def test_cadastro_cria_o_usuario_e_ja_abre_a_sessao(client, db, clock):
    response = await register(client)

    assert response.status_code == 201
    body = response.json()["user"]
    assert body["username"] == "mariaeduarda"
    assert body["email"] == "maria@exemplo.com"
    assert body["bio"] is None and body["avatar_url"] is None
    cookie = response.headers["set-cookie"]
    assert cookie.startswith(f"{COOKIE_NAME}=") and "HttpOnly" in cookie

    me = await client.get("/api/users/me")
    assert me.status_code == 200
    assert me.json()["user"]["id"] == body["id"]

    user = await db.scalar(select(User))
    assert user.created_at == clock()
    assert user.password_hash.startswith("$argon2id$")
    assert SENHA not in user.password_hash


async def test_cadastro_normaliza_username_email_e_descricao(client):
    response = await register(
        client,
        full_name="  Maria Eduarda  ",
        username="  MariaEduarda ",
        email=" Maria@Exemplo.COM ",
        bio="   ",
    )

    assert response.status_code == 201
    user = response.json()["user"]
    assert user["full_name"] == "Maria Eduarda"
    assert user["username"] == "mariaeduarda"
    assert user["email"] == "maria@exemplo.com"
    assert user["bio"] is None


async def test_cadastro_guarda_a_descricao(client):
    response = await register(client, bio="Estudante de Computação na UFPI.")

    assert response.json()["user"]["bio"] == "Estudante de Computação na UFPI."


@pytest.mark.parametrize(
    ("overrides", "code"),
    [
        ({"username": "MARIAEDUARDA", "email": "outra@exemplo.com"}, "username_taken"),
        ({"username": "outra", "email": "MARIA@exemplo.com"}, "email_taken"),
    ],
)
async def test_cadastro_repetido_sem_diferenciar_maiusculas_responde_409(
    client, db, overrides, code
):
    assert (await register(client)).status_code == 201

    response = await register(client, **overrides)

    assert response.status_code == 409
    assert response.json()["error"]["code"] == code
    assert await count_users(db) == 1


async def test_dois_cadastros_iguais_ao_mesmo_tempo_so_um_entra(app, db, settings):
    """Os dois passam pela checagem antes de algum gravar; o UNIQUE do banco
    decide, o perdedor recebe 409 em vez de 500 e a foto dele é apagada."""
    foto = ("eu.png", png(), "image/png")
    async with http_client(app) as a, http_client(app) as b:
        responses = await asyncio.gather(
            register(a, avatar=foto, email="a@exemplo.com"),
            register(b, avatar=foto, email="b@exemplo.com"),
        )

    statuses = sorted(r.status_code for r in responses)
    assert statuses == [201, 409]
    conflict = next(r for r in responses if r.status_code == 409)
    assert conflict.json()["error"]["code"] == "username_taken"
    assert await count_users(db) == 1
    winner = await db.scalar(select(User))
    files = list((settings.upload_dir / "avatars").iterdir())
    assert [f.name for f in files] == [f"{winner.id}.webp"]


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("full_name", "Ma", "Informe o nome completo, com 3 a 120 caracteres."),
        ("full_name", "M" * 121, "Informe o nome completo, com 3 a 120 caracteres."),
        ("username", "ab", "Use de 3 a 30 caracteres: letras minúsculas, números, ponto e sublinhado."),
        ("username", "a" * 31, "Use de 3 a 30 caracteres: letras minúsculas, números, ponto e sublinhado."),
        ("username", "maria eduarda", "Use de 3 a 30 caracteres: letras minúsculas, números, ponto e sublinhado."),
        ("username", "joão", "Use de 3 a 30 caracteres: letras minúsculas, números, ponto e sublinhado."),
        ("email", "sem-arroba", "Informe um email válido."),
        ("email", "maria@", "Informe um email válido."),
        ("email", "a" * 250 + "@x.com", "Informe um email válido."),
        ("password", "1234567", "A senha precisa ter de 8 a 128 caracteres."),
        ("password", "x" * 129, "A senha precisa ter de 8 a 128 caracteres."),
        ("password", "MariaEduarda", "A senha não pode ser igual ao nome de usuário nem ao email."),
        ("password", "maria@exemplo.com", "A senha não pode ser igual ao nome de usuário nem ao email."),
        ("bio", "x" * 501, "A descrição pode ter até 500 caracteres."),
    ],
)
async def test_cada_regra_de_campo_responde_422_com_fields(
    client, db, field, value, message
):
    response = await register(client, **{field: value})

    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "invalid_request"
    assert error["fields"] == {field: message}
    assert await count_users(db) == 0


async def test_limites_exatos_dos_campos_sao_aceitos(client):
    response = await register(
        client,
        full_name="Ana",
        username="a" * 30,
        password="x" * 128,
        bio="y" * 500,
    )

    assert response.status_code == 201


async def test_todos_os_campos_invalidos_aparecem_juntos(client):
    response = await client.post(
        "/api/auth/register",
        files=multipart(
            {"full_name": "M", "username": "?", "email": "x", "password": "1", "bio": "b" * 501}
        ),
    )

    error = response.json()["error"]
    assert list(error["fields"]) == ["full_name", "username", "email", "password", "bio"]
    assert error["message"] == (
        "Requisição inválida: full_name: Informe o nome completo, com 3 a 120 caracteres."
    )


async def test_campos_ausentes_sao_obrigatorios(client):
    response = await client.post("/api/auth/register", files=multipart({"bio": "oi"}))

    assert response.status_code == 422
    assert response.json()["error"]["fields"] == {
        "full_name": "Campo obrigatório.",
        "username": "Campo obrigatório.",
        "email": "Campo obrigatório.",
        "password": "Campo obrigatório.",
    }


async def test_resposta_do_cadastro_nao_traz_a_senha_nem_o_hash(client):
    response = await register(client)

    assert "password" not in response.text
    assert SENHA not in response.text
    assert "argon2" not in response.text


# Cadastro com foto (6.4)


async def test_cadastro_com_foto_grava_webp_de_ate_512(client, db, settings):
    response = await register(client, avatar=("eu.png", png(1600, 900), "image/png"))

    assert response.status_code == 201
    user = await db.scalar(select(User))
    assert response.json()["user"]["avatar_url"] == (
        f"/api/users/me/avatar?v={int(user.updated_at.timestamp())}"
    )
    assert user.avatar_path == f"avatars/{user.id}.webp"
    path = settings.upload_dir / user.avatar_path
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    with Image.open(path) as saved:
        assert saved.format == "WEBP"
        assert saved.size == (512, 288)


async def test_foto_sai_sem_exif_de_gps(client, db, settings):
    """T-SEC: foto com EXIF de GPS sai sem EXIF."""
    exif = Image.Exif()
    exif[0x8825] = {1: "S", 2: (5.0, 5.0, 0.0), 3: "W", 4: (42.0, 48.0, 0.0)}
    exif[0x010F] = "CameraDaMaria"
    buffer = BytesIO()
    Image.new("RGB", (300, 300), "red").save(buffer, "JPEG", exif=exif.tobytes())
    assert b"CameraDaMaria" in buffer.getvalue()

    response = await register(client, avatar=("foto.jpg", buffer.getvalue(), "image/jpeg"))

    assert response.status_code == 201
    saved = (settings.upload_dir / (await db.scalar(select(User))).avatar_path).read_bytes()
    assert b"CameraDaMaria" not in saved
    with Image.open(BytesIO(saved)) as image:
        assert dict(image.getexif()) == {}


@pytest.mark.parametrize(
    ("avatar", "status", "code"),
    [
        (("grande.png", png() + b"\0" * (2 * 1024 * 1024), "image/png"), 413, "file_too_large"),
        (("anim.gif", b"GIF89a" + b"\0" * 64, "image/gif"), 415, "unsupported_image"),
        (("texto.png", b"isto nao e uma imagem", "image/png"), 415, "unsupported_image"),
    ],
)
async def test_foto_invalida_nao_grava_nada(client, db, settings, avatar, status, code):
    response = await register(client, avatar=avatar)

    assert response.status_code == status
    assert response.json()["error"]["code"] == code
    assert await count_users(db) == 0
    assert not (settings.upload_dir / "avatars").exists() or not any(
        (settings.upload_dir / "avatars").iterdir()
    )


async def test_foto_grande_demais_traz_o_limite_de_2_mb(client):
    response = await register(
        client, avatar=("grande.png", b"\0" * (2 * 1024 * 1024 + 1), "image/png")
    )

    assert response.json()["error"]["message"] == "O arquivo passa do tamanho máximo de 2 MB."


# Login


@pytest.mark.parametrize(
    "login_value", ["mariaeduarda", "MariaEduarda", "maria@exemplo.com", " MARIA@exemplo.com "]
)
async def test_login_por_username_ou_email(client, maria, login_value):
    response = await login(client, login_value)

    assert response.status_code == 200
    assert response.json()["user"]["id"] == str(maria.id)
    assert response.headers["set-cookie"].startswith(f"{COOKIE_NAME}=")
    assert (await client.get("/api/users/me")).status_code == 200


async def test_senha_errada_e_usuario_inexistente_tem_a_mesma_resposta(client, maria):
    errada = await login(client, password="senha-errada-1")
    inexistente = await login(client, login="ninguem", password=SENHA)

    assert errada.status_code == inexistente.status_code == 401
    assert errada.json() == inexistente.json() == INVALID_CREDENTIALS


async def test_login_sem_campos_responde_422(client):
    response = await client.post("/api/auth/login", json={"login": "  ", "password": ""})

    assert response.status_code == 422
    assert response.json()["error"]["fields"] == {
        "login": "Campo obrigatório.",
        "password": "Campo obrigatório.",
    }


async def test_cada_login_cria_um_token_novo(app, maria, db):
    async with http_client(app) as a, http_client(app) as b:
        first = (await login(a)).cookies[COOKIE_NAME]
        second = (await login(b)).cookies[COOKIE_NAME]

        assert first != second
        assert (await a.get("/api/users/me")).status_code == 200
        assert (await b.get("/api/users/me")).status_code == 200

    hashes = set(await db.scalars(select(AuthSession.token_hash)))
    assert hashes == {hash_token(first), hash_token(second)}


async def test_login_refaz_hash_com_parametros_antigos(client, db):
    fraco = PasswordHasher(time_cost=1, memory_cost=8, parallelism=1).hash(SENHA)
    db.add(User(full_name="Antiga", username="antiga", email="antiga@x.com", password_hash=fraco))
    await db.commit()

    assert (await login(client, "antiga")).status_code == 200

    db.expire_all()
    novo = await db.scalar(select(User.password_hash).where(User.username == "antiga"))
    assert novo != fraco
    assert "m=65536,t=3,p=4" in novo


# Bloqueio de tentativas (6.3; T-SEC: 6ª falha de login → 429)


async def test_sexta_tentativa_responde_429_com_retry_after(client, maria):
    for _ in range(5):
        assert (await login(client, password="errada-123")).status_code == 401

    response = await login(client, password="errada-123")

    assert response.status_code == 429
    assert response.json()["error"]["code"] == "too_many_attempts"
    assert response.headers["retry-after"] == "900"  # 15 min, relógio parado


async def test_durante_o_bloqueio_nem_a_senha_certa_entra_e_o_bloqueio_nao_cresce(
    client, maria, clock
):
    for _ in range(5):
        await login(client, password="errada-123")
    clock.advance(minutes=5)

    certa = await login(client)
    clock.advance(minutes=5)
    depois = await login(client, password="errada-123")

    assert certa.status_code == 429
    assert certa.headers["retry-after"] == "600"
    assert depois.headers["retry-after"] == "300"  # não recomeçou a contar


async def test_bloqueio_termina_depois_de_15_minutos(client, maria, clock):
    for _ in range(5):
        await login(client, password="errada-123")
    clock.advance(minutes=15)

    assert (await login(client)).status_code == 200


@pytest.mark.parametrize(("elapsed", "expected"), [(0.5, "900"), (899.2, "1")])
async def test_retry_after_arredonda_para_cima(client, maria, clock, elapsed, expected):
    for _ in range(5):
        await login(client, password="errada-123")
    clock.advance(seconds=elapsed)

    assert (await login(client)).headers["retry-after"] == expected


async def test_tentativa_durante_o_bloqueio_nao_conta_depois_dele(client, maria, clock):
    """Depois do bloqueio, o usuário volta a ter as 5 tentativas inteiras."""
    for _ in range(5):
        await login(client, password="errada-123")
    clock.advance(minutes=10)
    assert (await login(client, password="errada-123")).status_code == 429
    clock.advance(minutes=5)  # fim do bloqueio

    statuses = [(await login(client, password="errada-123")).status_code for _ in range(6)]

    assert statuses == [401, 401, 401, 401, 401, 429]


async def test_bloqueio_e_por_ip_e_login(client, maria, db):
    for _ in range(5):
        await login(client, password="errada-123", **{"X-Real-IP": "200.1.1.1"})
    db.add(User(full_name="Outra", username="outra", email="outra@x.com", password_hash=await hash_password(SENHA)))
    await db.commit()

    mesmo = await login(client, **{"X-Real-IP": "200.1.1.1"})
    outro_ip = await login(client, **{"X-Real-IP": "200.2.2.2"})
    outro_login = await login(client, "outra", **{"X-Real-IP": "200.1.1.1"})

    assert mesmo.status_code == 429
    assert outro_ip.status_code == 200
    assert outro_login.status_code == 200


async def test_bloqueio_vale_para_o_login_sem_diferenciar_maiusculas(client, maria):
    for value in ["mariaeduarda", "MariaEduarda", "MARIAEDUARDA", " mariaeduarda", "Mariaeduarda"]:
        await login(client, value, password="errada-123")

    assert (await login(client)).status_code == 429


async def test_login_certo_zera_as_falhas(client, maria):
    for _ in range(4):
        await login(client, password="errada-123")
    assert (await login(client)).status_code == 200

    for _ in range(4):
        assert (await login(client, password="errada-123")).status_code == 401


async def test_falhas_antigas_saem_da_janela(client, maria, clock):
    for _ in range(4):
        await login(client, password="errada-123")
    clock.advance(minutes=15)

    assert (await login(client, password="errada-123")).status_code == 401
    assert (await login(client)).status_code == 200


async def test_usuario_inexistente_tambem_e_bloqueado(client):
    for _ in range(5):
        await login(client, "fantasma", password="qualquer-1")

    assert (await login(client, "fantasma", password="qualquer-1")).status_code == 429


# Logout


async def test_logout_apaga_a_sessao_e_o_cookie(client, maria, db):
    await login(client)
    token = client.cookies[COOKIE_NAME]

    response = await client.post("/api/auth/logout")

    assert response.status_code == 204
    assert "Max-Age=0" in response.headers["set-cookie"]
    assert await db.scalar(select(func.count()).select_from(AuthSession)) == 0
    reuse = await client.get("/api/users/me", cookies={COOKIE_NAME: token})
    assert reuse.status_code == 401


async def test_logout_so_apaga_a_propria_sessao(app, maria):
    async with http_client(app) as a, http_client(app) as b:
        await login(a)
        await login(b)

        await a.post("/api/auth/logout")

        assert (await b.get("/api/users/me")).status_code == 200


async def test_logout_sem_sessao_responde_204(client):
    assert (await client.post("/api/auth/logout")).status_code == 204
    response = await client.post("/api/auth/logout", cookies={COOKIE_NAME: "desconhecido"})
    assert response.status_code == 204


# Origin nas rotas de autenticação (T-SEC)


@pytest.mark.parametrize("path", ["/api/auth/register", "/api/auth/login", "/api/auth/logout"])
async def test_rotas_de_autenticacao_exigem_origin(client, db, path):
    response = await client.post(
        path, files=multipart(DADOS), headers={"Origin": "https://malicioso.example"}
    )

    assert response.status_code == 403
    assert await count_users(db) == 0


async def test_cookie_tem_secure_quando_cookie_secure_ligado(
    settings, engine, clock, maria
):
    from app.main import create_app

    app = create_app(settings.model_copy(update={"cookie_secure": True}), engine=engine, clock=clock)
    async with app.router.lifespan_context(app), http_client(app) as client:
        response = await login(client)

    assert "Secure" in response.headers["set-cookie"]


# Logs (6.9): nada de senha, hash, token, cookie ou email


async def test_logs_nao_trazem_dados_sensiveis(client, caplog):
    with caplog.at_level(logging.INFO):
        await register(client)
        token = client.cookies[COOKIE_NAME]
        await login(client, "maria@exemplo.com", password="errada-123")
        await login(client, "maria@exemplo.com")

    text = caplog.text
    assert "user_registered user=" in text
    assert "login_failed ip=" in text
    assert "login_ok user=" in text
    for secret in (SENHA, "errada-123", "maria@exemplo.com", token, "argon2"):
        assert secret not in text


async def test_log_do_bloqueio(client, maria, caplog):
    for _ in range(5):
        await login(client, password="errada-123")
    with caplog.at_level(logging.INFO):
        await login(client, password="errada-123")

    assert "login_locked ip=" in caplog.text


# Limpeza horária (6.3, item 7)


async def test_limpeza_apaga_sessoes_expiradas_e_chaves_de_bloqueio(
    app, client, maria, db, clock
):
    await login(client)
    await login(client, "ninguem", password="qualquer-1")
    clock.advance(hours=1)
    await login(client)
    assert len(app.state.login_throttle) == 1
    clock.advance(hours=11, minutes=30)  # a primeira sessão expira; a segunda, não

    removed = await cleanup(app.state.db_sessions, app.state.login_throttle, clock)

    assert removed == 1
    assert await db.scalar(select(func.count()).select_from(AuthSession)) == 1
    assert len(app.state.login_throttle) == 0
    assert (await client.get("/api/users/me")).status_code == 200


async def test_limpeza_roda_sozinha_no_lifespan(settings, engine, clock, caplog):
    from app.main import create_app

    app = create_app(settings, engine=engine, clock=clock, cleanup_interval_s=0.01)
    with caplog.at_level(logging.INFO):
        async with app.router.lifespan_context(app):
            await asyncio.sleep(0.1)

    assert "cleanup auth_sessions=0" in caplog.text

