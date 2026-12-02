"""Hash de senha com Argon2id (spec, seção 6.3).

Parâmetros padrão do `argon2-cffi` (t=3, m=64 MiB, p=4): perto de 25 ms por
hash. O cálculo roda numa thread (`asyncio.to_thread`) para não travar o event
loop enquanto outras requisições esperam.

O hash nunca sai em resposta nem em log.
"""

import asyncio
from functools import lru_cache

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

_hasher = PasswordHasher()


async def hash_password(password: str) -> str:
    return await asyncio.to_thread(_hasher.hash, password)


@lru_cache(maxsize=1)
def _dummy_hash() -> str:
    """Hash de uma senha que ninguém usa, calculado uma vez."""
    return _hasher.hash("senha-de-um-usuario-que-nao-existe")


def _verify(password_hash: str, password: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except (VerificationError, InvalidHashError):
        return False


async def verify_password(password_hash: str | None, password: str) -> bool:
    """Confere a senha. Com `password_hash=None` (usuário inexistente), confere
    contra um hash fixo mesmo assim e devolve False: o tempo de resposta não
    revela se o usuário existe (6.3)."""
    if password_hash is None:
        await asyncio.to_thread(_verify, _dummy_hash(), password)
        return False
    return await asyncio.to_thread(_verify, password_hash, password)


def needs_rehash(password_hash: str) -> bool:
    """True se o hash foi feito com parâmetros mais fracos que os atuais."""
    try:
        return _hasher.check_needs_rehash(password_hash)
    except InvalidHashError:
        return True
