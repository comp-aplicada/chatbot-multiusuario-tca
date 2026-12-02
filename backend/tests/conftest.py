"""Fixtures dos testes do backend (spec, seção 11.1).

Os testes de rota e de banco usam um Postgres real, em `TEST_DATABASE_URL`
(padrão: o `app_test` do container do README, na porta 5433). No começo da
sessão de testes, o esquema é recriado pela migração do Alembic, o que também
testa a migração. Antes de cada teste, `TRUNCATE ... CASCADE` limpa as tabelas,
então as rotas podem fazer commit normalmente.

Sem `TEST_DATABASE_URL` definida e sem o container no ar, os testes que usam o
banco são pulados com o motivo. Com a variável definida (como no CI), um banco
fora do ar é erro.

Os testes apagam o esquema inteiro do banco. Por isso só rodam num banco cujo
nome termina em `_test`: uma `TEST_DATABASE_URL` apontando para produção por
engano falha antes de tocar em qualquer tabela.

Fixtures principais:
- `client`: cliente HTTP anônimo, já com o `Origin` aceito pela API;
- `make_user(...)`: cria um usuário direto no banco;
- `logged_client(user)`: cliente com o cookie de uma sessão criada direto no
  banco, sem passar pelo login (#59);
- `clock`: relógio da API, que o teste pode adiantar;
- `db`: sessão do SQLAlchemy para o teste ler e gravar no banco.
"""

import asyncio
import atexit
import functools
import os
import shutil
import tempfile
from collections.abc import AsyncIterator, Awaitable, Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from sqlalchemy import make_url, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from app.config import Settings
from app.db.models import Base, User
from app.db.session import create_session_factory
from app.main import create_app
from app.security import COOKIE_NAME, create_auth_session

BACKEND_DIR = Path(__file__).resolve().parents[1]
DEFAULT_TEST_DATABASE_URL = "postgresql+asyncpg://app:app@127.0.0.1:5433/app_test"
ORIGIN = "http://test"


@dataclass
class FakeClock:
    """Relógio controlado pelo teste. Começa no instante real, para as datas
    gravadas com `default` do banco e as do relógio ficarem próximas."""

    now: datetime

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kwargs: float) -> None:
        self.now += timedelta(**kwargs)


def make_settings(**overrides) -> Settings:
    values = {
        "database_url": os.environ.get("TEST_DATABASE_URL", DEFAULT_TEST_DATABASE_URL),
        "app_origin": ORIGIN,
        "llm_api_key": "chave-de-teste",
    }
    if "upload_dir" not in overrides:
        # O lifespan cria as pastas de upload; o padrão /data não existe fora
        # do container. Uma pasta só por execução, apagada no fim.
        values["upload_dir"] = _default_upload_dir()
    return Settings(_env_file=None, **{**values, **overrides})


@functools.cache
def _default_upload_dir() -> Path:
    path = Path(tempfile.mkdtemp(prefix="tca-upload-"))
    atexit.register(shutil.rmtree, path, ignore_errors=True)
    return path


# Banco de teste


def _in_thread(function: Callable[[], object]) -> object:
    """Roda fora do event loop do pytest-asyncio (o Alembic usa asyncio.run)."""
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(function).result()


async def _can_connect(url: str) -> bool:
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            await connection.execute(text("SELECT 1"))
        return True
    except Exception:
        return False
    finally:
        await engine.dispose()


async def _reset_schema(url: str) -> None:
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await connection.execute(text("DROP SCHEMA public CASCADE"))
            await connection.execute(text("CREATE SCHEMA public"))
    finally:
        await engine.dispose()


def check_test_database(url: str) -> None:
    """Recusa banco que não seja de teste: a fixture abaixo apaga o esquema."""
    name = make_url(url).database or ""
    if not name.endswith("_test"):
        pytest.fail(
            f"TEST_DATABASE_URL aponta para o banco {name!r}. Os testes apagam o "
            "esquema inteiro, então só rodam num banco cujo nome termina em _test."
        )


@pytest.fixture(scope="session")
def database_url() -> str:
    """URL do banco de teste, com o esquema recriado pela migração."""
    explicit = "TEST_DATABASE_URL" in os.environ
    url = os.environ.get("TEST_DATABASE_URL", DEFAULT_TEST_DATABASE_URL)
    check_test_database(url)
    if not _in_thread(lambda: asyncio.run(_can_connect(url))):
        message = f"Postgres de teste fora do ar em {url.split('@')[-1]}"
        if explicit:
            pytest.fail(message)
        pytest.skip(f"{message} (veja 'Rodar os testes' no README)")

    _in_thread(lambda: asyncio.run(_reset_schema(url)))
    config = Config(str(BACKEND_DIR / "alembic.ini"))
    config.attributes["database_url"] = url
    config.attributes["configure_logger"] = False
    _in_thread(lambda: command.upgrade(config, "head"))
    return url


@pytest.fixture
async def engine(database_url: str) -> AsyncIterator[AsyncEngine]:
    # NullPool: cada teste tem o próprio event loop, e uma conexão do asyncpg
    # não pode passar de um loop para outro.
    engine = create_async_engine(database_url, poolclass=NullPool)
    tables = ", ".join(table.name for table in Base.metadata.sorted_tables)
    async with engine.begin() as connection:
        await connection.execute(text(f"TRUNCATE {tables} CASCADE"))
    try:
        yield engine
    finally:
        await engine.dispose()


@pytest.fixture
async def db(engine: AsyncEngine) -> AsyncIterator[AsyncSession]:
    async with create_session_factory(engine)() as session:
        yield session


# Aplicação


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock(datetime.now(timezone.utc).replace(microsecond=0))


@pytest.fixture
def settings(tmp_path: Path, database_url: str) -> Settings:
    upload_dir = tmp_path / "data"
    upload_dir.mkdir()
    # Cookie sem Secure: o cliente de teste fala http, e um cookie Secure não
    # voltaria nas requisições seguintes. O atributo tem teste próprio.
    return make_settings(
        database_url=database_url, upload_dir=upload_dir, cookie_secure=False
    )


@pytest.fixture
async def app(
    settings: Settings, engine: AsyncEngine, clock: FakeClock
) -> AsyncIterator[FastAPI]:
    app = create_app(settings, engine=engine, clock=clock)
    async with app.router.lifespan_context(app):
        yield app


def http_client(app: FastAPI, **kwargs) -> httpx.AsyncClient:
    # raise_app_exceptions=False: o 500 chega como resposta, como no servidor real.
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    headers = {"Origin": ORIGIN, **kwargs.pop("headers", {})}
    return httpx.AsyncClient(
        transport=transport, base_url=ORIGIN, headers=headers, **kwargs
    )


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    async with http_client(app) as client:
        yield client


MakeUser = Callable[..., Awaitable[User]]


@pytest.fixture
def make_user(db: AsyncSession) -> MakeUser:
    """Cria e grava um usuário. O hash é fictício: o Argon2id entra na #59."""
    counter = 0

    async def make(username: str | None = None, **fields) -> User:
        nonlocal counter
        counter += 1
        username = username or f"usuario{counter}"
        user = User(
            full_name=fields.pop("full_name", f"Usuário de Teste {counter}"),
            username=username,
            email=fields.pop("email", f"{username}@example.com"),
            password_hash=fields.pop("password_hash", "hash-de-teste"),
            **fields,
        )
        db.add(user)
        await db.commit()
        return user

    return make


LoggedClient = Callable[[User], Awaitable[httpx.AsyncClient]]


@pytest.fixture
async def logged_client(
    app: FastAPI, db: AsyncSession, settings: Settings, clock: FakeClock
) -> AsyncIterator[LoggedClient]:
    """Fábrica de clientes logados: `await logged_client(user)`.

    Cria a sessão de login direto no banco, com o relógio da API, e devolve um
    cliente com o cookie `tca_session` e o `Origin` aceito.
    """
    clients: list[httpx.AsyncClient] = []

    async def make(user: User) -> httpx.AsyncClient:
        token = await create_auth_session(db, user.id, settings, clock())
        await db.commit()
        client = http_client(app, cookies={COOKIE_NAME: token})
        clients.append(client)
        return client

    try:
        yield make
    finally:
        for client in clients:
            await client.aclose()
