"""Perfil, senha e foto do usuário (spec, seções 6.4 e 7.3; T-AUTH em 11.1)."""

import asyncio
import logging
from io import BytesIO

import pytest
from PIL import Image
from sqlalchemy import func, select

from app.auth.passwords import hash_password, verify_password
from app.db.models import AuthSession, User

from .conftest import http_client

SENHA = "senha-forte-123"


@pytest.fixture
async def maria(db, clock) -> User:
    user = User(
        full_name="Maria Eduarda",
        username="mariaeduarda",
        email="maria@exemplo.com",
        password_hash=await hash_password(SENHA),
        bio="Estudante.",
        created_at=clock(),
        updated_at=clock(),
    )
    db.add(user)
    await db.commit()
    return user


@pytest.fixture
async def client_maria(logged_client, maria):
    return await logged_client(maria)


def image(fmt="PNG", size=(800, 600), **save) -> bytes:
    buffer = BytesIO()
    Image.new("RGB", size, (20, 140, 90)).save(buffer, fmt, **save)
    return buffer.getvalue()


async def reload(db, user: User) -> User:
    """Relê o usuário do banco, sem o que estava na memória da sessão."""
    user_id = user.id  # depois do expire_all, ler o atributo faria uma consulta
    db.expire_all()
    return await db.get(User, user_id)


# PATCH /api/users/me


async def test_altera_nome_e_descricao_sem_pedir_senha(client_maria, maria, db, clock):
    clock.advance(minutes=5)

    response = await client_maria.patch(
        "/api/users/me", json={"full_name": "  Maria Eduarda Farias  ", "bio": "Nova bio."}
    )

    assert response.status_code == 200
    body = response.json()["user"]
    assert body["full_name"] == "Maria Eduarda Farias"
    assert body["bio"] == "Nova bio."
    assert body["email"] == "maria@exemplo.com"
    stored = await reload(db, maria)
    assert stored.full_name == "Maria Eduarda Farias"
    assert stored.updated_at == clock()


async def test_campo_ausente_nao_muda(client_maria, maria, db):
    response = await client_maria.patch("/api/users/me", json={"full_name": "Outro Nome"})

    assert response.json()["user"]["bio"] == "Estudante."
    assert (await reload(db, maria)).bio == "Estudante."


@pytest.mark.parametrize("bio", [None, "", "   "])
async def test_bio_nula_ou_vazia_apaga_a_descricao(client_maria, maria, db, bio):
    response = await client_maria.patch("/api/users/me", json={"bio": bio})

    assert response.status_code == 200
    assert response.json()["user"]["bio"] is None
    assert (await reload(db, maria)).bio is None


@pytest.mark.parametrize(
    ("payload", "field", "message"),
    [
        ({"full_name": None}, "full_name", "Campo obrigatório."),
        ({"full_name": "Ma"}, "full_name", "Informe o nome completo, com 3 a 120 caracteres."),
        ({"email": None}, "email", "Campo obrigatório."),
        ({"email": "nao-e-email", "current_password": SENHA}, "email", "Informe um email válido."),
        ({"bio": "x" * 501}, "bio", "A descrição pode ter até 500 caracteres."),
    ],
)
async def test_campos_invalidos_respondem_422_com_fields(
    client_maria, maria, db, payload, field, message
):
    response = await client_maria.patch("/api/users/me", json=payload)

    assert response.status_code == 422
    assert response.json()["error"]["fields"] == {field: message}
    stored = await reload(db, maria)
    assert (stored.full_name, stored.email, stored.bio) == (
        "Maria Eduarda",
        "maria@exemplo.com",
        "Estudante.",
    )


async def test_username_nao_muda(client_maria, maria, db):
    response = await client_maria.patch("/api/users/me", json={"username": "outro"})

    assert response.status_code == 200
    assert response.json()["user"]["username"] == "mariaeduarda"


async def test_trocar_email_com_a_senha_atual(client_maria, maria, db):
    response = await client_maria.patch(
        "/api/users/me", json={"email": " Maria.Nova@Exemplo.com ", "current_password": SENHA}
    )

    assert response.status_code == 200
    assert response.json()["user"]["email"] == "maria.nova@exemplo.com"
    assert (await reload(db, maria)).email == "maria.nova@exemplo.com"


@pytest.mark.parametrize("password", [None, "", "senha-errada-1"])
async def test_trocar_email_sem_a_senha_certa_responde_wrong_password(
    client_maria, maria, db, password
):
    payload = {"email": "outro@exemplo.com"}
    if password is not None:
        payload["current_password"] = password

    response = await client_maria.patch("/api/users/me", json=payload)

    assert response.status_code == 422
    assert response.json() == {
        "error": {"code": "wrong_password", "message": "Senha atual incorreta."}
    }
    assert (await reload(db, maria)).email == "maria@exemplo.com"


async def test_mesmo_email_com_outra_caixa_nao_pede_senha(client_maria, maria):
    response = await client_maria.patch(
        "/api/users/me", json={"email": "MARIA@exemplo.com", "full_name": "Maria E."}
    )

    assert response.status_code == 200
    assert response.json()["user"]["email"] == "maria@exemplo.com"


async def test_email_de_outro_usuario_responde_409(client_maria, maria, make_user, db):
    await make_user("ana", email="ana@exemplo.com")

    response = await client_maria.patch(
        "/api/users/me", json={"email": "ANA@exemplo.com", "current_password": SENHA}
    )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "email_taken"
    assert (await reload(db, maria)).email == "maria@exemplo.com"


async def test_dois_usuarios_trocando_para_o_mesmo_email_ao_mesmo_tempo(
    logged_client, maria, db
):
    """Os dois passam pela checagem antes de algum gravar; o UNIQUE do banco
    decide, e o perdedor recebe 409 em vez de 500."""
    ana = User(full_name="Ana", username="ana", email="ana@exemplo.com", password_hash=await hash_password(SENHA))
    db.add(ana)
    await db.commit()
    clients = [await logged_client(maria), await logged_client(ana)]

    responses = await asyncio.gather(
        *(
            c.patch("/api/users/me", json={"email": "disputado@exemplo.com", "current_password": SENHA})
            for c in clients
        )
    )

    assert sorted(r.status_code for r in responses) == [200, 409]
    loser = next(r for r in responses if r.status_code == 409)
    assert loser.json()["error"]["code"] == "email_taken"


async def test_erro_num_campo_nao_grava_os_outros(client_maria, maria, db):
    response = await client_maria.patch(
        "/api/users/me", json={"full_name": "Nome Novo", "bio": "x" * 501}
    )

    assert response.status_code == 422
    assert (await reload(db, maria)).full_name == "Maria Eduarda"


async def test_perfil_exige_sessao_e_origin(client, client_maria):
    assert (await client.patch("/api/users/me", json={"bio": "x"})).status_code == 401
    response = await client_maria.patch(
        "/api/users/me", json={"bio": "x"}, headers={"Origin": "https://malicioso.example"}
    )
    assert response.status_code == 403


# PUT /api/users/me/password


async def test_trocar_senha_apaga_as_outras_sessoes_e_mantem_a_atual(
    logged_client, maria, db, app
):
    atual = await logged_client(maria)
    outra = await logged_client(maria)
    assert await db.scalar(select(func.count()).select_from(AuthSession)) == 2

    response = await atual.put(
        "/api/users/me/password",
        json={"current_password": SENHA, "new_password": "senha-nova-456"},
    )

    assert response.status_code == 204
    assert (await atual.get("/api/users/me")).status_code == 200
    assert (await outra.get("/api/users/me")).status_code == 401
    assert await db.scalar(select(func.count()).select_from(AuthSession)) == 1
    stored = await reload(db, maria)
    assert await verify_password(stored.password_hash, "senha-nova-456")
    assert not await verify_password(stored.password_hash, SENHA)

    async with http_client(app) as anonimo:
        velha = await anonimo.post("/api/auth/login", json={"login": "mariaeduarda", "password": SENHA})
        nova = await anonimo.post("/api/auth/login", json={"login": "mariaeduarda", "password": "senha-nova-456"})
    assert velha.status_code == 401
    assert nova.status_code == 200


async def test_trocar_senha_nao_mexe_nas_sessoes_de_outro_usuario(
    logged_client, maria, make_user
):
    ana = await logged_client(await make_user("ana"))
    atual = await logged_client(maria)

    await atual.put(
        "/api/users/me/password",
        json={"current_password": SENHA, "new_password": "senha-nova-456"},
    )

    assert (await ana.get("/api/users/me")).status_code == 200


@pytest.mark.parametrize("current", [None, "", "senha-errada-1"])
async def test_senha_atual_errada_responde_wrong_password(client_maria, maria, db, current):
    payload = {"new_password": "senha-nova-456"}
    if current is not None:
        payload["current_password"] = current

    response = await client_maria.put("/api/users/me/password", json=payload)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "wrong_password"
    assert await verify_password((await reload(db, maria)).password_hash, SENHA)


@pytest.mark.parametrize(
    ("new_password", "message"),
    [
        ("curta", "A senha precisa ter de 8 a 128 caracteres."),
        ("x" * 129, "A senha precisa ter de 8 a 128 caracteres."),
        ("MariaEduarda", "A senha não pode ser igual ao nome de usuário nem ao email."),
        ("maria@exemplo.com", "A senha não pode ser igual ao nome de usuário nem ao email."),
        (None, "Campo obrigatório."),
    ],
)
async def test_senha_nova_invalida_responde_422_com_fields(
    client_maria, maria, db, new_password, message
):
    response = await client_maria.put(
        "/api/users/me/password",
        json={"current_password": SENHA, "new_password": new_password},
    )

    assert response.status_code == 422
    assert response.json()["error"]["fields"] == {"new_password": message}
    assert await verify_password((await reload(db, maria)).password_hash, SENHA)


async def test_log_da_troca_de_senha_nao_traz_a_senha(client_maria, caplog):
    with caplog.at_level(logging.INFO):
        await client_maria.put(
            "/api/users/me/password",
            json={"current_password": SENHA, "new_password": "senha-nova-456"},
        )

    assert "password_changed user=" in caplog.text
    assert SENHA not in caplog.text and "senha-nova-456" not in caplog.text


# Foto: PUT, GET e DELETE /api/users/me/avatar


async def put_avatar(client, data: bytes, name="foto.png", content_type="image/png"):
    return await client.put(
        "/api/users/me/avatar", files={"avatar": (name, data, content_type)}
    )


async def test_enviar_foto_devolve_o_usuario_com_avatar_url(client_maria, maria, db, settings, clock):
    clock.advance(minutes=1)

    response = await put_avatar(client_maria, image(size=(1600, 1200)))

    assert response.status_code == 200
    stored = await reload(db, maria)
    assert response.json()["user"]["avatar_url"] == (
        f"/api/users/me/avatar?v={int(clock().timestamp())}"
    )
    assert stored.avatar_path == f"avatars/{maria.id}.webp"
    with Image.open(settings.upload_dir / stored.avatar_path) as saved:
        assert (saved.format, saved.size) == ("WEBP", (512, 384))


async def test_baixar_a_foto_com_etag_e_cache_control(client_maria):
    await put_avatar(client_maria, image())

    response = await client_maria.get("/api/users/me/avatar")

    assert response.status_code == 200
    assert response.headers["content-type"] == "image/webp"
    assert response.headers["cache-control"] == "private, no-cache"
    assert response.headers["x-content-type-options"] == "nosniff"
    etag = response.headers["etag"]
    assert etag.startswith('"') and etag.endswith('"')
    assert Image.open(BytesIO(response.content)).format == "WEBP"

    again = await client_maria.get("/api/users/me/avatar", headers={"If-None-Match": etag})
    assert again.status_code == 304
    assert again.content == b""


async def test_etag_muda_quando_a_foto_muda(client_maria):
    await put_avatar(client_maria, image(size=(300, 300)))
    first = (await client_maria.get("/api/users/me/avatar")).headers["etag"]

    await put_avatar(client_maria, image(size=(200, 100)))
    response = await client_maria.get("/api/users/me/avatar", headers={"If-None-Match": first})

    assert response.status_code == 200
    assert response.headers["etag"] != first


async def test_foto_enviada_sai_sem_exif(client_maria):
    """T-AUTH: EXIF removido."""
    exif = Image.Exif()
    exif[0x8825] = {1: "S", 2: (5.0, 5.0, 0.0), 3: "W", 4: (42.0, 48.0, 0.0)}
    exif[0x010F] = "CameraDaMaria"
    data = image("JPEG", exif=exif.tobytes())

    await put_avatar(client_maria, data, "foto.jpg", "image/jpeg")
    served = (await client_maria.get("/api/users/me/avatar")).content

    assert b"CameraDaMaria" not in served
    assert dict(Image.open(BytesIO(served)).getexif()) == {}


@pytest.mark.parametrize(
    ("data", "status", "code"),
    [
        (b"\0" * (2 * 1024 * 1024 + 1), 413, "file_too_large"),
        (image("GIF"), 415, "unsupported_image"),
        (b"nao sou uma imagem", 415, "unsupported_image"),
    ],
)
async def test_foto_invalida_mantem_a_foto_antiga(
    client_maria, maria, db, settings, data, status, code
):
    await put_avatar(client_maria, image())
    before = (settings.upload_dir / f"avatars/{maria.id}.webp").read_bytes()

    response = await put_avatar(client_maria, data)

    assert response.status_code == status
    assert response.json()["error"]["code"] == code
    assert (settings.upload_dir / f"avatars/{maria.id}.webp").read_bytes() == before
    assert (await reload(db, maria)).avatar_path is not None


async def test_enviar_sem_o_campo_avatar_responde_422(client_maria):
    response = await client_maria.put("/api/users/me/avatar", files={"outro": ("a", b"x")})

    assert response.status_code == 422
    assert response.json()["error"]["fields"] == {"avatar": "Campo obrigatório."}


async def test_remover_a_foto(client_maria, maria, db, settings):
    await put_avatar(client_maria, image())
    path = settings.upload_dir / f"avatars/{maria.id}.webp"
    assert path.exists()

    response = await client_maria.delete("/api/users/me/avatar")

    assert response.status_code == 204
    assert not path.exists()
    assert (await reload(db, maria)).avatar_path is None
    assert (await client_maria.get("/api/users/me")).json()["user"]["avatar_url"] is None
    missing = await client_maria.get("/api/users/me/avatar")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "avatar_not_found"


async def test_remover_sem_foto_responde_204(client_maria):
    assert (await client_maria.delete("/api/users/me/avatar")).status_code == 204


async def test_foto_apagada_do_disco_responde_404(client_maria, maria, settings, caplog):
    await put_avatar(client_maria, image())
    (settings.upload_dir / f"avatars/{maria.id}.webp").unlink()

    response = await client_maria.get("/api/users/me/avatar")

    assert response.status_code == 404
    assert "avatar_file_missing" in caplog.text


async def test_cada_usuario_ve_a_propria_foto(logged_client, maria, make_user):
    client_maria = await logged_client(maria)
    client_ana = await logged_client(await make_user("ana"))
    await put_avatar(client_maria, image())

    assert (await client_maria.get("/api/users/me/avatar")).status_code == 200
    assert (await client_ana.get("/api/users/me/avatar")).status_code == 404


@pytest.mark.parametrize("method", ["PUT", "DELETE"])
async def test_foto_exige_sessao_e_origin(client, client_maria, method):
    sem_sessao = await client.request(method, "/api/users/me/avatar")
    sem_origin = await client_maria.request(
        method, "/api/users/me/avatar", headers={"Origin": "https://malicioso.example"}
    )

    assert sem_sessao.status_code == 401
    assert sem_origin.status_code == 403
