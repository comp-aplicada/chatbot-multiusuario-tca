"""Proteção dos testes contra o banco errado (sugestão do Pedro no #110)."""

import pytest

from .conftest import check_test_database


@pytest.mark.parametrize(
    "url",
    [
        "postgresql+asyncpg://app:x@db:5432/app",
        "postgresql+asyncpg://app:x@127.0.0.1:5433/app",
        "postgresql+asyncpg://app:x@db:5432/app_test_backup",
        "postgresql+asyncpg://app:x@db:5432/",
    ],
)
def test_recusa_banco_que_nao_e_de_teste(url):
    with pytest.raises(pytest.fail.Exception, match="só rodam num banco"):
        check_test_database(url)


@pytest.mark.parametrize(
    "url",
    [
        "postgresql+asyncpg://app:app@127.0.0.1:5433/app_test",
        "postgresql+asyncpg://postgres:postgres@localhost:5432/tca_test",
    ],
)
def test_aceita_banco_de_teste(url):
    check_test_database(url)
