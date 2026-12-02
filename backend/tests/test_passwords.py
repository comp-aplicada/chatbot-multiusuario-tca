"""Hash de senha com Argon2id (spec, seção 6.3)."""

import pytest

from app.auth import passwords


async def test_hash_e_argon2id_com_os_parametros_padrao():
    password_hash = await passwords.hash_password("senha-forte-123")

    assert password_hash.startswith("$argon2id$v=19$m=65536,t=3,p=4$")
    assert "senha-forte-123" not in password_hash


async def test_mesma_senha_gera_hashes_diferentes():
    first = await passwords.hash_password("senha-forte-123")
    second = await passwords.hash_password("senha-forte-123")

    assert first != second  # sal aleatório


async def test_confere_a_senha():
    password_hash = await passwords.hash_password("senha-forte-123")

    assert await passwords.verify_password(password_hash, "senha-forte-123")
    assert not await passwords.verify_password(password_hash, "senha-forte-124")
    assert not await passwords.verify_password(password_hash, "SENHA-FORTE-123")


async def test_hash_corrompido_nao_entra():
    assert not await passwords.verify_password("nao-e-um-hash", "qualquer")


async def test_usuario_inexistente_confere_contra_o_hash_fixo(monkeypatch):
    """O tempo de resposta não pode revelar se o usuário existe (6.3)."""
    calls = []
    original = passwords._verify

    def spy(password_hash, password):
        calls.append(password_hash)
        return original(password_hash, password)

    monkeypatch.setattr(passwords, "_verify", spy)

    ok = await passwords.verify_password(None, "senha-de-um-usuario-que-nao-existe")

    assert ok is False  # nem a senha do hash fixo entra
    assert calls == [passwords._dummy_hash()]
    assert calls[0].startswith("$argon2id$")


@pytest.mark.parametrize(
    ("password_hash", "expected"),
    [
        ("$argon2id$v=19$m=8,t=1,p=1$c2FsdHNhbHQ$aGFzaGhhc2hoYXNo", True),
        ("nao-e-um-hash", True),
    ],
)
def test_needs_rehash(password_hash, expected):
    assert passwords.needs_rehash(password_hash) is expected
